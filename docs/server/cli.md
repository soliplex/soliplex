# `soliplex-cli` Command Reference

## Global Options

These apply to all `soliplex-cli` subcommands:

- `-v` / `--version` — show installed version (plus git tag / branch / hash
  when run from a source checkout) and exit.
- `-h` / `--help` — show help and exit.

## A Note on Renamed Commands

Several subcommands were renamed and regrouped after the `0.62.x` release.
The previous flat names (`list-secrets`, `pull-models`, etc.) were kept
as hidden aliases until `0.83`, which removed all of them except
`check-config`. See [Renamed Commands](#renamed-commands) at the bottom
of this page for the full mapping.

## A Note on Migration Failures

A refused migration is reported as a single `Error: <message>` line on
stderr, with exit status 1, rather than as a traceback. Those conditions —
a database built before soliplex stamped one, a database stamped by a
newer release, a migration this process may not run — are things an
operator acts on, not defects, and the message names what to do. Every
other failure still renders a traceback, because a traceback is the right
answer for a bug. See [Database Migrations](migrations.md).

## `serve` Command

Run the Soliplex FastAPI backend under uvicorn.

```bash
soliplex-cli serve [OPTIONS] [INSTALLATION_CONFIG_PATH]
```

### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

### Network Options

- `-H HOST` / `--host HOST` — bind to this host (default: `127.0.0.1`).
  Use `0.0.0.0` to accept connections on any interface.
- `-p PORT` / `--port PORT` — listen on this port (default: `8000`).
- `--uds PATH` — bind to a Unix domain socket instead of a TCP address.
- `--fd INTEGER` — bind to an already-open socket from this file descriptor
  (useful for socket-activated deployments).

### Authentication Options

- `--no-auth-mode` — disable OIDC authentication providers
  (development/testing only). **Never use in production.**
- `--add-admin-user USERNAME` — **removed.** Passing it now fails with a
  non-zero exit and a pointer to seed admins out of band with
  [`admin-users add`](#admin-users-add). The option is retained only so
  that scripts still passing it get a clear error rather than an
  "unknown option" failure.

### Hot Reload Options

- `-r {python,config,both,explicit}` /
  `--reload {python,config,both,explicit}` — enable
  uvicorn's reloader, watching Python sources, YAML config, both, or only
  explicit `--reload-dirs`.  Not valid together with `--workers`.

  When `--reload python` or `--reload both` is set, the `soliplex`
  package directories are added to the watch list automatically.

  When `--reload config` or `--reload both` is set, the installation
  file's directory is added to the watch list automatically, and
  `*.yaml`, `*.yml`, `*.txt` are added to the include patterns.

  When `--reload explicit` is set, only values passed via explicit
  `--reload-dirs DIR` arguments are added to the watch list.

- `--reload-dirs DIR` — additional directory to watch (repeatable).

- `--reload-includes PATTERN` — additional file glob to include in the
  watch (repeatable).

### Process Options

- `--workers INTEGER` — number of uvicorn worker processes. Defaults to
  `$WEB_CONCURRENCY` if set, otherwise `1`. Not valid with `--reload`.

### Logging Options

- `--log-config PATH` — logging configuration file; `.ini`, `.json`, and
  `.yaml` are supported. Overrides any `logging_config_file` configured
  in the installation YAML.
- `--log-level {critical,error,warning,info,debug,trace}` — uvicorn log
  level.
- `--access-log` / `--no-access-log` — enable or disable the uvicorn
  access log. Unset by default (uvicorn's own default applies).

### Proxy Options

- `--proxy-headers` — honor `X-Forwarded-Proto` / `X-Forwarded-For` from
  upstream proxies (nginx, traefik, etc.).
- `--forwarded-allow-ips IPS` — comma-separated list of IPs, CIDR
  networks, or socket paths to trust for `X-Forwarded-*` headers. The
  literal `*` trusts everything. Unset by default; if unset, reads
  `$FORWARDED_ALLOW_IPS`; if that is also unset, uvicorn's fallback of
  `127.0.0.1` applies.

### Examples

Development with hot reload and authentication disabled:

```bash
soliplex-cli serve example/installation.yaml \
  --reload both \
  --no-auth-mode
```

Behind a reverse proxy:

```bash
soliplex-cli serve example/installation.yaml \
  --host 127.0.0.1 \
  --port 8000 \
  --proxy-headers \
  --forwarded-allow-ips "127.0.0.1"
```

Production with multiple workers:

```bash
soliplex-cli serve example/installation.yaml \
  --host 0.0.0.0 \
  --workers 4
```

Bootstrap the first admin user on a fresh authz database (seed out of
band, then start the server):

```bash
soliplex-cli admin-users add example/installation.yaml alice@example.com
soliplex-cli serve example/installation.yaml
```

## `ask` Command

Send a single prompt to a room's agent, print the response, and exit — a
non-interactive, in-process counterpart to chatting with a room in the TUI
or web client. It loads the installation, builds the room's agent exactly
as the server would, runs one turn, and reports the result. This makes a
room's configured agent scriptable: capture stdout, branch on the exit
code, or parse the `--json` object.

```bash
soliplex-cli ask [OPTIONS] INSTALLATION_CONFIG_PATH ROOM_ID PROMPT
```

The agent runs with per-room ACL **enforcement** skipped, so any configured
room can be queried without seeding an admin or ACL entry. Skipping
enforcement does not skip **auditing**: each invocation records a
`room-access` audit event, and any RAG retrievals the agent performs are
recorded too — the same audit trail the web/MCP paths emit, and gated by
the same `--cli-log-config` option the [`audit`](#audit) and
[`admin-users`](#admin-users) commands use (see
[Auditing](#auditing) below). The turn is also persisted to the
installation's thread-persistence database (thread, run, and events), so a
follow-up turn can build on it.

### Positional Arguments

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.
- `ROOM_ID` — the id of the room whose agent should answer (as listed by
  [`audit rooms`](#audit-rooms)).
- `PROMPT` — the user prompt to send. Quote it so the shell passes it as a
  single argument.

### Options

- `--json` — emit a single JSON object on stdout instead of the plain
  response text. The object carries the response plus correlation
  metadata:

  ```json
  {
    "room_id": "haiku",
    "thread_id": "0f3c…",
    "prompt": "what language is the frontend written in?",
    "response": "Dart (Flutter).",
    "usage": {"input_tokens": 812, "output_tokens": 6}
  }
  ```

  `thread_id` is the id of the persisted thread created for the turn.
  `usage` reflects the provider's reported token counts for the run (an
  empty object when the agent contacted no model).
- `--cli-log-config PATH` — path to a Python logging-config YAML that
  enables CLI audit logging (also read from `SOLIPLEX_CLI_LOG_CONFIG`);
  without it the audit records are suppressed so they don't intermingle
  with the command's output. See [Auditing](#auditing).

### Output

On success the plain-text response is written to stdout (via plain
`print(...)`, undecorated, so it pipes cleanly). On failure a diagnostic
is written to **stderr** — a human `Error: <message>` line, or a
`{"error": "<message>"}` object under `--json` — leaving stdout empty.

### Exit Status

- `0` — the agent produced a response.
- `1` — the room id is not configured, or the agent run raised (e.g. a
  provider error, or a room whose agent deliberately fails on a given
  prompt).

Note that a misconfigured installation (for instance an unresolved
required environment variable) surfaces as the config-load error common
to all `soliplex-cli` commands, before `ask`'s own error handling.

### Auditing

`ask` skips per-room ACL *enforcement* but remains fully *auditable*, on
the same audit trail (the `soliplex-audit` logger) that the web/MCP paths
and the other privileged CLI commands use. Three kinds of record are
emitted per invocation:

- a `room access` event recording that the room was accessed, logged
  **before** the run begins — so an aborted or crashed run still leaves a
  trace that access was made. This is the same event the web/MCP paths emit
  when their per-room ACL grants access, so "who accessed room X" is one
  query across every entry path (the `outcome` and actor claims distinguish
  a trusted CLI invocation from an adjudicated web allow/deny);
- a `rag-access` event for each knowledge-base retrieval the agent makes
  while answering, whether through a room RAG tool or a skill;
- a `room agent run` event recording the outcome **after** the run:
  `outcome=success` when it finished, or `outcome=error` (with the failure
  `reason`) when it errored or was interrupted.

Every record carries the acting operator's claims (`source: "cli"` and
`actor`, taken from `SOLIPLEX_AUDIT_ACTOR` or the OS login name) plus the
`room_id` / `thread_id` / `run_id`, so a reviewer can tie a CLI query to
the room and data it touched.

As with the other commands, the records are **suppressed unless**
`--cli-log-config` (or `SOLIPLEX_CLI_LOG_CONFIG`) points at a Python
logging-config YAML that routes the `soliplex-audit` logger somewhere
durable. See
[CLI Audit Logging](../config/logging.md#cli-audit-logging).

### Examples

Ask a room a question and print the answer:

```bash
soliplex-cli ask example/installation.yaml haiku \
  "what language is the frontend written in?"
```

Script against the exit code:

```bash
if answer=$(soliplex-cli ask example/installation.yaml haiku "ping"); then
  echo "agent said: $answer"
else
  echo "ask failed" >&2
fi
```

Capture structured output and extract the response with `jq`:

```bash
soliplex-cli ask example/installation.yaml haiku "ping" --json \
  | jq -r '.response'
```

## `audit`

The `audit` group bundles read-only validation and listing commands —
each one inspects some aspect of an installation configuration without
mutating state. Run `soliplex-cli audit --help` for the full list.

This group replaces the flat `check-config` / `list-*` commands; see
[Renamed Commands](#renamed-commands).

**Tolerant of missing environment variables.** All `audit` subcommands
load the installation in an audit-only mode that swallows
`MissingEnvVars` during initial config resolution, so unresolved
entries never abort the listing. Use `audit all` (or `audit
environment`) to validate the environment separately.

### Group Options

These options apply to every `audit` subcommand and must be placed
**before** the subcommand name (i.e., `soliplex-cli audit -q secrets
example/minimal.yaml`, *not* `soliplex-cli audit secrets
example/minimal.yaml -q`). They also work with the
[shorthand](#default-subcommand): `soliplex-cli audit -q
example/minimal.yaml`.

- `-q` / `--quiet` — suppress per-subcommand human-focused output (the
  section headers and per-item listings). When combined with a failing
  run, the errors are emitted as a single JSON document on stdout
  (suitable for piping into `jq` or a CI log parser); each subcommand
  documents its own JSON shape under "Exit Status".
- `--cli-log-config PATH` — apply the named Python logging-config YAML
  for CLI audit logging (also read from the `SOLIPLEX_CLI_LOG_CONFIG`
  environment variable); without it, audit records are suppressed. The
  `audit` subcommands do not mutate state, but
  [`audit admin-users`](#audit-admin-users) and
  [`audit room-authz`](#audit-room-authz) read security objects through
  the authorization policies and so emit security-object-read audit
  records, which this option captures. See
  [CLI Audit Logging](../config/logging.md#cli-audit-logging).

### Default Subcommand

If the first positional argument to `soliplex-cli audit` does not name
one of its subcommands (`all`, `installation`, `secrets`, `environment`,
`oidc`, `rooms`, `completions`, `quizzes`, `skills`, `logging`,
`logfire`), it is treated as the `INSTALLATION_CONFIG_PATH` argument to
`audit all`. If no positional argument is given at all (e.g. plain
`soliplex-cli audit`, or `soliplex-cli audit -q`), `audit all` is still
invoked and resolves `INSTALLATION_CONFIG_PATH` from the
`SOLIPLEX_INSTALLATION_PATH` environment variable. The following four
invocations are equivalent (the latter two require the env var to be
set):

```bash
soliplex-cli audit example/minimal.yaml          # preferred
soliplex-cli audit all example/minimal.yaml
SOLIPLEX_INSTALLATION_PATH=example/minimal.yaml \
    soliplex-cli audit
SOLIPLEX_INSTALLATION_PATH=example/minimal.yaml \
    soliplex-cli audit all
```

The shorthand is the **preferred spelling** for invoking `audit all`
in every case — with an explicit path or with the env-var fallback.
Group help (`soliplex-cli audit --help`) is still reachable via the
explicit `--help` flag.

### `audit all`

Validate an installation configuration: resolve secrets and environment
variables, instantiate the runtime models, and check the referenced
resources (RAG databases, quiz files, skills, Python logging config).
Intended to be run before `serve` (or in CI) to catch missing secrets,
typos, and broken references up front. (Replaces the deprecated
`soliplex-cli check-config`.)

```bash
# preferred:
soliplex-cli audit [OPTIONS] INSTALLATION_CONFIG_PATH
# canonical (equivalent) form:
soliplex-cli audit [OPTIONS] all [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`, and
[Default Subcommand](#default-subcommand) for the rules that make the
first form a shortcut for the second.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### What Gets Checked

The command runs the following validation passes in order. Each pass
prints the same body it would print under its focused subcommand
(`audit secrets`, `audit environment`, etc.) — see those sections
below for output details and JSON-error shapes.

1. **Installation model** — the top-level installation config converts
   cleanly to its runtime model.
2. **Secrets** — every declared secret is listed with an `OK` or
   `MISSING` flag.
3. **Environment** — every declared environment variable is listed
   with its resolved value (or `MISSING`).
4. **OIDC authentication systems** — every configured OIDC provider
   is listed with its title and server URL; an `ERROR:` line is
   appended on runtime-model failure.
5. **Rooms** — every room is listed with its description, plus a
   per-RAG-source row for each agent / named-skill / named-tool that
   has a RAG database. Each LanceDB is opened and a live document
   count is issued (so this pass requires read access to the RAG
   files and may be slow against many large databases).
6. **Admin users** — every `AdminUser.json_path` is listed; any that
   no longer compile against the currently-loaded JSONPath
   environment (e.g. because the meta-config filter function they
   referenced has been removed) are reported. An authorization
   database that cannot be reached is itself reported, rather than
   aborting the run. (See
   [`audit admin-users`](#audit-admin-users) for the full output and
   JSON shape.)
7. **Room authorization** — configured rooms are bucketed by their
   `RoomPolicy` state (default / public / private), stale policy rows
   are surfaced, and any `ACLEntry.json_path` that no longer compiles
   is reported. As with **Admin users**, an unreachable authorization
   database is reported rather than aborting the run. (See
   [`audit room-authz`](#audit-room-authz) for the full output and
   JSON shape.)
8. **Completions** — every completion endpoint is listed with its
   name; runtime-model failures are flagged with `ERROR:`.
9. **Quizzes** — every `*.json` question file under each configured
   quizzes path loads and parses.
10. **Skills** — every configured `skill_config` is checked for
    load-time validation errors, and every skill found under each
    configured filesystem skills path is run through the full
    `skills_ref` validator.
11. **Python logging** — if a `logging_config_file` is configured, it
    parses as YAML and the logging headers / claims maps are printed.
12. **Logfire** — the Logfire config (if any) is printed for review.
13. **Ollama** — for each Ollama server URL referenced by the
    installation, the available-models list is fetched and compared
    against the models the installation requires. Unreachable servers
    and missing models are flagged. (See [`audit ollama`](#audit-ollama)
    for the full output and JSON shape.)

#### Exit Status

- `0` — all sections validated successfully.
- `1` — at least one section reported an error. In `--quiet` mode, the
  combined error report is printed as JSON on stdout before exit.

#### Examples

Validate the minimal example:

```bash
soliplex-cli audit example/minimal.yaml
```

Validate a directory-style installation (uses `example/installation.yaml`
within the directory):

```bash
soliplex-cli audit example/
```

CI-style invocation — only print output on failure, and capture the
error JSON:

```bash
soliplex-cli audit --quiet example/installation.yaml \
  > audit-errors.json || cat audit-errors.json
```

Use the env-var form instead of a positional argument (the shorthand
also works here — with no positional argument, `audit` dispatches to
`audit all`, which then reads the path from the env var):

```bash
export SOLIPLEX_INSTALLATION_PATH=example/minimal.yaml
soliplex-cli audit
```

### `audit installation`

Validate that the top-level installation config converts cleanly to its
runtime model. This is the same check `audit all` runs first, exposed
as a focused subcommand for callers that want a quick model-only smoke
test without re-resolving secrets, opening RAG databases, or walking
skill paths.

```bash
soliplex-cli audit [OPTIONS] installation [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Output

A single status line under a "Configured installation model" header:

```text
OK
```

If `models.Installation.from_config(...)` raises, the `OK` is replaced
by `ERROR: <message>`.

Any Python warning raised while loading the configuration -- for
example, the `DeprecationWarning` for a configuration setting slated for
removal -- follows as a finding of its own, naming the warning's
category:

```text
WARNING: DeprecationWarning
  The 'accepted_azp_list' OIDC provider setting
  ...
```

Python hides `DeprecationWarning` by default, so this section is where an
operator sees them.

#### Exit Status

- `0` — the installation config rendered as a model, and loading it
  raised no warnings.
- `1` — model construction raised, or loading the configuration raised
  a warning. In `--quiet` mode, the findings are printed as JSON on
  stdout before exit: the model error under the key
  `installation_model`, and the warnings under `config_warnings`, as a
  list of `{"category": ..., "message": ...}` objects.

#### Examples

Quick model-validity check on the minimal example:

```bash
soliplex-cli audit installation example/minimal.yaml
```

Audit a directory-style installation:

```bash
soliplex-cli audit installation example/
```

### `audit secrets`

List the secrets declared in the installation configuration and report
whether each one resolves. Useful for auditing a configuration — e.g.,
confirming that every secret listed in the YAML has at least one working
source — without exposing the values themselves.

```bash
soliplex-cli audit [OPTIONS] secrets [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Output

For each secret declared in the installation, one line is printed in the
form:

```text
- <secret_name>               OK (<source_kind>)
- <secret_name>               MISSING
```

`OK` means the secret resolved via at least one of its configured
sources, and names the kind of the source which resolved it (e.g.,
`OK (env_var)`); `MISSING` means no source produced a value.

If any secret resolved from a `random_chars` source, a warning follows
the list:  such values change whenever the server restarts
(including a `serve --reload=config` reload), and differ between server
processes, which breaks e.g. `SESSION_MIDDLEWARE_TOKEN` (in-progress
logins and authn cookies) and `URL_SAFE_TOKEN_SECRET` (tokens).  The
warning does not change the exit status.

The audit runs in its own process, so it resolves secrets from that
process's environment:  for a container deployment, run it in the
backend's service (e.g., `docker compose run --rm backend soliplex-cli
audit ...`) so that its answer matches the server's.

#### Exit Status

- `0` — every declared secret resolved.
- `1` — at least one declared secret is missing. In `--quiet` mode, the
  list of missing secrets is printed as JSON on stdout before exit.

#### Security Notes

Resolved secret values are never printed — only the secret name and a
status flag. The command is safe to run in shared terminals or to pipe
into logs.

#### Examples

List secrets for the minimal example:

```bash
soliplex-cli audit secrets example/minimal.yaml
```

Audit a directory-style installation:

```bash
soliplex-cli audit secrets example/
```

Quick visual check for anything missing:

```bash
soliplex-cli audit secrets example/installation.yaml | grep MISSING
```

### `audit environment`

List the environment variables declared in the installation configuration
along with their resolved values. Useful for confirming that the values
Soliplex will see at runtime match your expectations, and — with
`--verbose` — for diagnosing *why* a particular value was chosen when
multiple sources are configured.

```bash
soliplex-cli audit [OPTIONS] environment [-v] [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Options

- `-v` / `--verbose` — after each variable, also list every configured
  source and its candidate value. The selected source is flagged with a
  leading `*`; others are flagged with a space. Suppressed by the
  group-level `-q` / `--quiet`.

#### Output

For each environment variable declared in the installation, one line is
printed in the form:

```text
- <env_var_name>              : <resolved_value>
```

If a variable cannot be resolved from any of its configured sources, its
value is shown as `MISSING`.

With `--verbose`, each variable is followed by its source list:

```text
- SOLIPLEX_EXAMPLE            : http://localhost:11434
  *<source_type>              : http://localhost:11434
   <source_type>              : <other_candidate>
```

The `*` marks the source whose value was selected; each remaining line
shows a fallback source that was not used.

#### Exit Status

- `0` — every declared environment variable resolved.
- `1` — at least one declared environment variable is missing. In
  `--quiet` mode, the list of missing variables is printed as JSON on
  stdout before exit.

#### Security Notes

Unlike `audit secrets`, this command **does** print resolved values.
Environment variables in Soliplex are intended for non-secret
configuration — anything sensitive should be declared as a secret and
audited with `audit secrets` instead. Avoid piping `audit environment`
output into shared logs if any of your environment entries happen to
contain sensitive values.

#### Examples

List environment variables for the minimal example:

```bash
soliplex-cli audit environment example/minimal.yaml
```

Show source details to diagnose which value will win:

```bash
soliplex-cli audit environment example/installation.yaml --verbose
```

Audit a directory-style installation:

```bash
soliplex-cli audit environment example/
```

Quick visual check for anything missing:

```bash
soliplex-cli audit environment example/installation.yaml | grep MISSING
```

### `audit oidc`

List the OIDC authentication providers declared in the installation
configuration, and validate that each one converts cleanly to its
runtime model. Useful for confirming which providers will be offered on
the login screen and what server URLs Soliplex will contact for token
validation.

```bash
soliplex-cli audit [OPTIONS] oidc [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Output

For each OIDC provider declared in the installation, a two-line entry
is printed:

```text
- [ <provider_id> ] <title>:
  <server_url>
```

`<provider_id>` is the key Soliplex uses internally to refer to the
provider; `<title>` is the human-readable label surfaced to clients; and
`<server_url>` is the OIDC issuer / discovery base URL. If the provider
fails runtime-model validation, an `ERROR: <message>` line is appended
to its entry.

#### Behavior Notes

- **Validation is offline.** The command does not contact the OIDC
  server itself; it only checks that the YAML-declared configuration
  converts cleanly to the runtime model.

#### Exit Status

- `0` — every declared OIDC provider validated.
- `1` — at least one provider failed runtime-model validation. In
  `--quiet` mode, the per-provider errors are printed as JSON on stdout
  before exit.

#### Examples

List OIDC providers for the full installation example:

```bash
soliplex-cli audit oidc example/installation.yaml
```

Audit a directory-style installation:

```bash
soliplex-cli audit oidc example/
```

### `audit rooms`

List the rooms declared in the installation configuration, along with
their names, descriptions, the AG-UI feature names each room aggregates
(checked against the
[AG-UI feature registry](../config/agui.md)), and any RAG databases
they reference (including a live document count for each).

```bash
soliplex-cli audit [OPTIONS] rooms [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Output

For each room declared in the installation, an entry is printed of the
form:

```text
- [ <room_id> ] <name>:
  <description>

   AG-UI features
   - <feature_name>                : OK

   Haiku Rag DBs
   - <source>              : <db_path>                     <N> documents
```

`<source>` identifies where the RAG database reference came from within
the room — `agent`, `skill:<name>`, or `tool:<name>`. `<db_path>` is
shown relative to the current working directory.

If `Room.from_config(...)` fails for a room (i.e. the room cannot be
converted to its runtime model), an extra line is printed beneath the
room header before the "AG-UI features" block:

```text
  ERROR: <message>
```

Further `ERROR` lines are printed there for a room whose `id` does not
match the name of its directory, and for a `logo_image` or agent
`system_prompt` file which resolves outside the room's directory:

```text
  ERROR: room ID does not match its directory: <directory>
  ERROR: logo_image path not local to <directory>: <path>
  ERROR: system_prompt path not local to <directory>: <path>
```

Rooms with no AG-UI features in their aggregate set
([agent](../config/agents.md) ∪ room ∪ tools ∪ skills) omit the
"AG-UI features" block. Within the block, each feature name is checked
against the [AG-UI feature registry](../config/agui.md) and flagged
either `OK` or `UNREGISTERED`. An `UNREGISTERED` flag means a name in
the room's aggregate set has no corresponding registration; the server
will raise `KeyError` when synthesizing initial AG-UI state for a new
thread in that room.

Rooms with `kind: skillkit` skills get a "Skillkit skills" block
listing each skill with the room's current version:

```text
   Skillkit skills
   - <skill_name>          : <version>
     held back by network_allow: <version>
     unreadable: <version>
   - <skill_name>          : ERROR: <reason> (pin <pin>)
```

A `held back` line names a published version passed over because its
`network` goes beyond the room's `network_allow`. An `unreadable` line
names a published version passed over because it fails to load. `ERROR` means the room has no usable
version, with `<reason>` one of `skill_missing`, `skill_unreadable`,
`pin_missing`, `pin_unreadable`, `pin_not_granted`, `none_granted` and
`none_readable`, followed by the pin when the room sets one.

Rooms with no RAG configuration omit the "Haiku Rag DBs" block.
Within the block, each RAG-bearing sub-config (the agent, a named
skill, or a named tool) gets its own row — successes and failures are
intermixed. If a configured RAG database file cannot be located, that
row is replaced by `- <source>: ERROR: <message>`. If the database
is present but the `count_documents` query fails, the count column is
shown as `error` rather than a number.

#### Behavior Notes

- **Bypasses authorization.** This command deliberately lists every room
  configured in the installation, regardless of which rooms any given
  user would be authorized to see via the normal `get_room_configs`
  path. It reflects configuration, not per-user visibility.
- **Opens each RAG database.** The document count is obtained by
  opening the LanceDB at each configured `db_path` and issuing a
  `count_documents` query. Expect the command to be slower than the
  other `audit` subcommands when many rooms have large RAG databases,
  and to require read access to those files.
- **Paths are `cwd`-relative.** The `<db_path>` column depends on where
  you run the command from; two invocations from different directories
  may show different-looking (but equivalent) paths.

#### Exit Status

- `0` — every room's runtime model converted, every room's `id` matched
  its directory, every file a room names was inside its directory,
  every aggregated AG-UI feature name resolved against the registry,
  every RAG configuration resolved, every document count completed,
  and every skillkit skill had a usable version and nothing held back or
  unreadable.
- `1` — at least one room failed runtime-model validation, had an `id`
  not matching its directory, named a file outside its directory,
  referenced an unregistered AG-UI feature name, had a missing RAG
  file, had a failing `count_documents` query, or had a skillkit skill
  with an `ERROR`, a `held back` or an `unreadable` line. In `--quiet`
  mode, the per-room errors are printed as JSON on stdout before exit;
  unregistered feature names appear under the `agui_features` key,
  mismatched IDs under `rooms_id_mismatch`, files outside a room's
  directory under `rooms_non_local_paths`, and skillkit skills under
  `skillkit`.

#### Examples

List rooms for the minimal example:

```bash
soliplex-cli audit rooms example/minimal.yaml
```

Audit a directory-style installation:

```bash
soliplex-cli audit rooms example/
```

Just the room IDs and names, skipping the RAG detail:

```bash
soliplex-cli audit rooms example/installation.yaml | grep '^- \['
```

### `audit databases`

Report the migration state of the two SQLAlchemy databases, `agui` (thread
persistence) and `authz` (authorization), against the Alembic revision tree
this release ships. Nothing is created, migrated or stamped: a database
with no schema is reported as such rather than built.

Only the installation configuration itself is loaded -- no OIDC, room,
completion, quiz or skill configs -- just as for the
[`database`](#database) group. So this also works against a cut-down,
migration-only configuration holding just secrets and the two database
stanzas.

```bash
soliplex-cli audit [OPTIONS] databases [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

This answers "is anything wrong?". For "what would an upgrade do?" -- the
revisions already applied, and those still pending -- see
[`database status`](#database-status), which reports the same two databases
from the migration tool's side.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Output

One entry per database, under a `Configured databases` rule:

```text
- agui: postgresql+psycopg://soliplex:***@db.example.net/soliplex_agui (async_dburi)
  migration policy: explicit
  migration dburi: postgresql+psycopg://owner:***@db.example.net/soliplex_agui
  OK (a1c7d3e90b42)
```

The first line is the DBURI probed, with its password masked, followed by
the configuration key it came from:

- `async_dburi` -- the runtime DBURI the server uses, which also checks
  the runtime role's access. Probed whenever it is configured.
- `migration_dburi` -- the schema owner's DBURI, probed when no runtime
  async DBURI is configured (e.g. in a migration-only configuration).
- `sync_dburi` -- the runtime sync DBURI, probed when neither of the
  others is configured.

The `migration policy` and `migration dburi` lines appear only for a
database which configures them (see
[SQLAlchemy DBURIs](../config/dburis.md#migrations)); a deployment which
has not separated the schema owner from the application role sees
neither. The `migration dburi` line is left out when it is the DBURI
probed.

The last line is the state:

| Line | Meaning |
| --- | --- |
| `OK (<revision>)` | stamped at the revision this release expects |
| `behind head (<current> -> <head>)` | a migration is pending; the next writable open applies it |
| `not created (the next writable open creates it)` | no schema yet |
| `ERROR: behind head (...); 'migration_policy' is ...` | a migration is pending and the policy forbids applying it here |
| `ERROR: not created; 'migration_policy' is ...` | no schema yet, and the policy forbids building one here |
| `ERROR: tables are present but alembic_version is empty, ...` | built by soliplex 0.81 or earlier; needs the one-off bootstrap script |
| `ERROR: <revision>: stamped at a revision this release does not have, ...` | the code was rolled back without downgrading first |
| `ERROR: unreachable: <Type>: <message>` | the database did not open |

Note which of those are *not* errors. A database behind head is ordinarily
routine — soliplex migrates it on the next writable open — and so is one
with no schema. Both become findings only when a `migration_policy` means
no open here will act on them, leaving the database as it is until an
operator runs [`database upgrade`](#database-upgrade).

Under the group's `-q` / `--quiet` flag the human output is suppressed and
any findings are emitted as JSON, keyed by database name:

```json
{
  "databases": {
    "agui": {
      "migration_owed": "'migration_policy' is 'explicit', so apply it with 'soliplex-cli database upgrade'"
    }
  }
}
```

The finding keys are `unreachable`, `unstamped`, `downgrade_required` and
`migration_owed`.

Run on its own, the section also reports any Python warning raised while
loading the configuration, exactly as
[`audit installation`](#audit-installation) does (JSON key
`config_warnings`). Under `audit all` those are reported once, in the
installation section.

#### Exit Status

- `0` — every database is current, or is behind head (or uncreated) with
  no policy preventing the next writable open from dealing with it.
- `1` — at least one finding above, or (run on its own) a warning raised
  while loading the configuration.

#### Examples

Report both databases:

```bash
soliplex-cli audit databases example/minimal.yaml
```

Drive it from automation, capturing findings as JSON:

```bash
soliplex-cli audit -q databases /environment
```

### `audit admin-users`

List every admin user stored in the installation's authorization
database, and report any `AdminUser.json_path` queries that no longer
compile against the currently-loaded JSONPath environment.

```bash
soliplex-cli audit [OPTIONS] admin-users [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Output

Three blocks are printed:

- **Admin users (N)** — one line per stored admin row. Email-keyed and
  `preferred_username`-keyed admins (the canonical
  `$[?$.<field> == "..."]` form) are surfaced back as `<field>=<value>`;
  any other query is shown as `json_path=<query>` verbatim. `(none)` if
  the table is empty.
- **Admin users with invalid JSONPath** — one line per row whose stored
  `json_path` fails to compile, showing the raw query and the
  compiler's error. An entry typically lands here when it was authored
  under a meta-config that registered filter functions which are no
  longer present. Use
  [`admin-users delete --allow-invalid-json-path`](#admin-users-delete)
  to remove such an entry. `(none)` if every stored row validates.
- **Admin users matching a null/empty claims token** — one line per row
  whose stored `json_path` matches a synthetic token seeding each claim
  it references with JSON `null`, or an empty token. Presence tests and
  bare selectors count a `null` claim as matching, and `$`-root or
  constant filters match an empty token, so such a row could grant when
  it shouldn't. Entries driven by registered filter functions
  (predicates) are deployment software and contribute no flags here.
  `(none)` if every stored row is clean.
- **Claims not carried in the authn cookie** — a warning-grade
  diagnostic about the gap between the stored discriminators and the
  authn cookie's claims (see
  [the check endpoint](../config/oidc_providers.md#the-check-endpoint));
  a warning, not an audit error:  `admin-users` never fails on its
  account, and it matters only to deployments which gate protected
  services through the check endpoint.  Two sub-blocks:

  - **Unresolvable discriminators** — one line per stored
    discriminator which no auth system's cookie fully covers. Such
    an entry can never admit anyone through the check endpoint:
    widen the providers' `cookie_claims`, or remove the entry.
    Claims read only inside a registered JSONPath function extension
    are invisible to this check.
  - **Gaps by auth system** — one line per auth system, naming the
    referenced claims its `cookie_claims` does not carry. Matters
    only for auth systems whose users are expected to be admin
    candidates.

  Each sub-block is `(none)` when empty.

When the installation's `authorization_db` is the in-memory
default (`sqlite://`), no admin rows are persisted; all three blocks read
as `(none)`.

When the authorization database cannot be reached at all — e.g. its
`authorization_db` names a Postgres server that isn't listening —
neither block is printed. A single line reports the driver's error
instead:

```text
ERROR: authorization database unreachable: <error>
```

#### Exit Status

- `0` when every stored `AdminUser.json_path` validates and no row
  matches a null/empty claims token.
- `1` when at least one row fails to validate or matches a null/empty
  claims token. In `-q` / `--quiet`
  mode, the errors are emitted to stdout as JSON of the form:

  ```json
  {
    "admin_users": {
      "invalid_json_paths": [["<json_path>", "<error>"], "..."],
      "null_matching": [["<json_path>", "<token-json>"], "..."]
    }
  }
  ```

  Each sub-key is absent when its corresponding block is empty.

- `1` when the authorization database is unreachable, reported in
  `-q` / `--quiet` mode as:

  ```json
  {"admin_users": {"unreachable": "<error>"}}
  ```

#### Examples

Inspect admin-user state for the example installation:

```bash
soliplex-cli audit admin-users example/installation.yaml
```

CI-friendly check that no admin entries have stale JSONPath:

```bash
soliplex-cli audit -q admin-users example/installation.yaml
```

### `audit room-authz`

Bucket the configured rooms by their authorization state, surface any
stale `RoomPolicy` rows left behind in the authorization database by
past room renames or removals, and report any `ACLEntry.json_path`
queries that no longer compile against the currently-loaded JSONPath
environment.

```bash
soliplex-cli audit [OPTIONS] room-authz [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Output

Four state buckets are printed (each a bulleted list of `room_id`s, or
`(none)` when empty):

- **Default** — configured rooms with no `RoomPolicy` row in the
  authorization database; public to all authenticated users by
  default.
- **Public** — configured rooms with a `RoomPolicy` row whose
  `default_allow_deny=ALLOW` (public-by-policy).
- **Private** — configured rooms with a `RoomPolicy` row whose
  `default_allow_deny=DENY`.
- **Stale** — `RoomPolicy` rows whose `room_id` is **not** present
  in the installation YAML. Each entry is suffixed with the literal
  marker `STALE`. These rows are typically orphaned leftovers from
  a room rename or removal, and they cannot be inspected or cleaned
  up through the (non-deprecated) `room-authz` commands, which
  require a configured `ROOM_ID`. Use
  [`room-authz show --allow-stale`](#room-authz-show) to inspect a
  specific stale policy.

A fifth block lists any ACL entries whose stored `json_path` fails to
compile:

- **ACL entries with invalid JSONPath** — for each affected room, one
  line per offending entry showing the raw `json_path` and the
  compiler's error. An entry typically lands here when it was authored
  under a meta-config that registered filter functions which are no
  longer present. Use
  [`room-authz delete-acl-entry --allow-invalid-json-path`](#room-authz-delete-acl-entry)
  to remove such an entry.
- **ACL entries matching a null/empty claims token** — for each
  affected room, one line per entry whose stored `json_path` matches a
  synthetic token seeding each claim it references with JSON `null`,
  or an empty token. Presence tests and bare selectors count a `null`
  claim as matching, and `$`-root or constant filters match an empty
  token, so such an entry could grant when it shouldn't. Entries driven
  by registered filter functions (predicates) are deployment software
  and contribute no flags here.

When the installation's `authorization_db` is the in-memory
default (`sqlite://`), every configured room falls into the
**Default** bucket, the other three state buckets are empty, and no
ACL rows are persisted so the invalid-JSONPath block is empty.

When the authorization database cannot be reached at all — e.g. its
`authorization_db` names a Postgres server that isn't listening —
none of the blocks are printed. A single line reports the driver's
error instead:

```text
ERROR: authorization database unreachable: <error>
```

#### Exit Status

- `0` when the **Stale** bucket is empty, and no ACL `json_path` fails
  to compile or matches a null/empty claims token.
- `1` when at least one stale row is detected, at least one
  `ACLEntry.json_path` fails to validate, or at least one entry matches
  a null/empty claims token. In `-q` / `--quiet` mode, the
  errors are emitted to stdout as JSON of the form:

  ```json
  {
    "room_authz": {
      "stale_rooms": ["<room_id>", "..."],
      "invalid_acls": {
        "<room_id>": [["<json_path>", "<error>"], "..."]
      },
      "null_matching_acls": {
        "<room_id>": [["<json_path>", "<token-json>"], "..."]
      }
    }
  }
  ```

  Each sub-key is absent when its corresponding block is empty.

- `1` when the authorization database is unreachable, reported in
  `-q` / `--quiet` mode as:

  ```json
  {"room_authz": {"unreachable": "<error>"}}
  ```

#### Examples

Inspect the room/authz state of the example installation:

```bash
soliplex-cli audit room-authz example/installation.yaml
```

CI-friendly check that no stale policies remain:

```bash
soliplex-cli audit -q room-authz example/installation.yaml
```

### `audit completions`

List the OpenAI-compatible completion endpoints declared in the
installation configuration, and validate that each one converts cleanly
to its runtime model. Each completion exposes a Soliplex agent as a
`/v1/chat/completions`-style endpoint so that existing OpenAI-client
code can talk to it unchanged.

```bash
soliplex-cli audit [OPTIONS] completions [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Output

For each completion endpoint declared in the installation, a two-line
entry is printed:

```text
- [ <completion_id> ] <name>:
  OK
```

`<completion_id>` is the key Soliplex uses internally to refer to the
endpoint; `<name>` is the human-readable label. Descriptions, model
bindings, and authorization rules are not shown — use
`audit all` (or read the YAML directly) to inspect those. If
the completion fails runtime-model validation, the `OK` line is
replaced by `ERROR: <message>`.

#### Behavior Notes

- **Bypasses authorization.** Like `audit rooms`, this command
  deliberately lists every completion configured in the installation,
  regardless of which endpoints any given user would be authorized to
  reach at runtime. It reflects configuration, not per-user visibility.

#### Exit Status

- `0` — every declared completion validated.
- `1` — at least one completion failed runtime-model validation. In
  `--quiet` mode, the per-completion errors are printed as JSON on
  stdout before exit.

#### Examples

List completions for the full installation example:

```bash
soliplex-cli audit completions example/installation.yaml
```

Audit a directory-style installation:

```bash
soliplex-cli audit completions example/
```

### `audit quizzes`

List the quiz question files declared in the installation configuration,
and validate that each `*.json` file under each configured quizzes path
loads and parses cleanly.

```bash
soliplex-cli audit [OPTIONS] quizzes [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Output

Each configured quizzes path is printed once as a header, followed by a
`- Question file: <name>` row for each `*.json` file found under that
path:

```text
Quiz path: <path>
- Question file: <name>
  OK
```

`<path>` is a directory configured in the installation's
`quizzes_paths`; `<name>` is the question file's full filename. If a
quiz file fails to load or parse, the `OK` line is replaced by
`Invalid quiz file: <message>`.

#### Exit Status

- `0` — every quiz file loaded and parsed.
- `1` — at least one quiz file failed to load or parse. In `--quiet`
  mode, the per-file errors are printed as JSON on stdout before exit.

#### Examples

List quizzes for the full installation example:

```bash
soliplex-cli audit quizzes example/installation.yaml
```

Audit a directory-style installation:

```bash
soliplex-cli audit quizzes example/
```

### `audit skills`

List the Agent Skills declared in the installation configuration and
run two complementary validation passes against them: (1) for each
configured `skill_config`, surface any errors recorded at load time;
(2) for each `SKILL.md`-bearing directory found under the configured
filesystem skills paths, run the full `skills_ref` validator.

```bash
soliplex-cli audit [OPTIONS] skills [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Output

The output has three parts. First, each configured skill is listed with
its kind, identifier, and description:

```text
- [ <kind>:<skill_name>  ]
  <description>
```

`<kind>` names the skill source type (e.g., the mechanism used to
discover or load it); `<skill_name>` is the identifier Soliplex uses
internally.

If a skill recorded errors at load time, its description is replaced
by a list of errors:

```text
- [ <kind>:<skill_name>  ]
  Validation errors:
  - <first error message>
  - <second error message>
```

Second, each filesystem skills path is walked, and every discovered
`SKILL.md` directory is run through the `skills_ref` validator:

```text
Filesystem skills path: <path>
- <skill_dir_name>
  OK
```

If validator errors are reported for a discovered directory, its `OK`
line is replaced by one line per error.

Third, any skill name discovered under more than one filesystem skills
path is reported, with every path that holds a copy:

```text
Duplicated filesystem skill: <skill_dir_name>
- <first_path>
- <second_path>
```

Skills share one namespace, keyed by name, so Soliplex keeps only one
copy and drops the others without a warning. Give each skill a unique
name.

#### Exit Status

- `0` — every configured skill loaded cleanly and passed the `skills_ref`
  validator; no duplicated skills were found.
- `1` — any of: a configured skill recorded load-time errors, a configured
  skill failed validation, or a skill name was duplicated.

In `--quiet` mode, the errors are printed as JSON on stdout before exit,
with top-level keys for each check which had errors:

    - `skills` (per-name configured-skill errors)
    - `skills_filesystem` (per-path filesystem-validator errors)
    - `skills_filesystem_duplicates` (paths holding duplicated skill names)

#### Examples

List skills for the full installation example:

```bash
soliplex-cli audit skills example/installation.yaml
```

Audit a directory-style installation:

```bash
soliplex-cli audit skills example/
```

### `audit logging`

Show the Python-logging configuration referenced by the installation,
and validate that the configured YAML file (if any) loads and parses.

```bash
soliplex-cli audit [OPTIONS] logging [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Output

If the installation does not configure a `logging_config_file`, a single
line is printed:

```text
OK (defaults)
```

Otherwise, the configured path is shown along with the parsed YAML and
the installation's request-headers / token-claims maps:

```text
Logging config: <path>
<parsed YAML as a Python dict>
Headers map: <headers_map>
Claims map: <claims_map>
OK
```

If the file cannot be opened or fails to parse as YAML, the listing is
truncated after the path and the error message is printed in place of
the parsed body and `OK` line.

#### Exit Status

- `0` — no logging file configured, or the configured file loaded and
  parsed cleanly.
- `1` — the configured `logging_config_file` could not be opened or
  failed to parse as YAML. In `--quiet` mode, the error is printed as
  JSON (under the key `logging`) on stdout before exit.

#### Examples

Show the logging config for an installation that defines one:

```bash
soliplex-cli audit logging example/installation-openai.yaml
```

Confirm the default-logging path for an installation that does not
configure one:

```bash
soliplex-cli audit logging example/minimal.yaml
```

### `audit logfire`

Show the Logfire configuration referenced by the installation. This
subcommand performs no validation that can fail — it is a read-only
view of the YAML body that Soliplex would hand to Logfire at startup.

```bash
soliplex-cli audit [OPTIONS] logfire [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Output

If the installation does not configure a `logfire_config`, a single
line is printed:

```text
OK (defaults)
```

Otherwise, the configured Logfire body is printed as YAML, followed by
`OK`:

```text
<parsed YAML body>
OK
```

#### Exit Status

- Always `0`.

#### Examples

Show the Logfire body for an installation that defines one:

```bash
soliplex-cli audit logfire example/installation-openai.yaml
```

Confirm the defaults branch for an installation that does not configure
Logfire:

```bash
soliplex-cli audit logfire example/minimal.yaml
```

### `audit ollama`

For each Ollama server URL referenced by the installation, fetch the
list of models currently available on the server (via the `/api/tags`
endpoint) and compare it against the set of model names the
installation requires for that URL. Models named by the installation
but absent from the server are reported as needing to be pulled.

By default this confirms only that a model is *installed*. Pass
`-r` / `--check-responsive` to additionally send each installed model a
minimal chat-completion request (to the same OpenAI-compatible
`/v1/chat/completions` endpoint the application uses) and flag any model
that fails to answer. This is slower — it contacts every installed
model — and is therefore opt-in.

```bash
soliplex-cli audit [OPTIONS] ollama [INSTALLATION_CONFIG_PATH]
```

See [Group Options](#group-options) for the available `[OPTIONS]`.

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Options

- `-r` / `--check-responsive` — also confirm each installed model
  answers a minimal chat-completion request. Only models that are both
  required and installed are probed; missing models are reported as
  missing, not unresponsive.

#### Output

A `Configured Ollama URLs` rule is printed, followed by one entry per
URL referenced by the installation:

```text
- <url>
  OK | MISSING: <comma-separated model names> | ERROR: <reason>
```

When models are missing, the line directly below the `MISSING:` entry
points to the `ollama pull` command:

```text
  Run 'soliplex-cli ollama pull' to pull missing models.
```

With `--check-responsive`, any installed model that fails to answer is
listed under an `UNRESPONSIVE:` line, with the per-model error indented
below it:

```text
  UNRESPONSIVE: mistral
    - mistral: ('Connection refused',)
```

If the installation references no Ollama URLs, a single
`No Ollama URLs referenced by the installation.` line is printed and
the command exits cleanly.

#### Exit Status

- `0` — every required Ollama model is available on its server (or the
  installation references no Ollama URLs), and — under
  `--check-responsive` — every installed model answered.
- `1` — at least one server is unreachable, **or** at least one
  required model is missing from a reachable server, **or** — under
  `--check-responsive` — at least one installed model failed to answer.

When the group's `-q` / `--quiet` flag is in effect, a `1` exit is
accompanied by a single JSON document on stdout under the `ollama` key:

```json
{
  "ollama": {
    "http://a.example.com": {
      "missing_models": ["phi3"],
      "unresponsive_models": {"mistral": "('Connection refused',)"}
    },
    "http://b.example.com": {"unreachable": "('Connection refused',)"}
  }
}
```

A URL appears under `ollama` only when something went wrong on it;
reachable servers with no missing or unresponsive models are omitted
from the JSON. The `unresponsive_models` key is present only when
`--check-responsive` was requested.

#### Examples

Audit Ollama availability for an installation:

```bash
soliplex-cli audit ollama example/installation.yaml
```

Also verify that each installed model actually responds:

```bash
soliplex-cli audit ollama --check-responsive example/installation.yaml
```

Drive the audit from automation, capturing missing-models JSON:

```bash
soliplex-cli audit -q ollama example/installation.yaml
```

## `database`

Report and apply the Alembic migrations for the installation's two
SQLAlchemy databases, `agui` (thread persistence) and `authz`
(authorization). See [Database Migrations](migrations.md) for what the
revision tree is and how it is maintained.

Most deployments never need this group: Soliplex migrates its own
databases on the first writable open. It exists for the deployment which
has taken that job away from the application role -- the schema owned by
an administrative role, the application granted only DML -- and for anyone
who would rather migrate at a chosen moment than at the next restart.
That separation is configured by `migration_dburi` and `migration_policy`
(see [SQLAlchemy DBURIs](../config/dburis.md#migrations)). Only the
deliberate tools read the credential -- this group, and the one-off
bootstrap script behind
[#1367](https://github.com/soliplex/soliplex/issues/1367); the policy
binds everywhere, so a database it covers is refused by the server's
startup and by every other writable command rather than migrated with the
runtime credential.

It also works where the `alembic` CLI does not. Alembic reads
`script_location` from a source checkout's `pyproject.toml`, which no
deployment image carries; these commands read the revision tree out of the
installed `soliplex` package.

The group has no options of its own.

### Which DBURI, and whether at all

Every subcommand resolves, per database:

- **The DBURI to use** — the stanza's `migration_dburi` if it sets one,
  otherwise its `sync_dburi`. An installation which configures no
  `migration_dburi` therefore migrates exactly as it always did.
- **The policy in force** — the stanza's `migration_policy`, or
  `explicit` when a `migration_dburi` is configured and no policy is.
  `upgrade` and `downgrade` refuse a database whose policy is `disabled`;
  `status` reports it and carries on, since reporting is not migrating.

### `database status`

Report what each database has applied and what is still pending. Nothing
is created, migrated or stamped, so this is the pre-flight for the other
two subcommands.

```bash
soliplex-cli database status [OPTIONS] [INSTALLATION_CONFIG_PATH]
```

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Options

- `-d NAME` / `--database NAME` — limit the report to one database,
  `agui` or `authz`. Both are reported by default.

#### Output

A rule-decorated header naming the revision this release's tree ends at,
then, per database: the DBURI a migration would use with its password
masked, the policy in force, the revisions already applied, and those
still pending. Each revision is listed as its id followed by the message
naming the release it belongs to (e.g. `a1c7d3e90b42  soliplex-v0.80`).

A database which cannot be migrated as it stands is reported as a single
`ERROR:` line in place of its revision lists.

#### Exit Status

- `0` — every database in scope could be migrated as it stands, whatever
  is pending.
- `1` — at least one could not: it did not open, it holds tables with no
  `alembic_version` row (see
  [#1367](https://github.com/soliplex/soliplex/issues/1367)), or it is
  stamped at a revision this release does not have, which means the code
  was rolled back without downgrading its databases first.

### `database upgrade`

Migrate the databases forward.

```bash
soliplex-cli database upgrade [OPTIONS] [INSTALLATION_CONFIG_PATH]
```

#### Options

- `-d NAME` / `--database NAME` — limit the run to one database. Both
  move by default.
- `-r REV` / `--revision REV` — the revision to migrate to; `head` by
  default. With `--sql`, Alembic's `<from>:<to>` range form is accepted
  too.
- `--sql` — write the SQL to `<database>.sql` in the current directory
  instead of running it, for a deployment whose DDL somebody else
  applies. Each file covers that database's own pending range, read from
  its stamp, so the output is the delta rather than a replay from base.
  Passing an explicit `<from>:<to>` range skips reading the stamp, which
  is the only form that works when the databases cannot be reached from
  wherever the command runs.

#### Behavior Notes

- **All or nothing.** Both databases move in one Alembic run, committing
  together, and the whole run is refused if any target cannot be moved:
  its policy is `disabled`, it did not open, it is unstamped, or it is
  stamped by a newer release. `--database` narrows the run, which is what
  a configuration giving the two databases different policies needs.
- **Refusals are messages, not tracebacks.** A revision name the tree
  does not have, a database that will not open, a role the database
  refuses the DDL to: each is reported under a `Cannot upgrade` rule.

#### Exit Status

- `0` — every database in scope reached the requested revision, or its
  SQL was written.
- `1` — the run was refused, or Alembic failed.

### `database downgrade`

Migrate the databases back to an explicit revision. For the deployment
whose code is about to be rolled back: downgrade first, from the version
which still has these revisions, with every writer stopped.

```bash
soliplex-cli database downgrade [OPTIONS] INSTALLATION_CONFIG_PATH REVISION
```

#### Positional Arguments

- `INSTALLATION_CONFIG_PATH` — as above.
- `REVISION` — the revision to migrate back to. Required: there is no
  sensible default for going backwards.

#### Options

`-d` / `--database` and `--sql`, both as for `database upgrade`. There is
no `--revision`: the revision is the positional argument above, and under
`--sql` it accepts the same `<from>:<to>` range form -- which is what lets
a rollback be planned from somewhere that cannot reach the databases.

#### Exit Status

As for `database upgrade`, with refusals reported under a
`Cannot downgrade` rule.

### Examples

See what an upgrade would do, without doing it:

```bash
soliplex-cli database status /environment
```

Migrate both databases to the revision this release expects:

```bash
soliplex-cli database upgrade /environment
```

Migrate only the authorization database, where the two stanzas configure
different policies:

```bash
soliplex-cli database upgrade /environment --database authz
```

Hand the DDL to somebody else instead of applying it:

```bash
soliplex-cli database upgrade /environment --sql
```

Do the same where the databases cannot be reached from here, naming the
revision they stand at:

```bash
soliplex-cli database upgrade /environment --sql --revision 63edaa5987f6:head
```

Roll back to a previous release's head before rolling back the code:

```bash
soliplex-cli database downgrade /environment 63edaa5987f6
```

## `admin-users`

The `admin-users` group manages the installation's admin-user table.
Each admin entry is an RFC 9535 JSONPath query stored in the
installation's authorization database; a user whose OIDC token matches
any admin entry's query is granted administrator privileges by the
Soliplex authorization policy engine. The common case — an admin keyed
by email — is stored as `$[?$.email == "..."]`, mirroring how
`room-authz` ACL entries store their discriminators. The subcommands
below read from and modify that table directly, and check a user
against it.

This group replaces the flat `list-admin-users` / `add-admin-user` /
`clear-admin-users` commands; see [Renamed Commands](#renamed-commands).

These subcommands only make sense against a *persistent* authorization
database (configured via `authorization_db` in the installation
YAML). When the installation uses the default in-memory SQLite DB
(`sqlite://`), each command detects the RAM-based URI, prints a note
that the operation would be a no-op, and exits with status `1` without
touching the database. There is no override.

All seven commands share the following conventions (except where
[`check`](#admin-users-check) notes otherwise):

- Positional argument `INSTALLATION_CONFIG_PATH` — path to the
  installation configuration. May be a YAML file or a directory
  containing an `installation.yaml`. If omitted, falls back to the
  `SOLIPLEX_INSTALLATION_PATH` environment variable.
- On completion, the current admin-user list is dumped as a single
  JSON object on stdout (emitted via plain `print(...)`, not Rich, so
  the output pipes cleanly into `jq` or other tooling). Email-keyed
  admins surface as their email; an admin added with a non-email
  `--json-path` query surfaces as the raw query string:

  ```json
  {"admin_users": ["alice@example.com", "$[?$.role == \"admin\"]"]}
  ```

- The `-v` / `--verbose` and `-q` / `--quiet` flags at the **group**
  level (`soliplex-cli admin-users -v <subcommand> …`) toggle between
  the default JSON dump and a human-focused, Rich-rendered summary.
  Resolution: `--quiet` always forces JSON; `--verbose` (without
  `--quiet`) forces the human summary; with neither, the
  per-deployment default applies (currently JSON, set via
  `_DEFAULT_VERBOSE` in `cli/admin_users.py`). `--quiet` is intended
  as the override for scripts in a deployment that has flipped the
  default to verbose. Example verbose output:

  ```text
  ─── Admin users ───
  Admin users (2):
    1. alice@example.com
    2. bob@example.com
  ```

- The group-level `--cli-log-config PATH` option (also read from the
  `SOLIPLEX_CLI_LOG_CONFIG` environment variable) enables CLI audit
  logging by applying the named Python logging-config YAML; without it,
  the audit records these commands emit are suppressed so they don't
  intermingle with the JSON / human output. See
  [CLI Audit Logging](../config/logging.md#cli-audit-logging).

- Exit status is `0` on success, or `1` when the RAM-DB guard fires
  or any per-command precondition fails: for
  [`admin-users add`](#admin-users-add), when the discriminator
  selection is invalid or the resolved entry is already an admin; for
  [`admin-users delete`](#admin-users-delete), when the discriminator
  selection is invalid or no admin matches the resolved query; for
  [`admin-users from-yaml`](#admin-users-from-yaml), when an entry
  fails its discriminator check.

### `admin-users list`

Dump the current set of admin users from the installation's
authorization database without changing anything.

```bash
soliplex-cli admin-users list [OPTIONS] [INSTALLATION_CONFIG_PATH]
```

#### Examples

List admin users for a full installation:

```bash
soliplex-cli admin-users list example/installation.yaml
```

Extract just the emails with `jq`:

```bash
soliplex-cli admin-users list example/installation.yaml \
  | jq -r '.admin_users[]'
```

### `admin-users check`

Check whether the user identified by a
[service token](#service-token) is an admin user: that is, whether any
admin entry's query matches the token's claims. Nothing in the
authorization database is changed.

```bash
soliplex-cli admin-users check [OPTIONS] [INSTALLATION_CONFIG_PATH]
```

#### Options

- `-i PATH` / `--input PATH` — file from which the token is read. If
  omitted, or `-`, the token is read from stdin. Leading and trailing
  whitespace is ignored.

#### Output

Instead of the admin-user list, the command prints the outcome of the
check as a single JSON object on stdout:

```json
{"sub": "ops", "is_admin": true}
```

With the group-level `--verbose` flag, it prints a human-focused summary
instead, e.g.:

```text
─── Admin user ───
Subject: ops
```

#### Behavior Notes

- **The token is validated first,** as by
  [`service-token validate`](#service-token-validate): the command
  exits with status `1`, printing the reason on stderr and nothing on
  stdout, if the token's signature does not verify, it holds no `exp`,
  or it has expired, or if `URL_SAFE_TOKEN_SECRET` resolves only from a
  `random_chars` source.
- **The check is not audited.** Unlike the server's checks at the point
  of a privileged operation, it emits no admin-access audit record.
- **A stale admin entry never matches.** If an admin entry's stored
  `json_path` no longer compiles (e.g., it references a meta-config
  filter function that is no longer registered), the check skips it,
  as the server does, logging a warning on the `soliplex.authz`
  logger. Find such entries with
  [`audit admin-users`](#audit-admin-users), and remove them with
  [`admin-users delete --allow-invalid-json-path`](#admin-users-delete).
  With `--verbose`, a "not an admin user" result suggests running the
  audit.

#### Exit Status

- `0` — the token's user is an admin user.
- `1` — the token's user is not an admin user, the token is not valid,
  `URL_SAFE_TOKEN_SECRET` resolves only from a `random_chars` source,
  or the RAM-DB guard fires.
- `2` — a usage error, e.g. the input file does not exist.

#### Examples

Check that a token kept in a file belongs to an admin user:

```bash
soliplex-cli admin-users check example/installation.yaml \
  --input ~/.config/soliplex/ops.token
```

Gate a script on admin access, using a freshly-minted token:

```bash
soliplex-cli service-token mint example/installation.yaml \
  --claims '{"email": "alice@example.com"}' --expires-in 5m --quiet |
  soliplex-cli admin-users check example/installation.yaml > /dev/null &&
  echo "alice is an admin user"
```

### `admin-users add`

Insert a new admin entry into the installation's authorization database
and then dump the resulting list.

```bash
soliplex-cli admin-users add [OPTIONS] INSTALLATION_CONFIG_PATH [EMAIL]
```

Exactly one discriminator must be supplied, naming which user token(s)
the entry grants admin to: the positional `EMAIL` (shorthand for the
common case), `--preferred-username USERNAME`, or `--json-path QUERY`.
Each is stored as an RFC 9535 JSONPath query — `EMAIL` and
`--preferred-username` as `$[?$.email == "..."]` /
`$[?$.preferred_username == "..."]`, and `--json-path` verbatim (after
validation). `check_admin_access` admits a user when their token matches
any stored query, so `--json-path` can grant admin by an arbitrary
claim (e.g. group membership).

#### Positional Arguments

- `INSTALLATION_CONFIG_PATH` — as described above.
- `EMAIL` — optional; the email address to grant admin privileges,
  matched against the authenticated user's OIDC-asserted `email` claim.
  No format validation is performed by the CLI. Mutually exclusive with
  `--preferred-username` and `--json-path`.

#### Options

- `--preferred-username USERNAME` — grant admin by OIDC
  `preferred_username` claim. Mutually exclusive with `EMAIL` and
  `--json-path`.
- `--json-path QUERY` — grant admin to any user token matched by this
  RFC 9535 JSONPath query. The query is validated against the
  currently-loaded JSONPath environment (so meta-config-registered
  filter functions are usable); a malformed query is reported and the
  command exits non-zero. Mutually exclusive with `EMAIL` and
  `--preferred-username`.

#### Behavior Notes

- **Exactly one discriminator.** Supplying none — or more than one — of
  `EMAIL` / `--preferred-username` / `--json-path` is reported and the
  command exits with status `1` without touching the table.
- **Rejects duplicates.** Before inserting, the command checks whether
  the resolved query is already an admin. If it is, the command prints a
  note and exits with status `1` without touching the table — the
  `AdminUser.json_path` column is unique, so a blind second insert would
  otherwise fail with a backend-specific `IntegrityError`. Re-adding an
  already-present admin is thus a safe, non-destructive no-op, signalled
  by the non-zero exit code; run `admin-users list` to see the current
  set.

#### Examples

Grant admin privileges to a new operator by email:

```bash
soliplex-cli admin-users add example/installation.yaml alice@example.com
```

Grant admin by `preferred_username`, or by an arbitrary claim:

```bash
soliplex-cli admin-users add example/installation.yaml \
  --preferred-username alice
soliplex-cli admin-users add example/installation.yaml \
  --json-path '$[?$.groups[?@ == "admins"]]'
```

### `admin-users delete`

Remove a single admin entry from the installation's authorization
database and then dump the resulting list. The entry is identified by
the same parameter shape as [`admin-users add`](#admin-users-add):
exactly one of the positional `EMAIL`, `--preferred-username`, or
`--json-path` discriminator. The match is by string equality against
the stored `AdminUser.json_path`, so the same discriminator that
inserted the entry will remove it.

```bash
soliplex-cli admin-users delete [OPTIONS] INSTALLATION_CONFIG_PATH [EMAIL]
```

#### Positional Arguments

- `INSTALLATION_CONFIG_PATH` — as described above.
- `EMAIL` — optional; the email address to revoke admin from. Mutually
  exclusive with `--preferred-username` and `--json-path`.

#### Options

- `--preferred-username USERNAME` — revoke admin by OIDC
  `preferred_username` claim. Mutually exclusive with `EMAIL` and
  `--json-path`.
- `--json-path QUERY` — revoke admin from any user token matched by
  this RFC 9535 JSONPath query. By default the query is validated
  against the currently-loaded JSONPath environment; pass
  `--allow-invalid-json-path` to skip that check. Mutually exclusive
  with `EMAIL` and `--preferred-username`.
- `--allow-invalid-json-path` — skip JSONPath compile-validation of
  `--json-path` so a stored entry whose `json_path` no longer compiles
  (e.g. because the meta-config filter function it referenced has been
  removed) can still be matched and removed. Use the value reported by
  [`audit admin-users`](#audit-admin-users) verbatim.

#### Behavior Notes

- **Exactly one discriminator.** Same rule as
  [`admin-users add`](#admin-users-add): supplying none — or more than
  one — is reported and the command exits with status `1` without
  touching the table.
- **No match is an error.** If no admin row matches the resolved
  query, the command prints `<descriptor> is not an admin` and exits
  with status `1` so the operator can tell that the delete was a
  no-op.

#### Examples

Revoke admin from a single user by email:

```bash
soliplex-cli admin-users delete example/installation.yaml alice@example.com
```

Remove a stale entry reported by `audit admin-users`:

```bash
soliplex-cli admin-users delete \
  --json-path '$[?stale_filter_func($.email)]' \
  --allow-invalid-json-path \
  example/installation.yaml
```

### `admin-users clear`

Remove **every** row from the installation's admin-user table, then
dump the (now empty) list.

```bash
soliplex-cli admin-users clear [OPTIONS] [INSTALLATION_CONFIG_PATH]
```

#### Behavior Notes

- **Destructive.** This command is unconditional: there is no
  per-email filter, no confirmation prompt, and no backup is taken.
  Use [`admin-users delete`](#admin-users-delete) to remove a single
  admin without wiping the rest, or
  [`admin-users from-yaml`](#admin-users-from-yaml) to replace the
  entire admin set atomically.
- **Follow-up required.** After clearing, no user is an admin. If the
  installation relies on admin privileges for its bootstrap flow
  (e.g. to configure rooms or seed authorization), re-run
  `admin-users add` before restarting `serve`.

#### Examples

Drop all admins from a production-style installation:

```bash
soliplex-cli admin-users clear example/installation.yaml
```

Wipe-and-seed — start from a known state, then add a single admin:

```bash
soliplex-cli admin-users clear example/installation.yaml
soliplex-cli admin-users add example/installation.yaml alice@example.com
```

### `admin-users as-yaml`

Dump every admin user as a YAML document. This is the YAML counterpart
of [`list`](#admin-users-list) (which emits JSON), and the inverse of
[`from-yaml`](#admin-users-from-yaml).

```bash
soliplex-cli admin-users as-yaml [OPTIONS] [INSTALLATION_CONFIG_PATH]
```

#### Options

- `--output`, `-o PATH` — write the YAML to this file path. If
  omitted, the YAML is written to standard output with no console or
  rule decoration, so it is safe to pipe or redirect.

#### Behavior Notes

- **Structured per-entry shape.** Each admin row dumps as a dict with
  three discriminator slots (`preferred_username`, `email`,
  `json_path`); exactly one is non-null. An admin stored as the
  canonical `$[?$.email == "..."]` / `$[?$.preferred_username == "..."]`
  query is surfaced back under `email` / `preferred_username`; any
  other query is surfaced under `json_path`.
- **Empty table is empty list.** An installation with no admin rows
  dumps as `admin_users: []`.
- **Invalid `json_path` entries are tolerated.** A row whose stored
  query no longer compiles (e.g. it references a meta-config filter
  function that's no longer registered) is still emitted verbatim
  under `json_path`. The dump never raises.

#### Examples

Dump the admin set to standard output:

```bash
soliplex-cli admin-users as-yaml example/installation.yaml
```

Save the admin set to a file (e.g. to back it up or edit it):

```bash
soliplex-cli admin-users as-yaml \
  --output admins.yaml \
  example/installation.yaml
```

### `admin-users from-yaml`

Replace every admin entry with the rows in a YAML document. The YAML
uses the same shape produced by
[`as-yaml`](#admin-users-as-yaml), so the two commands round-trip.

```bash
soliplex-cli admin-users from-yaml [OPTIONS] [INSTALLATION_CONFIG_PATH]
```

#### Options

- `--input`, `-i PATH` — read the YAML from this file path. If
  omitted, the YAML is read from standard input.

#### Behavior Notes

- **Whole-table replace.** All existing admin rows are deleted; the
  rows in the YAML (if any) are then inserted.
- **`null` (or empty list) removes every admin.** Importing a `null`
  document, an empty `admin_users: []`, or a document with no
  `admin_users` key truncates the table.
- **Per-entry discriminator check.** Each entry must specify exactly
  one of `email`, `preferred_username`, or `json_path`; a malformed
  entry is reported and the command exits with status `1` without
  touching the table.
- **Stored `json_path` validity is enforced on insert.** The storage
  layer's `@validates` hook rejects a `json_path` that no longer
  compiles against the currently-loaded JSONPath environment. To
  re-import a YAML that includes such a query, ensure the meta-config
  that registered its filter functions is in place first.

#### Examples

Round-trip the admin set through a file (export, then re-import):

```bash
soliplex-cli admin-users as-yaml \
  --output admins.yaml \
  example/installation.yaml
soliplex-cli admin-users from-yaml \
  --input admins.yaml \
  example/installation.yaml
```

Copy the admin set from one installation onto another:

```bash
soliplex-cli admin-users as-yaml example/installation.yaml \
  | soliplex-cli admin-users from-yaml staging/installation.yaml
```

Wipe every admin via an empty document:

```bash
echo 'admin_users: []' \
  | soliplex-cli admin-users from-yaml example/installation.yaml
```

## `skill-authors`

The `skill-authors` group manages the users allowed to publish
[skillkit skills](../skillkit.md) through `POST /api/v1/skills`. Each
author entry is an RFC 9535 JSONPath query stored in the installation's
authorization database, matched against the user's token claims as
[`admin-users`](#admin-users) entries are. Admins publish without an
author entry.

The first author to publish a skill name owns it. Later versions of that
name come from the same author or from an admin.

The three commands share the conventions of `admin-users`:

- Positional argument `INSTALLATION_CONFIG_PATH`, falling back to the
  `SOLIPLEX_INSTALLATION_PATH` environment variable.
- An in-memory authorization database (`sqlite://`) makes each command
  exit with status `1` without touching it.
- On success, the current author list is printed as a single JSON object
  on stdout. Email-keyed authors show as their email, and any other entry
  as its query:

  ```json
  {"skill_authors": ["alice@example.com", "$[?$.groups[?@ == \"authors\"]]"]}
  ```

- The group-level `--cli-log-config PATH` option (also read from
  `SOLIPLEX_CLI_LOG_CONFIG`) enables CLI audit logging. See
  [CLI Audit Logging](../config/logging.md#cli-audit-logging).

### `skill-authors list`

Print the current skill authors.

```bash
soliplex-cli skill-authors list [OPTIONS] [INSTALLATION_CONFIG_PATH]
```

### `skill-authors add`

Add a skill author, then print the list.

```bash
soliplex-cli skill-authors add [OPTIONS] INSTALLATION_CONFIG_PATH [EMAIL]
```

Exactly one discriminator names the author: the positional `EMAIL`,
`--preferred-username USERNAME`, or `--json-path QUERY`, stored as in
[`admin-users add`](#admin-users-add). The command exits with status `1`
when the discriminator selection is invalid, when the query is already an
author, or when the query matches a token lacking the claims it names.

```bash
soliplex-cli skill-authors add example/installation.yaml alice@example.com
soliplex-cli skill-authors add example/installation.yaml \
  --json-path '$[?$.groups[?@ == "authors"]]'
```

### `skill-authors delete`

Remove a skill author, then print the list. The author's skills become
unowned, and only admins publish them afterwards.

```bash
soliplex-cli skill-authors delete [OPTIONS] INSTALLATION_CONFIG_PATH [EMAIL]
```

The discriminators are those of `skill-authors add`, matched by string
equality against the stored query. `--allow-invalid-json-path` skips the
JSONPath compile check, so an entry whose query no longer compiles can
still be removed. The command exits with status `1` when no author
matches.

```bash
soliplex-cli skill-authors delete example/installation.yaml alice@example.com
```

## `room-authz`

The `room-authz` group manages per-room authorization policies. Room-
level authorization lets the installation restrict which users can see
and interact with a given room, on top of the admin-user mechanism
described above. The subcommands below read from and modify the per-room
authorization policy stored in the installation's authorization
database.

This group replaces the flat `show-room-authz` command; see
[Renamed Commands](#renamed-commands).

### The Model in One Paragraph

Each room's authorization is captured by a `RoomPolicy` row plus zero or
more `ACLEntry` rows attached to it. A `RoomPolicy` has a
`default_allow_deny` flag (default: `DENY`) which governs **read**
access. An `ACLEntry` has an `allow_deny` flag plus a discriminator —
one of `everyone`, `authenticated`, `preferred_username`, `email`, or a
free-form `json_path` — used to decide whether it matches the caller's
token, plus a `permission` flag (`read`, `write`, or `admin`) scoping
the entry to that permission. (The `preferred_username` and `email`
discriminators are stored as equivalent `json_path` queries;
the row layout has just `everyone`, `authenticated`, and `json_path`
underneath.)

The first matching entry — scoped to the queried permission — wins. If
no entry scoped to that permission matches, read access falls back to
`default_allow_deny`, while write and admin access fall back to `DENY`:
only an entry explicitly scoped to `write` or `admin` can grant it.

The critical distinction to keep in mind is between **no policy row**
and **an empty policy row**:

- A room with **no `RoomPolicy` row at all** is treated as **public
  for read**: every authenticated user is allowed in, but write and
  admin operations remain denied unless explicitly granted. This is
  the default state of every room on a fresh authz database.
- A room with a `RoomPolicy` row and **no matching ACL entries** falls
  through for reads to `default_allow_deny`, which defaults to `DENY` —
  making the room effectively **private**. Write and admin access are
  denied unless an entry scoped to them grants it.

The nine commands below create, inspect, edit, and populate these
rows, and check a user's access against them.

### Shared Conventions

All nine commands share the following (except where
[`check`](#room-authz-check) notes otherwise):

- Positional argument `INSTALLATION_CONFIG_PATH` — as documented in the
  [`admin-users`](#admin-users) section. If omitted, falls back to
  `SOLIPLEX_INSTALLATION_PATH`.
- Positional argument `ROOM_ID` — the `id` of a configured room (the
  same identifier surfaced by `audit rooms`). The commands validate
  that `ROOM_ID` matches a room in the installation YAML; an
  unknown id prints an error (with the list of configured rooms,
  when any are defined) and exits with status `1` without touching
  the authorization database. The read-only [`show`](#room-authz-show)
  command supports an `--allow-stale` escape hatch for inspecting
  policies left behind by removed or renamed rooms; the other
  commands do not, so cleanup of stale rows still requires direct
  database tooling.
- As with `admin-users`, when the installation's `authorization_db`
  is the in-memory default (`sqlite://`), each command detects the
  RAM-based URI, prints a note that the operation would be a no-op,
  and exits with status `1` without touching the database. There is
  no override.
- On completion, the resulting `RoomPolicy` is dumped as a single JSON
  object on stdout (emitted via plain `print(...)`, not Rich). If no
  policy row exists for the room, `null` is printed instead.

  Example output:

  ```json
  {
    "room_id": "chat",
    "default_allow_deny": "DENY",
    "acl_entries": [
      {
        "allow_deny": "ALLOW",
        "permission": "READ",
        "everyone": false,
        "authenticated": false,
        "preferred_username": null,
        "email": "alice@example.com",
        "json_path": null
      }
    ]
  }
  ```

- The `-v` / `--verbose` and `-q` / `--quiet` flags at the
  **group** level (`soliplex-cli room-authz -v <subcommand> …`)
  toggle between the default JSON dump and a human-focused,
  Rich-rendered summary. Resolution: `--quiet` always forces JSON;
  `--verbose` (without `--quiet`) forces the human summary; with
  neither, the per-deployment default applies (currently JSON, set
  via `_DEFAULT_VERBOSE` in `cli/room_authz.py`). `--quiet` is
  intended as the override for scripts in a deployment that has
  flipped the default to verbose. Example verbose output:

  ```text
  ─── Room policy: chat ───
  Default: DENY READ (private -- denies callers that don't match an
  ALLOW READ entry).
  ACL entries (2):
    1. ALLOW READ  email=alice@example.com
    2. DENY READ   everyone
  ```

- The group-level `--cli-log-config PATH` option (also read from the
  `SOLIPLEX_CLI_LOG_CONFIG` environment variable) enables CLI audit
  logging by applying the named Python logging-config YAML; without it,
  the audit records these commands emit are suppressed so they don't
  intermingle with the JSON / human output. See
  [CLI Audit Logging](../config/logging.md#cli-audit-logging).

- Exit status is `0` on success (including when no policy row exists
  for the room), or `1` when the RAM-DB guard fires or `ROOM_ID`
  doesn't match a configured room.

### `room-authz show`

Dump the current `RoomPolicy` for a single room without changing it.

```bash
soliplex-cli room-authz show [OPTIONS] INSTALLATION_CONFIG_PATH ROOM_ID
```

#### Options

- `--allow-stale` — skip the configured-room check that the rest of
  the `room-authz` commands enforce. `show` will dump whatever
  policy row (if any) exists in the authorization database for the
  given `ROOM_ID`, even when the id isn't present in the
  installation's current YAML. Useful for inspecting stale policies
  left behind by a room rename or removal.

#### Examples

Inspect the policy for the `chat` room:

```bash
soliplex-cli room-authz show example/installation.yaml chat
```

Extract just the list of allowed emails with `jq`:

```bash
soliplex-cli room-authz show example/installation.yaml chat \
  | jq -r '.acl_entries[] | select(.allow_deny == "ALLOW") | .email'
```

A `null` response means no `RoomPolicy` row exists yet — i.e. the room
is in its default public (for read) state, with writes and admin
operations denied unless explicitly granted:

```bash
$ soliplex-cli room-authz show example/installation.yaml search
null
```

Entries whose stored `json_path` no longer compiles (e.g. it references
a meta-config filter function that's no longer registered) are still
dumped — the value comes back under `json_path` verbatim, so the dump
itself never raises. Use
[`audit room-authz`](#audit-room-authz) to surface such entries, and
[`delete-acl-entry --allow-invalid-json-path`](#room-authz-delete-acl-entry)
to remove them.

Inspect a stale policy for a room that has since been removed from
the YAML — without `--allow-stale` this would exit with status `1`:

```bash
soliplex-cli room-authz show --allow-stale \
  example/installation.yaml old-room-id
```

### `room-authz check`

Check whether the user identified by a
[service token](#service-token) has a permission on a room, as the
room's policy decides it. Nothing in the authorization database is
changed.

```bash
soliplex-cli room-authz check [OPTIONS] INSTALLATION_CONFIG_PATH ROOM_ID
```

#### Options

- `--permission PERMISSION` — required. The permission to check: one
  of `read`, `write`, or `admin`.
- `-i PATH` / `--input PATH` — file from which the token is read. If
  omitted, or `-`, the token is read from stdin. Leading and trailing
  whitespace is ignored.

#### Output

Instead of the room's policy, the command prints the outcome of the
check as a single JSON object on stdout:

```json
{"room_id": "chat", "permission": "write", "sub": "ops", "allowed": false}
```

With the group-level `--verbose` flag, it prints a human-focused summary
instead, e.g.:

```text
─── Denied: WRITE on chat ───
Subject: ops
```

#### Behavior Notes

- **The token is validated first,** as by
  [`service-token validate`](#service-token-validate): the command
  exits with status `1`, printing the reason on stderr and nothing on
  stdout, if the token's signature does not verify, it holds no `exp`,
  or it has expired, or if `URL_SAFE_TOKEN_SECRET` resolves only from a
  `random_chars` source.
- **The check is the room policy's alone.** It answers as the server's
  room-access checks do (see [the model](#the-model-in-one-paragraph)),
  without regard to whether the user is an
  [admin user](#admin-users): some server operations (e.g., file
  uploads) also allow admin users write access to every room.
- **The check is not audited.** Unlike the server's checks at the point
  of a gated operation, it emits no room-access audit record.
- **A stale ACL entry can only deny.** If one of the room's ACL
  entries has a stored `json_path` which no longer compiles (e.g., it
  references a meta-config filter function that is no longer
  registered), the check treats it as the server does: a `deny` entry
  matches every token, and an `allow` entry matches none, logging a
  warning on the `soliplex.authz` logger. Find such entries
  with [`audit room-authz`](#audit-room-authz), and remove them with
  [`room-authz delete-acl-entry --allow-invalid-json-path`](#room-authz-delete-acl-entry).
  With `--verbose`, a "denied" result suggests running the audit.

#### Exit Status

- `0` — the room's policy allows the permission.
- `1` — the room's policy denies the permission, the token is not
  valid, `URL_SAFE_TOKEN_SECRET` resolves only from a `random_chars`
  source, `ROOM_ID` doesn't match a configured room, or the RAM-DB
  guard fires.
- `2` — a usage error, e.g. `--permission` is missing or not one of
  `read`, `write`, or `admin`, or the input file does not exist.

#### Examples

Check that a token kept in a file grants write access to the `chat`
room:

```bash
soliplex-cli room-authz check example/installation.yaml chat \
  --permission write --input ~/.config/soliplex/ops.token
```

Gate a script on read access, using a freshly-minted token:

```bash
soliplex-cli service-token mint example/installation.yaml \
  --claims '{"email": "alice@example.com"}' --expires-in 5m --quiet |
  soliplex-cli room-authz check example/installation.yaml chat \
    --permission read > /dev/null &&
  echo "alice may read chat"
```

### `room-authz as-yaml`

Dump a room's `RoomPolicy` and ACL entries as YAML. This is the YAML
counterpart of [`show`](#room-authz-show) (which emits JSON), and the
inverse of [`from-yaml`](#room-authz-from-yaml).

```bash
soliplex-cli room-authz as-yaml [OPTIONS] INSTALLATION_CONFIG_PATH ROOM_ID
```

#### Options

- `--output`, `-o PATH` — write the YAML to this file path. If
  omitted, the YAML is written to standard output with no console or
  rule decoration, so it is safe to pipe or redirect.
- `--allow-stale` — skip the configured-room check, so a policy left
  behind by a removed or renamed room can still be dumped (same
  semantics as [`show`](#room-authz-show)).

#### Behavior Notes

- **Per-entry shape mirrors `ACLEntry`.** Each entry dumps with the
  same fields as the public `ACLEntry` model, including the entry's
  `permission` scope (`READ` / `WRITE` / `ADMIN`): an entry stored as
  a `preferred_username` or `email` query is surfaced back under
  `preferred_username` / `email` (with `json_path: null`), and a
  general-purpose query is surfaced under `json_path`. The document
  re-loads cleanly via [`from-yaml`](#room-authz-from-yaml).
- **No policy dumps as `null`.** A room with no `RoomPolicy` row dumps
  as a `null` document.
- **Invalid `json_path` entries are tolerated.** The YAML is built
  directly from the stored rows rather than via the pydantic model,
  so an entry whose query no longer compiles (e.g. it references a
  meta-config filter function that's no longer registered) is still
  emitted verbatim under `json_path`. The dump never raises. Such an
  entry will not survive a [`from-yaml`](#room-authz-from-yaml)
  re-import unless the meta-config that registered its filter
  functions is in place — the storage layer's `@validates` hook
  rejects it on insert.

#### Exit Status

- `0` on success.
- `1` when the `ROOM_ID` is not configured and `--allow-stale` was not
  passed, or when the RAM-DB guard fires.

#### Examples

Dump the `chat` policy to standard output:

```bash
soliplex-cli room-authz as-yaml example/installation.yaml chat
```

Save a policy to a file (e.g. to back it up or edit it):

```bash
soliplex-cli room-authz as-yaml \
  --output chat-policy.yaml \
  example/installation.yaml chat
```

### `room-authz from-yaml`

Load a room's `RoomPolicy` and ACL entries from YAML, replacing any
existing policy for the target room. The YAML uses the same shape
produced by [`as-yaml`](#room-authz-as-yaml), so the two commands
round-trip.

```bash
soliplex-cli room-authz from-yaml [OPTIONS] INSTALLATION_CONFIG_PATH [ROOM_ID]
```

#### Arguments

- `ROOM_ID` (optional) — the target room. If omitted, the `room_id`
  recorded in the input YAML is used.

#### Options

- `--input`, `-i PATH` — read the YAML from this file path. If
  omitted, the YAML is read from standard input.

#### Behavior Notes

- **Target room resolution.** When `ROOM_ID` is given it is
  authoritative — the policy is written for `ROOM_ID` regardless of
  the `room_id` recorded in the YAML (useful for copying one room's
  policy onto another). When `ROOM_ID` is omitted, the YAML's own
  `room_id` is used.
- **Whole-policy replace.** Any existing policy for the target room
  (and all its ACL entries) is replaced by the imported one.
- **`null` removes the policy.** Importing a `null` document deletes
  the target room's `RoomPolicy` entirely, returning it to the default
  public (for read) state.
- **Configured-room check.** Unlike [`as-yaml`](#room-authz-as-yaml),
  `from-yaml` always requires the target room to be configured in the
  installation's YAML; there is no `--allow-stale` escape hatch.

#### Exit Status

- `0` on success.
- `1` when no target room can be resolved (a `null` import with no
  `ROOM_ID`), when the target room is not configured, or when the
  RAM-DB guard fires.

#### Examples

Round-trip a policy through a file (export, then re-import):

```bash
soliplex-cli room-authz as-yaml \
  --output chat-policy.yaml \
  example/installation.yaml chat
soliplex-cli room-authz from-yaml \
  --input chat-policy.yaml \
  example/installation.yaml chat
```

Copy the `chat` policy onto the `search` room (the explicit `ROOM_ID`
overrides the `room_id` in the piped YAML):

```bash
soliplex-cli room-authz as-yaml example/installation.yaml chat \
  | soliplex-cli room-authz from-yaml example/installation.yaml search
```

Apply a policy to whichever room its YAML names (omit `ROOM_ID`):

```bash
soliplex-cli room-authz from-yaml \
  --input chat-policy.yaml \
  example/installation.yaml
```

### `room-authz make-private`

Ensure a room is private by inserting an empty `RoomPolicy` row
(`default_allow_deny=DENY`, no ACL entries) when none exists for the
room. Idempotent for rooms that are already private; refuses to
silently overwrite an existing public-by-policy room unless
`--update` is passed.

This is the non-destructive counterpart to `clear --make-room-private`:
no existing ACL entries are deleted by this command.

```bash
soliplex-cli room-authz make-private [OPTIONS] INSTALLATION_CONFIG_PATH ROOM_ID
```

#### Options

- `--update` — when an existing `RoomPolicy` row is found with
  `default_allow_deny=ALLOW`, flip it in place to `DENY`. ACL entries
  are preserved either way. Without this flag, encountering an
  `ALLOW` policy is treated as an error (see Exit Status below).

#### Behavior Notes

- **Non-destructive.** ACL entries are never deleted. If a
  `RoomPolicy` already exists and is already private
  (`default_allow_deny=DENY`), the command is a no-op and the
  existing policy — including all its ACL entries — is dumped
  unchanged.
- **Public-no-row vs. public-by-policy.** A room with no policy row
  at all is the default public (for read) state; this command
  transitions it directly to private (`DENY`, no entries) without
  needing `--update`. A room with an explicit policy whose
  `default_allow_deny=ALLOW` is a deliberately public-by-policy
  room — the command refuses to flip it without `--update`, so an
  operator who relied on the explicit ALLOW isn't silently overridden.
- **Pairs with `add-acl-entry`.** Run `make-private` first to lock
  the room down, then use
  [`add-acl-entry`](#room-authz-add-acl-entry) to grant access to
  specific users.

#### Exit Status

- `0` on success — policy created, already private, or successfully
  flipped to `DENY` under `--update`.
- `1` when the existing policy has `default_allow_deny=ALLOW` and
  `--update` is not passed, or when the RAM-DB guard fires.

#### Examples

Make the `chat` room private as a fresh setup step:

```bash
soliplex-cli room-authz make-private example/installation.yaml chat
```

Re-run safely — the room is already private, so the command is a
no-op and dumps the existing policy:

```bash
soliplex-cli room-authz make-private example/installation.yaml chat
```

Flip an explicitly public-by-policy room to private while preserving
any existing ALLOW ACL entries (so previously-listed users keep
access and everyone else is now denied):

```bash
soliplex-cli room-authz make-private --update \
  example/installation.yaml chat
```

Make-private then grant a single user explicit access:

```bash
soliplex-cli room-authz make-private example/installation.yaml chat
soliplex-cli room-authz add-acl-entry \
  --allow --email alice@example.com \
  example/installation.yaml chat
```

### `room-authz make-public`

Ensure a room is public for read (WRITE and ADMIN remain granted only
by entries scoped to them). Inverse of `make-private`: a room with no
`RoomPolicy` row is already public-to-all-authenticated-users, so the
command is a no-op in that case; a room with an existing policy whose
`default_allow_deny=ALLOW` is also already public-by-policy, again a
no-op. The command refuses to silently flip a private room
(`default_allow_deny=DENY`) to public unless `--update` is passed.

Existing ACL entries are preserved; the command only ever toggles
`default_allow_deny`.

```bash
soliplex-cli room-authz make-public [OPTIONS] INSTALLATION_CONFIG_PATH ROOM_ID
```

#### Options

- `--update` — when an existing `RoomPolicy` row is found with
  `default_allow_deny=DENY`, flip it in place to `ALLOW`. ACL entries
  are preserved either way. Without this flag, encountering a `DENY`
  policy is treated as an error (see Exit Status below).

#### Behavior Notes

- **Non-destructive.** ACL entries are never deleted. After
  `--update`, any existing `ALLOW` entries become redundant (everyone
  is now allowed by default) and any existing `DENY` entries continue
  to block their specific users; if that's not what you want, follow
  up with [`clear-acl`](#room-authz-clear-acl) and rebuild.
- **No row needed for "public."** Unlike `make-private`, this command
  does not create a `RoomPolicy` row in the no-row case — the room
  is already in the default public (for read) state. As a result,
  the JSON dump may be `null` after a successful run.

#### Exit Status

- `0` on success — already public, or successfully flipped to
  `ALLOW` under `--update`.
- `1` when the existing policy has `default_allow_deny=DENY` and
  `--update` is not passed, or when the RAM-DB guard fires.

#### Examples

Confirm a room is public (no-op when already in the default state):

```bash
soliplex-cli room-authz make-public example/installation.yaml chat
```

Flip a previously-private room to public while preserving its ACL
entries (so any `DENY` entries continue to block their specific
users):

```bash
soliplex-cli room-authz make-public --update \
  example/installation.yaml chat
```

Open a room back up *and* drop its ACL entries — combine with
[`clear-acl`](#room-authz-clear-acl):

```bash
soliplex-cli room-authz make-public --update example/installation.yaml chat
soliplex-cli room-authz clear-acl example/installation.yaml chat
```

### `room-authz add-acl-entry`

Add an `ACLEntry` to a room's `RoomPolicy`. The entry's allow/deny
flag is selected with `--allow` or `--deny`; the entry's
permission scope is selected with `--permission`; the entry's
discriminator (what it matches against the caller's token) is
selected with one of `--everyone`, `--authenticated`, `--json-path`,
`--preferred-username`, or `--email`.

The room must already have a `RoomPolicy` row — run
[`make-private`](#room-authz-make-private) or
[`make-public`](#room-authz-make-public) first to establish the
policy's `default_allow_deny`. This avoids silently flipping a
public room to private as a side effect of adding the first entry.

```bash
soliplex-cli room-authz add-acl-entry [OPTIONS] INSTALLATION_CONFIG_PATH ROOM_ID
```

#### Options

Exactly one of:

- `--allow` — the entry grants access.
- `--deny` — the entry denies access.

Exactly one of (the discriminator — what the entry matches on):

- `--everyone` — matches every request, regardless of token. Useful
  as a catch-all that sets effective behavior independent of the
  policy's `default_allow_deny`.
- `--authenticated` — matches any caller with a valid OIDC token,
  regardless of identity.
- `--json-path TEXT` — matches when the [RFC 9535][rfc9535] JSONPath
  query `TEXT` selects at least one node from the caller's token.
  This is the underlying claim discriminator; the two options below
  are convenience aliases for the common equality case. The query is
  validated against the currently-loaded JSONPath environment (so
  meta-config-registered filter functions are usable); a malformed
  query is reported and the command exits non-zero.
- `--preferred-username TEXT` — convenience alias matching a caller
  whose OIDC `preferred_username` claim equals `TEXT`. Stored as the
  equivalent `--json-path` query `$[?$.preferred_username == "TEXT"]`.
- `--email TEXT` — convenience alias matching a caller whose OIDC
  `email` claim equals `TEXT`. Stored as the equivalent `--json-path`
  query `$[?$.email == "TEXT"]`.

Plus (the permission scope):

- `--permission read|write|admin` — scope the entry to that
  permission. A `write`- or `admin`-scoped entry grants/denies that
  permission for matched callers without affecting read
  adjudication: reads always fall back to the policy's
  `default_allow_deny`, while write and admin access fall back to
  `DENY` — only an entry scoped to the same permission can grant
  them (see [The Model in One Paragraph](#the-model-in-one-paragraph)).

[rfc9535]: https://www.rfc-editor.org/rfc/rfc9535

#### Behavior Notes

- **Existing policy required.** If no `RoomPolicy` row exists for the
  room, the command prints an error and exits with status `1`. Run
  `make-private` (or `make-public`) first.
- **Dedup is per-discriminator, per-permission.** Adding an entry
  whose discriminator and permission match an existing entry on the
  policy deletes the existing entry before inserting the new one.
  Adding `--allow --email alice@x.y` replaces any prior `read`-scoped
  `email=alice@x.y` entry (whether previously `ALLOW` or `DENY`);
  adding `--allow --permission write --email alice@x.y` leaves any
  prior `read`-scoped entry for the same email in place. Entries keyed
  by other discriminators (`--preferred-username alice`,
  `--email bob@x.y`, etc.) are left alone.
- **First-match-wins, in insertion order.** For each permission, the
  entries scoped to it are checked in their creation order at request
  time; the first one whose discriminator matches the caller wins (see
  `ACLEntry.check_token`). This means a `--deny --email alice@x.y`
  added *after* a `--allow --everyone` will still keep Alice out,
  because the `email` entry matches her token before the catch-all
  fires — but only if Alice's row was created *before* the
  `--everyone` row. When ordering matters, build the policy from
  most-specific to least-specific.

#### Exit Status

- `0` on success.
- `1` when `--allow`/`--deny` are both passed or both omitted; when
  no (or more than one) discriminator option is supplied; when no
  `RoomPolicy` exists for the room; or when the RAM-DB guard fires.
- `2` when `--permission` is omitted or names an unknown permission
  (usage errors; the command is not run at all).

#### Examples

Grant a single user access to a private room:

```bash
soliplex-cli room-authz add-acl-entry \
  --allow \
  --permission read \
  --email alice@example.com \
  example/installation.yaml chat
```

Block a single user on a public-by-policy room:

```bash
soliplex-cli room-authz add-acl-entry \
  --deny \
  --permission read \
  --email mallory@example.com \
  example/installation.yaml chat
```

Open the room to every authenticated user, on top of an existing
private policy (useful for temporarily widening access without
flipping `default_allow_deny`):

```bash
soliplex-cli room-authz add-acl-entry \
  --allow \
  --permission read \
  --authenticated \
  example/installation.yaml chat
```

Keyed by `preferred_username` instead of `email`:

```bash
soliplex-cli room-authz add-acl-entry \
  --allow \
  --permission read \
  --preferred-username alice \
  example/installation.yaml chat
```

Catch-all `DENY` for a public-by-policy room, with selective ALLOW
exceptions added beforehand (because earlier entries win):

```bash
soliplex-cli room-authz make-public example/installation.yaml chat
soliplex-cli room-authz add-acl-entry \
  --allow \
  --permission read \
  --email alice@example.com \
  example/installation.yaml chat
soliplex-cli room-authz add-acl-entry \
  --deny \
  --permission read \
  --everyone \
  example/installation.yaml chat
```

Grant a user write access (explicitly scoped, so who can read the room
is unaffected, and the policy's `default_allow_deny` is not consulted
for writes):

```bash
soliplex-cli room-authz add-acl-entry \
  --allow --permission write --email alice@example.com \
  example/installation.yaml chat
```

### `room-authz delete-acl-entry`

Delete a single `ACLEntry` from a room's `RoomPolicy`. The entry is
identified by the same parameter shape as
[`add-acl-entry`](#room-authz-add-acl-entry): the combination of
`--allow`/`--deny`, one discriminator option (`--everyone`,
`--authenticated`, `--json-path`, `--preferred-username`, or
`--email`), and a `--permission` scope.

The room must already have a `RoomPolicy` row with at least one ACL
entry matching the supplied parameters. If no match is found, the
command exits with status `1` so the operator can tell that the
delete was a no-op.

```bash
soliplex-cli room-authz delete-acl-entry [OPTIONS] INSTALLATION_CONFIG_PATH ROOM_ID
```

#### Options

Exactly one of:

- `--allow` — match an `ALLOW` entry.
- `--deny` — match a `DENY` entry.

Exactly one of (the discriminator):

- `--everyone` — match an `everyone` entry.
- `--authenticated` — match an `authenticated` entry.
- `--json-path TEXT` — match an entry whose JSONPath query equals
  `TEXT`. This is the underlying claim discriminator; the two options
  below are convenience aliases for the common equality case.
- `--preferred-username TEXT` — convenience alias matching the entry
  stored as the equivalent `--json-path` query
  `$[?$.preferred_username == "TEXT"]`.
- `--email TEXT` — convenience alias matching the entry stored as the
  equivalent `--json-path` query `$[?$.email == "TEXT"]`.

Plus (the permission scope):

- `--permission read|write|admin` — match entries scoped to this
  permission. The match on permission is exact: a `write`-scoped
  entry is removed only by a delete carrying `--permission write`.

Optional:

- `--allow-invalid-json-path` — skip JSONPath compile-validation of
  `--json-path` so a stored entry whose `json_path` no longer compiles
  (e.g. because the meta-config filter function it referenced has been
  removed) can still be matched and removed. Use the value reported by
  [`audit room-authz`](#audit-room-authz) verbatim. Has no effect with
  any other discriminator (the canonical `preferred_username` / `email`
  forms always validate).

#### Behavior Notes

- **Exact match on (allow/deny, permission, discriminator).** An
  entry with the same discriminator but the opposite allow/deny flag —
  or scoped to a different permission — is *not* a match. To swap an
  entry from `DENY` to `ALLOW` for the same discriminator and
  permission, just call
  [`add-acl-entry`](#room-authz-add-acl-entry) with the new flag —
  its per-discriminator dedup will replace the existing row.
- **Policy preserved.** Only the matching ACL entries are removed;
  the `RoomPolicy` row remains. The room's `default_allow_deny`
  is unchanged.
- **Multiple matches.** If the database somehow contains more than
  one entry matching the supplied parameters (which the CLI cannot
  produce on its own, but a seed YAML or direct DB write could),
  all matches are deleted.

#### Exit Status

- `0` on success — at least one matching entry was deleted.
- `1` when `--allow`/`--deny` are both passed or both omitted; when
  no (or more than one) discriminator option is supplied; when no
  `RoomPolicy` exists for the room; when no entry matches the
  supplied parameters; or when the RAM-DB guard fires.
- `2` when `--permission` is omitted or names an unknown permission
  (usage errors; the command is not run at all).

#### Examples

Revoke a single user's access:

```bash
soliplex-cli room-authz delete-acl-entry \
  --allow \
  --permission read \
  --email alice@example.com \
  example/installation.yaml chat
```

Remove a `DENY` blocking a specific user, so they fall back to the
policy's `default_allow_deny`:

```bash
soliplex-cli room-authz delete-acl-entry \
  --deny \
  --permission read \
  --email mallory@example.com \
  example/installation.yaml chat
```

Lift a temporary `--allow --authenticated` catch-all that was added
to widen access while keeping the policy private:

```bash
soliplex-cli room-authz delete-acl-entry \
  --allow \
  --permission read \
  --authenticated \
  example/installation.yaml chat
```

Remove a stale ACL entry reported by `audit room-authz`:

```bash
soliplex-cli room-authz delete-acl-entry \
  --allow \
  --permission read \
  --json-path '$[?stale_filter_func($.email)]' \
  --allow-invalid-json-path \
  example/installation.yaml chat
```

### `room-authz clear-acl`

Delete every `ACLEntry` attached to a room's `RoomPolicy` while
leaving the policy itself in place. The room's `default_allow_deny`
setting is preserved: a private room (`DENY`) stays private and now
denies *everyone* (no ACL entries left to grant exceptions); a
public-by-policy room (`ALLOW`) stays public-by-policy.

```bash
soliplex-cli room-authz clear-acl [OPTIONS] INSTALLATION_CONFIG_PATH ROOM_ID
```

#### Behavior Notes

- **Policy preserved.** The `RoomPolicy` row is not deleted, only
  its ACL entries; pair with `make-private` or `make-public` if
  you also need to change the room's `default_allow_deny`.
- **No-op on the no-row case.** If no `RoomPolicy` exists for the
  room, the command makes no changes and dumps `null`. (There are
  no ACL entries to clear without a parent policy.)
- **Destructive and unconditional.** There is no per-discriminator
  filter and no confirmation prompt — every ACL entry on the policy
  is removed in one call. If you want to revoke a single user, use
  your database tooling or rebuild the ACL with repeated
  [`add-acl-entry`](#room-authz-add-acl-entry) calls.
- **"Lock everyone out, then re-grant" primitive.** Run
  `clear-acl` on a private room and the policy row stays in place
  with zero allowed users; follow up with
  [`add-acl-entry`](#room-authz-add-acl-entry) to re-grant access
  to a fresh set of users.

#### Examples

Strip every ACL entry from the `chat` room while keeping it
private (no one can get in until `add-acl-entry` is run again):

```bash
soliplex-cli room-authz clear-acl example/installation.yaml chat
```

Reset-and-seed — clear all existing access without changing the
room's privacy setting, then grant one user:

```bash
soliplex-cli room-authz clear-acl example/installation.yaml chat
soliplex-cli room-authz add-acl-entry \
  --allow --email alice@example.com \
  example/installation.yaml chat
```

## `service-token`

The `service-token` group mints and validates service tokens: bearer
tokens which let a client (e.g., `curl`, or an operator's script) call the
Soliplex API without an OIDC login. A service token carries the claims given
when it was minted, plus its issue (`iat`) and expiry (`exp`) times, signed
with the installation's
[`URL_SAFE_TOKEN_SECRET`](../config/secrets.md#url_safe_token_secret).

The server accepts a service token wherever it accepts an OIDC access
token, as `Authorization: Bearer <token>`, and treats its claims as the
user's: authorization (admin users, room ACLs) and thread ownership see
them exactly as they would see the claims of an OIDC token. So give the
token the claims those checks match on, typically `preferred_username`
and / or `email`.

### `service-token mint`

Mint a service token, and write it to a file or to stdout.

```bash
soliplex-cli service-token mint [OPTIONS] [INSTALLATION_CONFIG_PATH]
```

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Options

- `--claims JSON` — the token's claims, as a JSON object, e.g.
  `'{"preferred_username": "ops", "email": "ops@example.com"}'`. If the
  object has no `sub`, the token's `sub` is a random UUID. It may not
  hold `iat` or `exp`: those are set when minting.
- `-i PATH` / `--input PATH` — file from which the token's claims are
  read: as a YAML mapping if its extension is `.yaml` or `.yml` (in any
  case), and otherwise as a JSON object. As with `--claims`, a missing
  `sub` becomes a random UUID. Any `iat` or `exp` claims in the file are
  dropped (noted on stderr unless `--quiet` is given), so the file
  written by [`service-token validate`](#service-token-validate) can be
  used to mint a fresh token with the same claims.

  Give exactly one of `--claims` or `--input`.
- `--expires-in DURATION` — required. The token's lifetime: an integer
  followed by one of `s`, `m`, `h`, `d`, or `w` (e.g. `15m`, `90d`).
- `-o PATH` / `--output PATH` — file to which the token is written. If
  omitted, or `-`, the token is written to stdout.
- `--force` — replace the output file, if it exists.
- `-q` / `--quiet` — report only errors.

#### Output

The token is written, followed by a newline, to the output file or to
stdout. A file is created readable only by its owner (mode `0600`).

Everything else goes to stderr, so that a script can capture the token
alone: unless `--quiet` is given, a summary showing the output file (if
any), the token's `sub`, and its expiry time (UTC).

#### Behavior Notes

- **Choosing a lifetime.** Each token stays valid until it expires:
  Soliplex keeps no record of the tokens it mints, so a single token
  cannot be revoked. Give a token the shortest lifetime its use allows:
  minutes for a token a script mints at the point of use, weeks to
  months for one an operator keeps in a file for occasional scripting.
- **Revoking every token.** Changing `URL_SAFE_TOKEN_SECRET` invalidates
  every service token (and every MCP token) signed with the old value.
- **The secret must resolve to the same value for the CLI and the
  server.** A `random_chars` source resolves differently in each process,
  so the command refuses to mint a token unless one of the sources ahead
  of any `random_chars` source resolves the secret; see
  [`URL_SAFE_TOKEN_SECRET`](../config/secrets.md#url_safe_token_secret).
  The command cannot check that the server's environment resolves those
  sources to the same value.

#### Exit Status

- `0` — the token was minted and written.
- `1` — `URL_SAFE_TOKEN_SECRET` resolves only from a `random_chars`
  source, the claims hold `iat` or `exp`, the lifetime is zero, or the
  output file exists and `--force` was not given.
- `2` — a usage error: `--claims` is not a JSON object, the `--input`
  file is missing, does not parse, or does not hold a mapping / object,
  both or neither of `--claims` and `--input` are given, `--expires-in`
  is not a valid duration, or a required option is missing.

#### Examples

Mint a token for occasional scripting, valid for 90 days, into a file:

```bash
soliplex-cli service-token mint example/installation.yaml \
  --claims '{"preferred_username": "ops", "email": "ops@example.com"}' \
  --expires-in 90d \
  --output ~/.config/soliplex/ops.token
curl -H "Authorization: Bearer $(cat ~/.config/soliplex/ops.token)" \
  http://localhost:8000/api/v1/rooms
```

Mint a token from claims kept in a YAML file, e.g. `ops-claims.yaml`
holding:

```yaml
preferred_username: ops
email: ops@example.com
```

```bash
soliplex-cli service-token mint example/installation.yaml \
  --input ops-claims.yaml --expires-in 90d \
  --output ~/.config/soliplex/ops.token
```

Renew a token, keeping its claims (including its `sub`):

```bash
soliplex-cli service-token validate example/installation.yaml \
  --input ~/.config/soliplex/ops.token --output ops-claims.yaml --quiet
soliplex-cli service-token mint example/installation.yaml \
  --input ops-claims.yaml --expires-in 90d --quiet \
  --output ~/.config/soliplex/ops.token --force
```

Mint a short-lived token at the point of use, capturing it from stdout:

```bash
TOKEN=$(soliplex-cli service-token mint example/installation.yaml \
  --claims '{"preferred_username": "ci-bot"}' \
  --expires-in 5m --quiet)
curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/api/v1/rooms
```

### `service-token validate`

Validate a service token, and write its claims to a file or to stdout.

```bash
soliplex-cli service-token validate [OPTIONS] [INSTALLATION_CONFIG_PATH]
```

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Options

- `-i PATH` / `--input PATH` — file from which the token is read. If
  omitted, or `-`, the token is read from stdin. Leading and trailing
  whitespace (e.g., the newline written by `service-token mint`) is
  ignored.
- `-o PATH` / `--output PATH` — file to which the claims are written:
  as YAML if its extension is `.yaml` or `.yml` (in any case), and
  otherwise as JSON. If omitted, or `-`, the claims are written to
  stdout, as JSON.
- `--force` — replace the output file, if it exists.
- `-q` / `--quiet` — report only errors.

#### Output

The token's claims, including its `iat` and `exp`, are written as a JSON
object to stdout, or to the output file as a JSON object or a YAML
mapping, depending on its extension. A file is created readable only by
its owner (mode `0600`).

Everything else goes to stderr, so that a script can capture the claims
alone: unless `--quiet` is given, a summary showing the output file (if
any), the token's `sub`, and its expiry time (UTC). If the token is not
valid, the reason: its signature does not verify, it holds no `exp`, or
it has expired.

#### Behavior Notes

- **The secret must resolve to the same value as when the token was
  minted.** As with `service-token mint`, the command refuses to run
  unless one of the sources ahead of any `random_chars` source resolves
  `URL_SAFE_TOKEN_SECRET`. A token which validates here validates on a
  server whose environment resolves the secret to the same value.

#### Exit Status

- `0` — the token is valid, and its claims were written.
- `1` — `URL_SAFE_TOKEN_SECRET` resolves only from a `random_chars`
  source, the token is not valid, or the output file exists and
  `--force` was not given.
- `2` — a usage error, e.g. the input file does not exist.

#### Examples

Check the claims of a token kept in a file:

```bash
soliplex-cli service-token validate example/installation.yaml \
  --input ~/.config/soliplex/ops.token
```

Save a token's claims as YAML, e.g. to edit them by hand:

```bash
soliplex-cli service-token validate example/installation.yaml \
  --input ~/.config/soliplex/ops.token --output ops-claims.yaml
```

Check a freshly-minted token, extracting a claim with `jq`:

```bash
soliplex-cli service-token mint example/installation.yaml \
  --claims '{"preferred_username": "ci-bot"}' --expires-in 5m --quiet |
  soliplex-cli service-token validate example/installation.yaml --quiet |
  jq -r .preferred_username
```

## `ollama`

The `ollama` group bundles subcommands that interact with Ollama servers
referenced by the installation. Currently a single subcommand,
`ollama pull`.

This group replaces the flat `pull-models` command; see
[Renamed Commands](#renamed-commands).

### Group Options

- `-q` / `--quiet` — suppress human-readable console output and emit
  any errors as a single JSON document on stdout. The command still
  exits non-zero on failure (see each subcommand's
  [Exit Status](#exit-status)). Useful for piping into `jq` or for
  driving the command from automation. Belongs to the group, so it
  must appear before the subcommand name (e.g.
  `soliplex-cli ollama -q pull example/installation.yaml`).

### `ollama pull`

Scan the installation for every Ollama model referenced by its agents,
completions, or tools, and pull each model onto the corresponding Ollama
server via that server's REST API. Intended to preload a fresh Ollama
deployment so that the first user-facing request against Soliplex
doesn't have to wait for a cold-start model download.

```bash
soliplex-cli ollama pull [OPTIONS] [INSTALLATION_CONFIG_PATH]
```

#### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

#### Options

- `-u URL` / `--ollama-url URL` — restrict the scan to one or more
  Ollama base URLs referenced by the installation. Repeatable: pass the
  flag once per URL (e.g. `-u http://a.example.com -u
  http://b.example.com`). If omitted, the command pulls models on
  *every* Ollama URL referenced by the installation (installations may
  point different rooms at different Ollama instances). Each supplied
  URL must already be referenced by the installation — see
  [Behavior Notes](#behavior-notes).
- `-n` / `--dry-run` — scan the installation and print the model list
  per URL without actually pulling. Useful for verifying what *would*
  happen before committing to potentially slow downloads.

#### Behavior

For each Ollama URL in scope, the command:

1. Reports the URL and the count of distinct models the installation
   references at it.
2. Iterates the model names in sorted order, printing
   `Pulling: <model_name>` for each. Unless `--dry-run` is set, the
   model is then pulled via Ollama's REST API (`stream=False` — each
   pull blocks until complete, so no per-chunk progress is shown) and
   the final status line returned by Ollama is printed below the
   `Pulling:` line.
3. Unless `--dry-run` is set, prints a summary in the form
   `Pulled <success_count>/<total> model(s) successfully`.

If a URL has no models referenced by the installation, a
`No Ollama models for URL: <url>` line is printed and nothing is
pulled for that URL.

#### Behavior Notes

- **Network-heavy and slow.** Each `pull` downloads potentially many
  gigabytes per model. Use `--dry-run` first if you're unsure what the
  command will fetch.
- **Per-model errors are reported inline.** Network failures
  (`requests.RequestException`) and missing-status responses are shown
  in red alongside the model name and counted against the success
  total, but do not abort the per-URL loop. Other models on the same
  URL will still be pulled. The command does exit non-zero at the end
  if any pull failed — see [Exit Status](#exit-status).
- **`--ollama-url` is validated against the installation.** Each
  supplied URL must already appear among the Ollama URLs the
  installation references. If any supplied URL is unknown, the command
  prints the list of configured Ollama URLs (or notes that there are
  none) and exits non-zero without pulling anything. The flag filters
  the existing set; it does not inject a new destination.
- **Non-Ollama providers are ignored.** Models bound to OpenAI, Gemini,
  or any other non-Ollama provider are not considered here; this
  command deals strictly with the local-model case.

#### Exit Status

- `0` — every requested pull succeeded, `--dry-run` was specified, or
  the in-scope URLs referenced no Ollama models.
- `1` — at least one individual model pull failed, **or** one or more
  `--ollama-url` values were not referenced by the installation.

When the group's `-q` / `--quiet` flag is in effect, a `1` exit is
accompanied by a single JSON document on stdout. The document is a
mapping whose keys identify the failure mode:

- `unknown_ollama_urls`: list of URLs supplied via `--ollama-url` that
  the installation does not reference.
- `pulls`: mapping of Ollama URL → mapping of model name → error
  message, populated when individual pulls fail.

The two keys are mutually exclusive in practice: the unknown-URLs
check fires before any pulls are attempted, so a run that fails on
unknown URLs reports `unknown_ollama_urls` and skips the pull loop.

#### Examples

Preview which models would be pulled, without pulling anything:

```bash
soliplex-cli ollama pull example/installation.yaml --dry-run
```

Pull every Ollama model referenced by a full installation:

```bash
soliplex-cli ollama pull example/installation.yaml
```

Pull models only for a specific Ollama instance (useful when an
installation references multiple Ollama URLs):

```bash
soliplex-cli ollama pull example/installation.yaml \
  --ollama-url http://ollama.internal:11434
```

Restrict the scan to several specific Ollama instances by repeating
`--ollama-url`:

```bash
soliplex-cli ollama pull example/installation.yaml \
  --ollama-url http://ollama-a.internal:11434 \
  --ollama-url http://ollama-b.internal:11434
```

Drive the command from automation, suppressing the rule-decorated
output and capturing any errors as JSON:

```bash
soliplex-cli ollama -q pull example/installation.yaml
```

## `config`

Dump the installation's fully-resolved declarative configuration as a
single YAML document on stdout. Useful for debugging how nested config
files and defaults combine, for diffing two installations, or for
producing a flattened reference copy of a configuration that is
normally split across many files.

```bash
soliplex-cli config [INSTALLATION_CONFIG_PATH]
```

### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

### Output

The command prints a three-line banner comment followed by the YAML
document:

```text
#------------------------------------------------------------------------------
# Source: <installation_config_path>
#------------------------------------------------------------------------------
<yaml document>
```

Key ordering is preserved from the original declaration (the dump uses
`sort_keys=False`), so the output tracks the structure of the
hand-written YAML rather than reshuffling it alphabetically.

The YAML is the **declarative** form of the config: every secret
appears as its configured source (kind + `secret_name` + source-specific
arguments such as `env_var_name`, `file_path`, or `command_line`), not
as the resolved value. Running `config` against an installation and
feeding the output back into Soliplex should yield an equivalent
installation.

### Behavior Notes

- **Tolerant of unresolved secrets and environment variables.** The
  command attempts to resolve both before dumping, but swallows
  `SecretsNotFound` and `MissingEnvVars`. This lets you export the
  declarative YAML even on a machine that is missing the credentials
  or environment needed to actually run the installation.
- **Redirect with care.** Although resolved secret *values* are never
  printed, the dump does include operationally sensitive material:
  configured subprocess command lines used to fetch secrets, file paths
  on the host, server URLs, database URIs (which may themselves
  embed credentials), and OIDC client identifiers. Treat the output
  with the same care you would give the installation YAML itself.

### Exit Status

- Always `0`. Use `audit all` if you need a non-zero exit on
  configuration problems.

### Examples

Dump the minimal example:

```bash
soliplex-cli config example/minimal.yaml
```

Snapshot a directory-style installation to a file:

```bash
soliplex-cli config example/ > snapshot.yaml
```

Diff two installations after normalizing both through `config`:

```bash
diff \
  <(soliplex-cli config example/minimal.yaml) \
  <(soliplex-cli config example/installation.yaml)
```

## `agui-feature-schemas`

Export the JSON Schemas for every AG-UI feature registered in the
installation. An AG-UI "feature" is a contract — named by a key within
the AG-UI protocol's `state` mapping — whose shape is defined by a
Pydantic model. This command dumps each feature's schema alongside its
source (`client`, `server`, or `either`), suitable for consumption by
client-side code generators or schema-diffing tools.

```bash
soliplex-cli agui-feature-schemas [INSTALLATION_CONFIG_PATH]
```

### Positional Argument

- `INSTALLATION_CONFIG_PATH` — path to the installation configuration.
  May be a YAML file, or a directory containing an `installation.yaml`.
  If omitted, falls back to the `SOLIPLEX_INSTALLATION_PATH` environment
  variable.

### Output

The command prints a single JSON object on stdout, mapping each
feature's `name` to a two-field record:

```json
{
  "<feature_name>": {
    "source": "<client|server|either>",
    "json_schema": { /* Pydantic-generated JSON Schema */ }
  }
}
```

- `source` identifies which side of the AG-UI protocol is allowed to
  write this feature's slot of the `state` mapping. `either` means
  both client and server may write it.
- `json_schema` is the Pydantic model's `model_json_schema()` output,
  suitable for feeding into any JSON-Schema-aware code generator.

The output is compact (`json.dumps` with no `indent`) and emitted on
raw stdout — no banner, no rich formatting, no trailing commentary —
so it pipes cleanly into `jq`, code generators, or file redirections.

### Exit Status

- Always `0`.

### Examples

Dump the feature schemas from the minimal example and pretty-print
with `jq`:

```bash
soliplex-cli agui-feature-schemas example/minimal.yaml | jq .
```

List just the registered feature names:

```bash
soliplex-cli agui-feature-schemas example/installation.yaml \
  | jq 'keys'
```

Snapshot the schemas to a file for client-side code generation:

```bash
soliplex-cli agui-feature-schemas example/ > agui-features.json
```

## Renamed Commands

Releases up to `0.62.x` exposed each subcommand as a flat top-level name.
Later releases kept those names as **hidden aliases** (absent from
`soliplex-cli --help`) until `0.83`, which removed all of them except
`check-config`, which still works but prints a deprecation warning on
stderr. A script still using a removed name fails with `No such command`;
switch it to the grouped form.

| Old name                   | Use instead              | Status                   |
|----------------------------|--------------------------|--------------------------|
| `check-config`             | `audit` (or `audit all`) | hidden alias, deprecated |
| `list-secrets`             | `audit secrets`          | removed                  |
| `list-environment`         | `audit environment`      | removed                  |
| `list-oidc-auth-providers` | `audit oidc`             | removed                  |
| `list-rooms`               | `audit rooms`            | removed                  |
| `list-completions`         | `audit completions`      | removed                  |
| `list-skills`              | `audit skills`           | removed                  |
| `list-admin-users`         | `admin-users list`       | removed                  |
| `add-admin-user`           | `admin-users add`        | removed                  |
| `clear-admin-users`        | `admin-users clear`      | removed                  |
| `show-room-authz`          | `room-authz show`        | removed                  |
| `pull-models`              | `ollama pull`            | removed                  |

The `serve --add-admin-user` option is unrelated to this rename: it has
been **removed**, and passing it now fails with a non-zero exit pointing
to [`admin-users add`](#admin-users-add). Seed admins out of band with
that subcommand instead.
