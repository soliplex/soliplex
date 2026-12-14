# Plan: callback hooks for file uploads

Goal: let an installation plug in its own checks (virus scan, PII scan,
content-type policy, size quotas, ...) that run on every uploaded file
**before** it can be listed, downloaded, read by an agent tool, or seen
inside a sandbox, and that can reject it.

Checked against `upload_callbacks` at `828cc0df` by reading the code.

## 1. Verification: where an upload's bytes live today

Both POST views (`views/room_file_uploads.py:post_uploads_room`,
`views/thread_file_uploads.py:post_uploads_room_id_thread_thread_id`)
follow the same path:

1. python-multipart / Starlette spools the request body into a
   `SpooledTemporaryFile` (`starlette/formparsers.py`, `spool_max_size`
   1 MiB): in memory up to 1 MiB, then in the system temp dir.
2. `util.store_upload(upload_file.file, target)` (`util.py:227`):
   - `mkdir -p` the **target** directory
     (`<rooms_upload_path>/<room_id>` or
     `<threads_upload_path>/<thread_id>`);
   - opens `<target dir>/.soliplex-upload-<uuid>` with
     `O_CREAT|O_EXCL`, mode `0600`, and copies the spool into it;
   - `fsync`, then `os.replace(partial, target)`;
   - on any failure, unlinks the partial and re-raises.

**So: no, files are not staged in a temp directory and then moved in.**
The partial file is written *inside the target directory*. It is
protected only by its leading `.`: `util.is_hidden_upload_name` hides it
from the listing views, the download views, `DELETE`, and the agent
tools in `tools/file_uploads.py`. That is not enough to put a hook
between "bytes written" and "file visible":

| Consumer | Sees the partial? |
| --- | --- |
| `GET` listing / download, `DELETE` | No (`is_hidden_upload_name`) |
| Agent tools `list_*` / `get_*_file_upload` | No (same check) |
| bwrap sandbox | **Yes.** `_get_upload_volume` binds the whole room / thread dir read-only, live; `ls -a` / `cat .soliplex-upload-*` works while the copy runs |
| Anything else on the host / volume (operator scripts, backup, an ingester watching the dir) | **Yes** |
| After a crash, SIGKILL, or NFS hang | **Yes, forever**: nothing sweeps orphaned partials |

The replace itself is fine: `os.replace` is atomic, so an existing file
of the same name is never seen half-overwritten.

If hooks ran on that partial, an unscanned file would sit in the target
directory, readable from any sandbox in that room or thread, for as long
as the scan takes (seconds to minutes for a large archive under ClamAV
or a PII model). It would also stay there if the process died
mid-scan. **The staging location has to change before hooks are
added.**

Scanning Starlette's spool in place and then copying is not a fix
either: the spool may be in memory (no path for `clamdscan` and similar
tools), it lives on a different filesystem (so the move into place is a
copy, not an atomic rename; on EFS `os.replace` raises `EXDEV`), and the
bytes scanned would not be the bytes stored.

## 2. Design

### 2.1 Staging directory: same filesystem, outside every served dir

Each upload root gets a staging directory **at the root, beside the
room / thread directories**, not inside any of them:

```text
<rooms_upload_path>/.soliplex-staging/<uuid>
<threads_upload_path>/.soliplex-staging/<uuid>
```

- Same filesystem as the targets, so promotion is one atomic
  `os.replace` (and works on EFS).
- Not inside any `<room_id>` / `<thread_id>` dir, so it is not in any
  sandbox bind mount, listing, download, or tool read.
- Created mode `0700`; files in it `0600`, `O_EXCL`, as today.
- Thread ids are already `UUID4`-validated, so none can collide with
  `.soliplex-staging`. **Room ids are not restricted**:
  `config/rooms.py` only special-cases `__dunder__` ids. Reject room ids
  starting with `.` at config load (a config error, plus a
  `soliplex-cli audit` finding) so a room can never be named
  `.soliplex-staging`. Defense in depth: the room views already refuse
  unknown rooms, but the sandbox `_check_subdirs` would mount a dir
  with that name.
- Optional `upload_staging_path` installation setting for operators who
  want staging elsewhere. At startup / in `audit`, compare `st_dev` of
  the staging dir and each upload root, and report a mismatch, because
  promotion would then be a copy.

### 2.2 New flow for both POST views

```text
validate filename (unchanged)
  -> stage:    copy spool -> <root>/.soliplex-staging/<uuid>   [thread]
               (compute size + sha256 while copying; fsync)
  -> pre_store hooks, in configured order, on the staged file,
     all inside one overall deadline ('upload_hooks.timeout')
       rejected       -> unlink staged, audit "rejected", 422
       hook error/timeout -> per hook 'on_error' (default: reject, 503)
       overall deadline exceeded
                      -> unlink staged, audit "hook_failed", 503
                         (always: 'on_error: allow' does not apply)
  -> promote:  mkdir target dir; os.replace(staged, target)    [thread]
       EXDEV (operator symlinked the room dir to another fs)
             -> fall back to today's store_upload (hidden partial in the
                target dir, then replace). Vetted bytes only.
  -> post_store hooks (notify, index, ...): failures logged, never
     fail the request
  -> audit "added", 204
finally: unlink the staged file if it still exists
```

The guarantee to state in the docs and test: **no byte of an upload is
in a room or thread directory until every `pre_store` hook has accepted
it.**

### 2.3 Hook interface

New module `src/soliplex/upload_hooks.py` (runtime) plus
`src/soliplex/config/upload_hooks.py` (config):

The hook-facing types are pydantic models, like the rest of the
runtime / API types in `models.py`. They are frozen, so a hook cannot
change the candidate seen by the hooks after it:

```python
UploadKind = typing.Literal["room", "thread"]


class UploadCandidate(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(frozen=True)

    kind: UploadKind
    room_id: str
    thread_id: pydantic.UUID4 | None = None
    filename: str            # stripped, but user-supplied: untrusted
    content_type: str | None = None  # client-claimed: untrusted
    path: pathlib.Path       # staged file; hooks must not modify it
    size_bytes: pydantic.NonNegativeInt
    sha256: str
    user_claims: authn.UserClaims

    @pydantic.model_validator(mode="after")
    def _thread_id_matches_kind(self) -> typing.Self:
        # 'thread' requires thread_id; 'room' forbids it
        ...


class UploadVerdict(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(frozen=True)

    verdict: typing.Literal["accept", "reject"]
    reason: str | None = None          # logged / audited
    public_detail: str | None = None   # returned to the client
    status_code: int | None = pydantic.Field(
        default=None, ge=400, le=499,
    )

    @pydantic.model_validator(mode="after")
    def _fields_match_verdict(self) -> typing.Self:
        # 'reject': 'reason' required; 'public_detail' defaults to
        #   "Upload rejected", 'status_code' to 422.
        # 'accept': 'reason', 'public_detail', 'status_code' must be
        #   unset, so a half-built rejection cannot pass as an accept.
        ...

    @classmethod
    def accept(cls) -> typing.Self: ...

    @classmethod
    def reject(
        cls,
        reason: str,
        *,
        public_detail: str = "Upload rejected",
        status_code: int = 422,
    ) -> typing.Self: ...

    @property
    def rejected(self) -> bool:
        return self.verdict == "reject"


class UploadHook(typing.Protocol):
    async def __call__(
        self, candidate: UploadCandidate, **extra_params,
    ) -> UploadVerdict | None: ...   # None == accept
```

- Hooks write `return UploadVerdict.reject("EICAR signature")` or
  `return UploadVerdict.accept()` (or `return None`). The callers branch
  on `verdict.rejected`.
- `run_hooks` validates each return value with a
  `pydantic.TypeAdapter(UploadVerdict | None)`. A hook that returns
  anything else counts as a hook *error* (so `on_error` applies), not a
  silent accept.
- The `status_code` bound keeps a hook from turning a rejection into a
  2xx or 5xx. Hook failures produce the 503, not the hook itself.
- `UploadVerdict` is not exposed in the public API. The client still
  gets an `HTTPException` with `public_detail`.

- Hooks are `async`. Blocking scanners wrap themselves in
  `anyio.to_thread.run_sync`. Provide a `util` helper that does this on
  the upload `CapacityLimiter` once EFS_UPLOADS item 2 lands.
- `installation_config=` is passed when the hook declares it as a
  keyword-only argument, the same `needs_iconfig` trick
  `config/middleware.py` uses.
- `UploadVerdict.public_detail` is kept separate from `reason`, so a
  scanner's signature name or a detected PII snippet is not echoed to
  the client by default.

### 2.4 Configuration

An installation-level `upload_hooks` mapping holds an overall timeout
and the list of hooks. Each hook entry is modelled on `middleware_stack`
/ `MiddlewareConfig` (dotted name resolved with
`_utils._from_dotted_name`; `from_yaml` / `as_yaml` round-trip):

```yaml
upload_hooks:
  timeout: 300                  # seconds for all pre_store hooks together
  hooks:
    - name: clamav
      hook: mycompany.soliplex_hooks.clamav_scan
      stage: pre_store          # pre_store | post_store
      applies_to: [room, thread]  # default: both
      timeout: 120              # seconds for this hook, anyio.fail_after
      on_error: reject          # reject (default, fail closed) | allow
      extra_params:
        socket: /run/clamav/clamd.sock
    - name: pii
      hook: mycompany.soliplex_hooks.pii_scan
      timeout: 30
```

- Order in the list is execution order. The first rejection
  stops the chain.
- **Overall timeout.** `upload_hooks.timeout` bounds the whole
  `pre_store` chain for one upload, so that a slow scan of a large file
  fails cleanly instead of holding the HTTP request (and a worker
  thread) open with no limit. It takes the place of a deferred
  "quarantine" promotion for now (decision 5, and phase 2 in section 6).
  - Enforced with one `anyio.fail_after` around the chain. Each hook's
    own `timeout` applies inside it, so a hook gets the smaller of its
    own timeout and the time left.
  - When it is exceeded, the upload is refused: the staged file is
    deleted, a `hook_failed` audit record names the hook that was
    running, and the client gets 503 with a `Retry-After` header and a
    detail saying the scan took too long. `on_error: allow` does **not**
    apply. A per-hook timeout is a hook failure the operator can choose
    to tolerate; the overall deadline is a hard limit.
  - Required whenever any `pre_store` hook is configured, with a
    default of 300 seconds. `soliplex-cli audit` warns when it is
    shorter than the largest per-hook `timeout`, and when it is longer
    than the server's own request timeouts (proxy / uvicorn), which
    would then cut the request off first with a less useful error.
  - It does not cover `post_store` hooks, which run after the file is
    stored and never fail the request.
- `extra_params` may hold `secret:` / `env:` markers (scanner API keys).
  Resolve them through `interpolation.resolve_field` with the contract
  declared on the field, or `lint-interpolation` fails and `audit`
  cannot see them. Check how `MiddlewareConfig.extra_params` handles
  this today and follow it, or fix both.
- `soliplex-cli audit`: list the configured hooks, check that each
  dotted name imports and is callable, and warn on `on_error: allow`.
- **Hooks are configured only at the installation level** (decided).
  There is no per-room filter and no room-config `upload_hooks:`. A hook
  that needs to treat rooms differently reads `candidate.room_id`
  itself. `applies_to` only chooses between room and thread uploads.

### 2.5 No download checks (decided)

There are no download-time hooks. With `pre_store` gating, a file
uploaded through the API never reaches a room or thread directory
unless it has passed every hook, so downloads need no gate of their
own.

Document what this leaves unchecked, so operators can cover it
themselves:

- files the operator places or symlinks into an upload directory
  directly (which the download views' docstrings explicitly allow);
- files uploaded before hooks were configured;
- stored files that a later signature update would flag. Re-scanning
  those is an operator task (e.g. a scheduled scan of the upload
  roots), outside soliplex.

### 2.6 Logging and audit

- `loggers`: `UPLOADS_HOOK_REJECTED`, `UPLOADS_HOOK_FAILED`,
  `UPLOADS_HOOK_TIMEOUT`, `UPLOADS_STAGING_NOT_REMOVED`,
  `UPLOADS_PROMOTE_CROSS_DEVICE`.
- **Thread uploads are audited the same way as room uploads**
  (decided). Today only room uploads are audited.
  - New `AuditLogScopes.THREAD_UPLOAD = "thread-upload"`.
  - New `ThreadUploadAuditLog(AuditLogWrapper)`, modelled on
    `RoomUploadAuditLog`, with a `depend_the_thread_upload_audit_log`
    dependency in `views/thread_file_uploads.py`.
  - Both loggers get the same method set:
    - `*_upload_added(room_id, [thread_id,] filename, sha256,
      size_bytes)` via `_succeeded`;
    - `*_upload_rejected(room_id, [thread_id,] filename, hook, reason,
      sha256, size_bytes)` via `_denied`;
    - `*_upload_hook_failed(...)` via `_failed`, for a hook error or
      timeout. It is recorded whether `on_error` rejected or allowed
      the file, with the outcome in a field.
  - `RoomUploadAuditLog` keeps `room_upload_deleted`. Thread uploads
    have no `DELETE` endpoint, so there is no thread counterpart.
  - New message constants `AUDIT_{ROOM,THREAD}_UPLOAD_{ADDED,REJECTED,
    HOOK_FAILED}`. As with the existing methods, the file is recorded
    under `upload_filename`, because `filename` is a reserved
    `LogRecord` attribute.
  - Fix the `RoomUploadAuditLog` docstring, which still calls room
    uploads "admin-only". They now need room `WRITE` or admin access.
- Log `sha256` and `size_bytes` with every accept and reject, so a
  rejected file can be correlated with scanner logs without keeping it.

### 2.7 Orphan cleanup

- At lifespan startup (and in a `soliplex-cli` maintenance command),
  remove entries in each `.soliplex-staging` older than a threshold
  (default 1 h). With `serve --workers N`, only touch files older than
  the threshold, so another worker's in-flight upload is never removed.
- One-off: also report or remove legacy `.soliplex-upload-*` partials
  in room / thread dirs left by the old scheme. Keep
  `UPLOAD_PARTIAL_PREFIX`, since the `EXDEV` fallback still uses it.

## 3. Implementation steps

1. **util**: split `store_upload` into
   `stage_upload(source, staging_dir) -> StagedUpload` (path, size,
   sha256) and `promote_upload(staged, target)` (atomic replace, `EXDEV`
   fallback to the existing hidden-partial copy). Keep both blocking and
   call them via `anyio.to_thread`. The digest is only for correlating
   logs, so use `hashlib.sha256(usedforsecurity=False)` (FIPS hosts).
2. **config**: `config/upload_hooks.py` (`UploadHooksConfig` holding
   `timeout` and the `hooks` list of `UploadHookConfig`, stages enum,
   `from_yaml` / `as_yaml`); `InstallationConfig.upload_hooks` and
   `upload_staging_path`; reject `.`-prefixed room ids; resolve
   `extra_params` interpolation.
3. **runtime**: `upload_hooks.py` with the pydantic models
   `UploadCandidate` and `UploadVerdict`, and `run_hooks(stage,
   candidate, configs, iconfig)` (overall deadline, per-hook timeouts,
   `on_error`, ordering, verdict validation).
   Expose it on `Installation` (`the_installation.upload_hooks`).
4. **views**: rewrite both POSTs to stage, run `pre_store` hooks,
   promote, run `post_store` hooks. Factor the shared body into one
   helper so room and thread cannot drift apart.
5. **audit / loggers** as in 2.6.
6. **cleanup** as in 2.7.
7. **phase 2** (section 6): deferred promotion, once the
   user-notification decisions are made.
8. **docs**: new "Upload hooks" section in `docs/config/installation.md`
   (staging guarantee, interface, config, fail-closed default, overall
   timeout, and what is left unchecked per 2.5); update "Uploaded files
   in the sandbox". Add an example hook module under `example/` (e.g.
   an EICAR-string detector and an extension allow-list) and wire it
   into one example installation.
9. **CLI audit**: hook listing and import check; staging `st_dev` check.

## 4. Tests (100% branch coverage, Windows-safe)

- Core guarantee: a `pre_store` hook that lists the target dir
  **including hidden files** (`os.listdir`) and asserts the upload is
  absent, and that `candidate.path` is under `.soliplex-staging`.
  Run it for room and thread, new file and replace-existing.
- Reject: 422 with `public_detail`, the target is unchanged (an existing
  file of the same name is untouched), staging is empty, and an audit
  record is written, for room **and** thread uploads.
- Audit (`test_loggers.py` and both view test modules): `added`,
  `rejected`, and `hook_failed` records for both scopes, with the
  expected outcome, scope, and fields; a thread upload that succeeds now
  writes an `added` record (it wrote nothing before).
- Hook raises / times out: `on_error: reject` gives 503 and nothing is
  stored; `on_error: allow` stores the file and logs a warning.
- Chain order and short-circuit on the first reject; `None` counts as
  accept.
- `UploadVerdict` validator: reject without `reason` fails; accept with
  any of `reason` / `public_detail` / `status_code` fails; reject
  defaults are filled; out-of-range `status_code` fails; a hook
  returning a non-verdict is treated as a hook error.
- `post_store` failure still returns 204 and is logged.
- `EXDEV` on promote (monkeypatched `os.replace`) uses the fallback.
- Staging cleanup on `BaseException` (e.g. cancellation mid-hook).
- Orphan sweeper honours the age threshold.
- Config: `from_yaml` / `as_yaml` round-trip, bad dotted name, unknown
  stage, `.`-prefixed room id rejected, interpolation of `extra_params`.
- Sandbox: assert `get_extra_volumes` never yields a path containing
  `.soliplex-staging` (in `test_bwrap_sandbox.py`, POSIX-gated).
- Overall timeout: a chain that exceeds `upload_hooks.timeout` gives
  503 with `Retry-After`, deletes the staged file, and writes a
  `hook_failed` record naming the running hook, even when that hook has
  `on_error: allow`. A hook gets the smaller of its own timeout and the
  time left. Config: required when a `pre_store` hook exists, default
  300, and the `audit` warning when it is shorter than a per-hook
  `timeout`.

## 5. Decisions

1. **Hooks are installation-level only.** No room-level hooks or
   per-room filters for now (2.4).
2. **Transforming hooks are deferred.** Hooks accept or reject; none
   can replace the file (e.g. PII redaction). If it is needed later, an
   accepting `UploadVerdict` can carry a `replacement: pathlib.Path |
   None`, without breaking existing hooks.
3. **Thread uploads are audited the same as room uploads** (2.6).
4. **Rejections answer 422 by default.** A hook may still pick another
   4xx with `UploadVerdict.reject(..., status_code=...)`.

5. **Slow scans fail with an error, for now.** `upload_hooks.timeout`
   bounds the `pre_store` chain; past it the upload is refused with 503
   (2.4). Deferred promotion is the next phase (section 6).
6. **No download checks.** Upload gating covers API uploads; files that
   get in by other routes are the operator's to scan (2.5).

## 6. Phases

### Phase 1: upload checks

Everything in section 2: staging, `pre_store`
and `post_store` hooks, the overall timeout, audit, orphan cleanup,
docs, the example hook, and `soliplex-cli audit` checks.

### Phase 2: deferred promotion (quarantine), pending decisions

For scans too slow to finish within one request (large archives,
remote scanning services). Instead of the phase 1 error, the server
answers `202 Accepted`, leaves the file in staging, finishes the hooks
in the background, and then promotes or deletes the file. The phase 1
staging directory already provides the quarantine area; promotion and
rejection reuse the phase 1 code unchanged.

**Blocked on decisions about notifying users** of the outcome, which
the rest of the design depends on:

- How the uploader learns the result: polling a status endpoint, an
  AG-UI event in the thread, a "pending" entry in the uploads listing,
  or something out of band (email, webhook).
- Who is told about a room upload: only the uploader, or the room's
  members too.
- What the agent sees while a file is pending, and whether it is told
  when a file it was promised is rejected.
- How long a rejected upload's record (not its bytes) is kept, so the
  user can see why it was refused.
- What the frontend shows. It is a separate repository, so it needs its
  own change.

Work that follows once those are settled:

- A persistent record of pending uploads (the uploader, target, hook
  progress, and outcome), so the result survives a restart and works
  with `serve --workers N`. A database table needs an alembic revision
  for both SQLite and PostgreSQL.
- A background runner that picks pending uploads up again after a
  restart. The orphan sweeper (2.7) must skip staged files that have a
  pending record.
- Configuration for when to defer instead of failing, e.g.
  `upload_hooks.defer_after`, with `timeout` then limiting the
  background run. The phase 1 behavior stays the default.
- Status and notification endpoints or events, and audit records for
  `deferred` and for the final outcome.
