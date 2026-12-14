"""Run installation-supplied hooks on uploaded files

An upload hook is an async callable taking an 'UploadCandidate' (plus the
hook's configured 'extra_params', and the installation config when it
declares an 'installation_config' keyword-only argument), and returning
an 'UploadVerdict', or 'None' to accept:

    async def eicar_scan(candidate: UploadCandidate) -> UploadVerdict:
        if EICAR in candidate.path.read_bytes():
            return UploadVerdict.reject("EICAR test signature")

        return UploadVerdict.accept()

'pre_store' hooks see the upload while it is staged, outside every room
and thread directory, and before anything can list, download or read
it;  the first rejection stops the chain, and the upload is never stored.
'post_store' hooks see it once it is stored, and cannot reject it.

A blocking scanner should run itself in a worker thread
('anyio.to_thread.run_sync'), rather than stall the event loop.
"""

import dataclasses
import pathlib
import typing

import anyio
import logfire
import pydantic

from soliplex.config import installation as config_installation
from soliplex.config import upload_hooks as config_upload_hooks

UploadKind = config_upload_hooks.UploadKind
UploadHookStage = config_upload_hooks.UploadHookStage
UploadHookOnError = config_upload_hooks.UploadHookOnError

DEFAULT_REJECT_DETAIL = "Upload rejected"
DEFAULT_REJECT_STATUS_CODE = 422


class ThreadIdDoesNotMatchKind(ValueError):
    def __init__(self, kind, thread_id):
        self.kind = kind
        self.thread_id = thread_id
        super().__init__(
            f"'thread_id' {thread_id!r} does not match a {kind} upload"
        )


class RejectionIncomplete(ValueError):
    def __init__(self, field_name):
        self.field_name = field_name
        super().__init__(f"a rejection requires {field_name!r}")


class AcceptanceTakesNoField(ValueError):
    def __init__(self, field_name):
        self.field_name = field_name
        super().__init__(f"an acceptance takes no {field_name!r}")


class UploadHookReturnedNonVerdict(TypeError):
    def __init__(self, hook, result):
        self.hook = hook
        self.result = result
        super().__init__(
            f"returned {type(result).__name__}, not an UploadVerdict or None"
        )


class UploadHookTimedOut(TimeoutError):
    def __init__(self, hook, timeout):
        self.hook = hook
        self.timeout = timeout
        super().__init__(f"timed out after {timeout}s")


class UploadCandidate(pydantic.BaseModel):
    """An uploaded file, as the hooks see it

    'filename' and 'content_type' come from the client:  treat them as
    untrusted.  'path' is the file itself:  staged for 'pre_store' hooks,
    in place for 'post_store' ones.  Hooks must not modify it.
    """

    model_config = pydantic.ConfigDict(frozen=True)

    kind: UploadKind
    room_id: str
    thread_id: pydantic.UUID4 | None = None
    filename: str
    content_type: str | None = None
    path: pathlib.Path
    size_bytes: pydantic.NonNegativeInt
    sha256: str
    user_claims: dict[str, typing.Any]

    @pydantic.model_validator(mode="after")
    def _thread_id_matches_kind(self) -> typing.Self:
        if (self.kind == UploadKind.THREAD) != (self.thread_id is not None):
            raise ThreadIdDoesNotMatchKind(self.kind, self.thread_id)

        return self


class UploadVerdict(pydantic.BaseModel):
    """A hook's decision on one upload

    Build one with 'UploadVerdict.accept()' or 'UploadVerdict.reject()'.

    'reason' is logged and audited;  'public_detail' is what the client
    is told, kept separate so that a signature name or a detected PII
    snippet is not echoed back by default.  'status_code' is limited to
    4xx:  a hook may not turn a rejection into a success, nor into a
    server error.
    """

    model_config = pydantic.ConfigDict(frozen=True)

    verdict: typing.Literal["accept", "reject"]
    reason: str | None = None
    public_detail: str | None = None
    status_code: int | None = pydantic.Field(default=None, ge=400, le=499)

    @pydantic.model_validator(mode="before")
    @classmethod
    def _fill_reject_defaults(cls, data: typing.Any) -> typing.Any:
        if isinstance(data, dict) and data.get("verdict") == "reject":
            data = dict(data)
            data.setdefault("public_detail", DEFAULT_REJECT_DETAIL)
            data.setdefault("status_code", DEFAULT_REJECT_STATUS_CODE)

        return data

    @pydantic.model_validator(mode="after")
    def _fields_match_verdict(self) -> typing.Self:
        for field_name in ("reason", "public_detail", "status_code"):
            value = getattr(self, field_name)

            if self.verdict == "reject":
                if value is None or value == "":
                    raise RejectionIncomplete(field_name)

            elif value is not None:
                raise AcceptanceTakesNoField(field_name)

        return self

    @classmethod
    def accept(cls) -> typing.Self:
        return cls(verdict="accept")

    @classmethod
    def reject(
        cls,
        reason: str,
        *,
        public_detail: str = DEFAULT_REJECT_DETAIL,
        status_code: int = DEFAULT_REJECT_STATUS_CODE,
    ) -> typing.Self:
        return cls(
            verdict="reject",
            reason=reason,
            public_detail=public_detail,
            status_code=status_code,
        )

    @property
    def rejected(self) -> bool:
        return self.verdict == "reject"


class UploadHook(typing.Protocol):
    async def __call__(
        self,
        candidate: UploadCandidate,
        **extra_params,
    ) -> UploadVerdict | None: ...


@dataclasses.dataclass(frozen=True, kw_only=True)
class UploadHookFailure:
    """A hook which raised, timed out, or returned something else"""

    hook: str
    error: str
    timed_out: bool
    allowed: bool


class UploadHookError(Exception):
    """Base for the outcomes which refuse an upload"""


class UploadRejected(UploadHookError):
    """A 'pre_store' hook rejected the upload"""

    def __init__(self, hook: str, verdict: UploadVerdict):
        self.hook = hook
        self.verdict = verdict
        super().__init__(f"Upload rejected by hook {hook!r}: {verdict.reason}")


class UploadHookFailed(UploadHookError):
    """A 'pre_store' hook failed, and its 'on_error' rejects the upload"""

    def __init__(self, failure: UploadHookFailure):
        self.failure = failure
        super().__init__(
            f"Upload hook {failure.hook!r} failed: {failure.error}",
        )


class UploadHooksDeadlineExceeded(UploadHookError):
    """The 'pre_store' hooks together took longer than their timeout"""

    def __init__(self, hook: str, timeout: float):
        self.hook = hook
        self.timeout = timeout
        super().__init__(
            f"Upload hooks exceeded their {timeout}s timeout "
            f"(running: {hook!r})"
        )


async def _call_hook(
    hook_config: config_upload_hooks.UploadHookConfig,
    candidate: UploadCandidate,
    installation_config: config_installation.InstallationConfig,
) -> UploadVerdict | None:
    """Run one hook under its own timeout

    Raises:

    - 'UploadHookTimedOut' if the hook's own timeout passes;
    - whatever the hook raises;
    - 'UploadHookReturnedNonVerdict' if the hook returns anything but an
      'UploadVerdict' or 'None' (even something which would validate as
      one:  a hook which returns a dict is likely to be mistaken in other
      ways, too).
    """
    kwargs = dict(hook_config.resolved_extra_params)

    if hook_config.needs_iconfig:
        kwargs["installation_config"] = installation_config

    # One span per call:  the hook's own spans nest inside it, and what it
    # raises (or its timeout) is recorded on it.
    with logfire.span(
        "upload hook {hook}",
        hook=hook_config.name,
        stage=str(hook_config.stage),
        timeout=hook_config.timeout,
    ) as span:
        with anyio.move_on_after(hook_config.timeout) as scope:
            result = await hook_config.hook(candidate, **kwargs)

            if result is not None and not isinstance(result, UploadVerdict):
                raise UploadHookReturnedNonVerdict(hook_config.name, result)

            span.set_attribute(
                "verdict",
                "accept" if result is None else result.verdict,
            )
            return result

        # Only reached when this hook's own timeout cancelled it:  an outer
        # cancellation propagates through 'move_on_after'.
        assert scope.cancelled_caught
        raise UploadHookTimedOut(hook_config.name, hook_config.timeout)


def _failure(
    hook_config: config_upload_hooks.UploadHookConfig,
    exc: Exception,
) -> UploadHookFailure:
    timed_out = isinstance(exc, TimeoutError)

    return UploadHookFailure(
        hook=hook_config.name,
        error=str(exc) if timed_out else repr(exc),
        timed_out=timed_out,
        allowed=hook_config.on_error == UploadHookOnError.ALLOW,
    )


async def run_pre_store_hooks(
    candidate: UploadCandidate,
    hooks_config: config_upload_hooks.UploadHooksConfig | None,
    *,
    installation_config: config_installation.InstallationConfig,
) -> list[UploadHookFailure]:
    """Run the 'pre_store' hooks for 'candidate', in order

    All of them run inside 'hooks_config.timeout';  each also within its
    own 'timeout'.  A hook which raises, times out, or returns anything
    but a verdict has failed:  its 'on_error' decides whether that
    rejects the upload.

    Returns the failures 'on_error: allow' let through, for the caller
    to log and audit.

    Raises:

    - 'UploadRejected' for the first hook to reject the upload;
    - 'UploadHookFailed' for the first failing hook with
      'on_error: reject';
    - 'UploadHooksDeadlineExceeded' if the hooks together run past
      'hooks_config.timeout', whatever the running hook's 'on_error'.
    """
    if hooks_config is None:
        return []

    hook_configs = hooks_config.hooks_for(
        UploadHookStage.PRE_STORE,
        candidate.kind,
    )
    allowed = []
    running = None

    try:
        with anyio.fail_after(hooks_config.timeout):
            for hook_config in hook_configs:
                running = hook_config.name

                try:
                    verdict = await _call_hook(
                        hook_config,
                        candidate,
                        installation_config,
                    )
                except Exception as exc:
                    failure = _failure(hook_config, exc)

                    if not failure.allowed:
                        raise UploadHookFailed(failure) from exc

                    allowed.append(failure)
                    continue

                if verdict is not None and verdict.rejected:
                    raise UploadRejected(hook_config.name, verdict)

    except TimeoutError:
        raise UploadHooksDeadlineExceeded(
            running,
            hooks_config.timeout,
        ) from None

    return allowed


async def run_post_store_hooks(
    candidate: UploadCandidate,
    hooks_config: config_upload_hooks.UploadHooksConfig | None,
    *,
    installation_config: config_installation.InstallationConfig,
) -> list[UploadHookFailure]:
    """Run the 'post_store' hooks for 'candidate', in order

    The upload is already stored:  nothing a hook returns or raises
    changes that.  Each hook runs within its own 'timeout';  the overall
    'pre_store' timeout does not apply.  A rejection from a 'post_store'
    hook is ignored.

    Returns every hook failure, for the caller to log.
    """
    if hooks_config is None:
        return []

    hook_configs = hooks_config.hooks_for(
        UploadHookStage.POST_STORE,
        candidate.kind,
    )
    failures = []

    for hook_config in hook_configs:
        try:
            await _call_hook(hook_config, candidate, installation_config)
        except Exception as exc:
            failures.append(_failure(hook_config, exc))

    return failures
