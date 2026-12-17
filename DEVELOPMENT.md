# Development Guide

This guide is for developers working on the Soliplex backend and TUI. If
you only want to *run* Soliplex, see the [Quickstart](README.md#quickstart)
instead.

This repository contains the **Python backend and TUI only**. The Flutter
frontend lives in a sibling repo at
<https://github.com/soliplex/frontend> with its own tooling.

> [AGENTS.md](AGENTS.md) and [CLAUDE.md](CLAUDE.md) are condensed,
> agent-facing versions of this guide. If you change a workflow here,
> update those too.

## Getting started

Prerequisites:

- Python 3.13+
- [uv](https://docs.astral.sh/uv/) (used for everything -- do not use `pip`)

Set up a working tree:

```bash
git clone git@github.com:soliplex/soliplex.git
cd soliplex

# Install the project and its dev dependencies
uv sync --group dev

# Configure environment (edit .env with your settings)
cp .env.example .env
```

The PostgreSQL drivers are not installed by default:  no unit test needs
one, and SQLite serves the example configurations.  To point a dev server
at a real PostgreSQL, add the extra whose driver needs nothing from the
host:

```bash
uv sync --group dev --extra postgres-binary
```

Run all Python commands through `uv run` so they use the project
environment.

## Running locally

```bash
# Start a dev server against the minimal example (no auth)
uv run soliplex-cli serve example/minimal.yaml --no-auth-mode

# Validate a configuration before serving it
uv run soliplex-cli audit example/minimal.yaml
```

The minimal example uses Ollama and expects `OLLAMA_BASE_URL` to be set
(in your shell or `.env`). The server listens on `http://localhost:8000`
by default. Run `uv run soliplex-cli --help` for the full command list,
and see the [`soliplex-cli` reference](docs/server/cli.md) for every
subcommand and option.

### Entry points

- `soliplex-cli` -- backend CLI (serve, config audits, admin users,
  model pulls, ...)
- `soliplex-tui` -- terminal UI client
- `soliplex-tui-serve` -- TUI server
- `skillkit` -- the skill authors' CLI, from `soliplex-skillkit`
  (`check`, `run`, `build`, `login`, `publish`), described in
  [docs/skillkit.md](docs/skillkit.md)

## Repository structure

Most modules are self-explanatory from their filenames (`ls src/soliplex/`
for the full layout). The non-obvious ones:

- `agui/` -- AG-UI protocol (threads, runs, persistence)
- `authz/` -- authorization policy engine
- `config/` -- YAML config parsing (16 modules; `installation.py` is the
  top-level entry)
- `tools/` -- agent tools (RAG, feedback, file uploads)
- `agents.py` -- Pydantic AI agent creation
- `completions.py` -- OpenAI-compatible streaming endpoint (not just
  LLM-level completions)
- `installation.py` -- installation lifespan, admin bootstrap, and global
  state management
- `main.py` -- FastAPI app factory (`create_app`)
- `tests/unit/` -- unit tests; mirrors `src/soliplex/`
- `skillkit/` -- the `soliplex-skillkit` package (uv workspace member),
  with its unit tests in `skillkit/tests/`
- `tests/functional/` -- tests requiring an LLM (skipped by default)
- `example/` -- sample configs (rooms, completions, oidc, quizzes, skills)
- `schemas/` -- AG-UI feature JSON schemas

Useful files:

- `pyproject.toml` -- dependencies, scripts, and tool configuration
- `src/soliplex/config/installation.py` -- master config parsing
- `src/soliplex/main.py` -- FastAPI app factory
- `example/installation.yaml` -- full config example
- `example/minimal.yaml` -- minimal config for development
- `.env.example` -- environment variable reference

## Code style

- Line length: 79 characters
- Single-line imports, enforced via isort (through ruff)
- Ruff rule sets: `F`, `E`, `B`, `U`, `I`, `PD`, `TRY`, `PT`
- Target version: Python 3.13

```bash
# Check lint and formatting
uv run ruff check
uv run ruff format --check

# Auto-fix lint and formatting
uv run ruff check --fix
uv run ruff format
```

## Pre-commit hooks

(Optional) To automate linting for code style and other checks
that run in CI run automatically before every commit, install the
[pre-commit](https://pre-commit.com/) hooks.

```bash
uv run pre-commit install

# Optionally run every hook against the whole tree once
uv run pre-commit run --all-files
```

The configured hooks (see `.pre-commit-config.yaml`) enforce:

- **ruff-check** -- lint Python sources (auto-fixing where possible).
- **ruff-format** -- format Python sources.
- **pymarkdown** -- lint Markdown files.
- **agentskills-validate** -- validate the published `soliplex-docs` agent
  skill, using the `agentskills` console script from the `soliplex-skills`
  dev dependency. Runs only when something under `skills/soliplex-docs/`
  changes.
- **lint-textio** -- reject text file IO in `src/soliplex/` that passes no
  explicit `encoding=` and so falls back to the host locale encoding
  (`cp1252` on a typical Windows host); see `scripts/lint_textio.py`, which
  also runs standalone.
- **lint-textio-self-test** -- run `scripts/lint_textio.py --self-test`
  whenever that script itself is touched. The self-test guards the guard:
  a check that has silently stopped matching anything would otherwise pass
  by finding no violations, so it runs before the check proper (in CI too
  -- see `.github/workflows/python-lint.yaml`).
- **lint-alembic-chain** -- check that the alembic revisions reproduce
  the models: it migrates empty SQLite databases from base and compares
  them structurally with what the models create, so a model changed
  without a revision fails here rather than in a deployment. Runs when
  `src/soliplex/{agui,authz}/schema.py` or anything under
  `src/soliplex/alembic_migrations/` changes. See
  `scripts/lint_alembic_chain.py`, with its own
  **lint-alembic-chain-self-test** hook (run when that script or a
  revision changes), which stops one revision short of the newest
  schema-changing revision and requires the comparison to report a
  difference. A revision which only moves data must declare
  `SCHEMA_UNCHANGED = True`, so that the self-test steps back over it.
- **lint-interpolation** -- reject a property in `src/soliplex/config/`
  that resolves `secret:` / `env:` markers by hand (`get_secret`,
  `interpolate_environment`, ...) instead of declaring the contract on the
  field and resolving it through `interpolation.resolve_field`; such a
  field is invisible to `soliplex-cli audit`. See
  `scripts/lint_interpolation.py`, with its own
  **lint-interpolation-self-test** hook.
- **lint-postgres-drivers** -- keep the PostgreSQL drivers optional.
  Downstream projects depend on the `postgres` / `postgres-binary` extras,
  and no unit test needs a driver, so nothing else notices a driver
  becoming a base (or `dev`) dependency, an extra being renamed, or
  `postgres` switching to the bundled libpq; it also rejects a driver
  import in `src/soliplex/` or `tests/unit/`.  See
  `scripts/lint_postgres_drivers.py`, with its own
  **lint-postgres-drivers-self-test** hook.
- **actionlint** -- lint GitHub Actions workflow files.
- **check-toml** / **check-yaml** -- validate TOML and YAML syntax.
- **gitleaks** -- scan for committed secrets.
- **pip-audit** -- scan dependencies for known vulnerabilities (runs when
  `pyproject.toml`, `uv.lock`, or `.pre-commit-config.yaml` changes).
- **debug-statements** -- reject leftover `pdb` / `breakpoint()` calls.
- **trailing-whitespace** / **end-of-file-fixer** -- normalize whitespace
  and trailing newlines.
- **check-merge-conflict** -- reject unresolved merge-conflict markers.
- **no-commit-to-branch** -- block direct commits to `main` / `master`.

## Testing

- Unit tests live in `tests/unit/`, mirroring the `src/soliplex/`
  structure, and in `skillkit/tests/` for the `soliplex-skillkit`
  package. Both are in `testpaths`, so `uv run pytest` runs them
  together.
- 100% branch coverage is enforced via pytest-cov
  (`--cov-fail-under=100`). Coverage is measured over six targets (see
  `addopts` in `pyproject.toml`): `src/soliplex`, `tests/unit`, `scripts`,
  `skills/soliplex-docs/scripts`, `skillkit/src/soliplex/skillkit` and
  `skillkit/tests` -- the test suites and the helper scripts are held to
  the same 100% bar as `src/`.
- Those targets are spelled as *paths* rather than importable names, and
  need to stay that way. `soliplex` is a namespace package (there is no
  `src/soliplex/__init__.py`), and coverage cannot enumerate a namespace
  package by walking the filesystem: given `--cov=soliplex` it reports only
  the modules that were imported during the run, so a module no test
  imports never appears in the report and never trips the threshold. A path
  target is walked, and unexecuted files under it are reported at 0%.
- `[tool.coverage.run]` `omit` is consequently the one place that decides
  what is exempt from the threshold. It lists `scripts/lint_textio.py`,
  which runs its own `--self-test` during lint, and `src/soliplex/tui/*`,
  since the TUI is deliberately untested. Everything else under
  `src/soliplex/` has to reach 100%, so new code there cannot slip past the
  gate by simply having no test import it.
- `--cov-fail-under=100` is set in `addopts`, so it applies to every
  `pytest` invocation rather than only to full runs. Any subset -- one
  file, one test, the functional suite -- needs `--no-cov`, or the run
  fails on the coverage threshold whatever the tests themselves did.
- Async tests use pytest-asyncio.
- Functional tests in `tests/functional/` require a running LLM and are
  skipped by default (marker: `needs_llm`).

```bash
# Run the unit tests (100% coverage required)
uv run pytest

# Run a single file or test ('--no-cov': see below)
uv run pytest --no-cov tests/unit/test_agents.py
uv run pytest --no-cov tests/unit/test_agents.py::test_name

# Run tests for a sub-package, measuring coverage only for the target
# (can help finding implicitly-covered items):
uv run pytest --cov-reset --cov soliplex.agui tests/unit/agui

# Run functional tests (require a running LLM)
uv run pytest --no-cov tests/functional/ -m needs_llm
```

### Running tests in parallel

`pytest-xdist` is a dev dependency, but no `-n` is baked into `addopts`, so
a plain `uv run pytest` is serial. Parallelism is opt-in, and it is only
safe for the unit suite:

```bash
# Unit tests, in parallel (see below for choosing '-n')
uv run pytest -n 8

# Functional tests -- serial, deliberately: no '-n'
uv run pytest --no-cov -m "not needs_llm" tests/functional/
```

Choosing a value for `-n`: start from `nproc` and take about half the
logical cores -- `-n 8` on a 16-core box, `-n 4` on an 8-core one. Two
things push the useful number below one-worker-per-core. Each worker pays a
fixed cost to start up and collect the suite before it runs anything, so
the marginal worker buys less and less; and a run that saturates every core
leaves nothing for the editor, browser, or language server you are using
meanwhile. Half is a starting point rather than a rule -- the best value
depends on the machine, so if a run feels slow, time a couple of values and
keep the winner.

`-n auto` asks xdist for one worker per logical core. That is the right
choice when the core count is not known ahead of time, which is exactly
CI's situation: `.github/workflows/python-test.yaml` runs the unit suite
with `-n auto` so the same workflow adapts to whatever runner size GitHub
provides. On a machine whose core count you do know, prefer an explicit
number.

The functional suite has to stay serial. Its tests share on-disk state and
module-scoped application fixtures -- `test_sandbox_workdirs.py`, for
instance, creates a sandbox workdir tree keyed by a constant `ROOM_ID` and
`rmtree`s it on teardown -- so xdist workers would race, and tear down
directories still in use by their peers. CI runs the functional tests in
their own step with no `-n`.

Coverage is unaffected by `-n`: pytest-cov collects each worker's data and
merges it, so a parallel run enforces the same 100% threshold as a serial
one.

### Running the unit tests off Linux

Linux is the supported platform, and the whole unit suite runs there. It
also runs green on Windows and macOS, with some modules skipped, chiefly
the two covering the bubblewrap sandbox. `bwrap` is Linux-only, and so is
everything its tests build to exercise it -- an `O_NOFOLLOW` open, a
FIFO, a symlink, `PosixPath.resolve` rejecting an embedded NUL -- so
there is nothing left for them to assert on a host without it.

`tests/_platform.py` holds the gate. The two modules covering the
sandbox -- `test_bwrap_sandbox.py` under `tests/unit/skills/`, and
`test_sandbox_workdirs.py` under `tests/unit/views/` -- each set
`pytestmark = _platform.requires_posix_sandbox`, which skips the module
where `os.name` is not `"posix"`. Test modules needing another POSIX
primitive (`0o600` file modes, symlinks, `pgrep`) skip whole the same
way, each with its own `requires_posix_*` marker.

Those skips leave the code they cover unmeasured, which would make the
100% gate unmeetable. Rather than relax the gate, `tests/conftest.py`
narrows what it is measured against: a `pytest_configure` hook adds
`POSIX_ONLY_COVERAGE_OMIT` -- the skipped test modules, and
`soliplex.skills.bwrap_sandbox` and `soliplex.views.sandbox_workdirs`
with them -- to the coverage report's `omit`, and warns (an
`UnsupportedPlatformWarning`, listed in pytest's warnings summary) that
it has. Everything else is still held to 100%, so a Windows or macOS run
does catch a coverage regression. Only those modules need re-checking
on Linux.

Two notes on the hook, for anyone changing it. It omits at *report*
time, not run time: measurement has already started by the time
`pytest_configure` runs, and leaving the data file complete means a
later `coverage report` can still be pointed at it. And it reaches the
`Coverage` objects through pytest-cov's registered plugin, via
`config.pluginmanager.get_plugin("_cov")`, because pytest-cov reports
with a second, `combining_cov` instance -- neither is reachable through
`config.option`.

CI checks this rather than taking it on trust:
`.github/workflows/python-test.yaml` runs the unit suite on
`windows-latest` alongside the Linux matrix. Windows runs Python 3.13
only -- a break there is a break in the tests, not in the interpreter --
and skips the functional step, which stays Linux-only. The coverage gate
applies to the Windows job in full, narrowed as above, so it does fail
on a real coverage regression.

Anything genuinely platform-specific belongs behind a gate, not behind a
loosened assertion: assertions on rendered paths should build their
expectation with `pathlib` (`str(pathlib.Path(...))`) so they hold on
either separator, rather than being weakened to match both.

## Configuration system

- Configuration is YAML-based and hierarchical, parsed under
  `src/soliplex/config/`. The top-level entry is `InstallationConfig` in
  `config/installation.py`.
- Config classes are dataclasses with a `from_yaml` classmethod.
- Each config dataclass carries `_installation_config` and `_config_path`
  as private fields, so nested configs can resolve environment variables,
  secrets, and paths relative to the config file without threading that
  context through every `from_yaml` call.
- Environment variables are resolved via `Installation.get_environment()`.
- Secrets are resolved through a configurable source chain (environment
  variables, files, subprocess, random generation) in `config/secrets.py`.

The full configuration reference is in [docs/config/](docs/config/).

## Database migrations

The published reference for running `alembic` against an installation is
[docs/server/migrations.md](docs/server/migrations.md); this section covers
what a contributor changing the schema needs to know.

Soliplex runs [Alembic](https://alembic.sqlalchemy.org/) against **two**
databases from a single revision tree. That tree lives *inside* the package,
at `src/soliplex/alembic_migrations/`, so it ships in the wheel and a
deployment can migrate from its own image:

| Alembic name | Installation setting | Schema module |
| --- | --- | --- |
| `agui` | `thread_persistence_db` | `soliplex.agui.schema` |
| `authz` | `authorization_db` | `soliplex.authz.schema` |

`soliplex.alembic_migrations.DATABASE_NAMES` names them, so every revision
carries an `upgrade_<name>()` / `downgrade_<name>()` pair per database, plus
a dispatcher Alembic calls once for each:

```python
def upgrade(engine_name: str) -> None:
    """Upgrade schema."""
    globals()[f"upgrade_{engine_name}"]()
```

### Running migrations

The database URIs do not live in any Alembic config file.
`src/soliplex/alembic_migrations/env.py` loads an installation config and
resolves them -- secrets included -- through `migration_dburi()`: the
configured `migration_dburi` for that database when there is one, and
`thread_persistence_sync_dburi` / `authorization_sync_dburi` when there is
not. Every invocation therefore has to say which installation it acts on:

```bash
# Upgrade both databases to the latest revision
uv run alembic -x soliplex.installation_path=<installation-dir> upgrade head

# Inspect
uv run alembic -x soliplex.installation_path=<installation-dir> current
uv run alembic -x soliplex.installation_path=<installation-dir> history
```

Omit `-x soliplex.installation_path=...` and `env.py` prints its usage
docstring and exits 2.

Those commands need a **source checkout**: `script_location` lives in
`[tool.alembic]` in `pyproject.toml`, so the bare `alembic` CLI inside a
deployment image fails with `No 'script_location' key found in
configuration`. A deployment migrates through soliplex's own writable open,
or through the `soliplex-cli database` command group, both of which set
`script_location` from the installed package directory:

```bash
# What each database has applied, and what is pending
uv run soliplex-cli database status <installation-path>

# Move them, deliberately, with writers stopped
uv run soliplex-cli database upgrade <installation-path>
uv run soliplex-cli database downgrade <installation-path> <revision>
```

That group reads `migration_dburi`
(see [docs/config/dburis.md](docs/config/dburis.md)): it migrates as the
schema's owner rather than as the application role, and refuses a database
whose policy is `disabled`. `scripts/bootstrap_alembic_version.py` reads it
too, for the same reason -- stamping needs `CREATE TABLE`. The `migration_policy` itself binds more
widely: `ensure_current_connection` consults it, so the server's startup
and every writable CLI open refuse too, rather than migrating with the
runtime credential.

**The revisions are the schema.** Migrating an empty database from base
reproduces what the models declare, exactly. `scripts/lint_alembic_chain.py`
proves that on every CI run, and its `--self-test` proves the comparison
can still see a difference.

So the databases are created by migrating them, and a database soliplex
creates is stamped by construction. `soliplex.alembic_migrations` is the
API:

- `ensure_current_engine(engine, database, *, sole_writer, policy)` -- one
  database, on an async engine the caller owns. It returns immediately when
  that database is at head, migrates when it is not, and refuses in four
  cases: another process may be writing (`serve --workers N` above one, or
  several replicas); the database holds tables with no `alembic_version`
  row, which means soliplex 0.81 or earlier created it and it needs the
  one-off bootstrap script from
  [#1367](https://github.com/soliplex/soliplex/issues/1367); it is
  stamped at a revision this release does not have, which means the code
  was rolled back without downgrading the databases first
  (`DowngradeRequired`); or the installation's `migration_policy` says this
  process does not migrate (`ExplicitMigrationRequired` /
  `MigrationsDisabled`). The last two are checked ahead of the writer
  check, because neither is something stopping writers can fix. `policy` is
  a required keyword, resolved by the caller with `migration_policy()`: a
  default would let a new caller quietly migrate where a deployment said
  not to.
- `ensure_current_connection(connection, database, *, sole_writer, policy)`
  -- the
  same decision, on a live connection. Migrating on the caller's own
  connection is what makes an in-memory database work: it lives inside one
  engine, so a migration run through any other engine would leave the
  caller's database empty.
- `upgrade(revision, *, dburis=..., sql=...)` and `downgrade(revision, *,
  dburis, sql=...)` -- named databases, which is what the CLI group drives.
  `sql=True` writes `<database>.sql` instead of running anything.
- `migration_dburi(installation, database)` and
  `migration_policy(installation, database)` -- which credential, and
  whether a migration is allowed here at all. A configured
  `migration_dburi` with no policy implies `explicit`.
- `head_revision()`, `database_state()`, `knows_revision()`,
  `revision_chain()` and `split_chain(revision)` -- reading the tree, and
  splitting it at a stamp into what has been applied and what is pending.

Callers do not reach for those directly. `installation.open_engines` (used
by `lifespan`) and `cli_util.open_db` (used by `admin-users`, `room-authz`
and `ask`) each hand back an engine that is already at head, and own its
disposal. `open_db` also decides what an in-memory DBURI means for the
command at hand -- `alembic_migrations` itself knows nothing about RAM
databases.

`audit` is deliberately *not* in that list: it only reads, and reports an
uncreated database as "nothing configured" rather than creating one.
`audit databases` loads only the installation config, as the `database`
group does, and probes the runtime async DBURI when one is configured,
else the migration DBURI over a sync engine -- so it works against a
migration-only configuration too. Nor
is the `database` group, which opens a sync engine on the migration DBURI
itself: it must not create or migrate anything just to report, and the
credential it uses is not the one `open_db` would reach for.

**A databse built by soliplex 0.81 or earlier needs stamping once.**
Its schema was built by `create_all`, and so carries no `alembic_version` row:
the first thing that opens them -- including the functional suite, which
runs against `example/minimal.yaml` -- refuses with `UnstampedDatabase`.
Apply the bootstrap script from
[#1367](https://github.com/soliplex/soliplex/issues/1367), or, for a
throwaway development database, just delete the files and let the next run
migrate them from scratch.

Alembic commands leave the schema alone on their way in, too: `env.py` is
a four-line shim over `alembic_migrations.run()` and builds its engines
without creating anything. `current`, `history` and `--sql` are read-only,
and `alembic check` is meaningful -- it compares the models against the
migrated database.

### Offline (`--sql`) mode

`--sql` emits SQL instead of applying it, writing **one file per database
into the current working directory**, `agui.sql` and `authz.sql`:

```bash
uv run alembic -x soliplex.installation_path=<installation-dir> \
    upgrade head --sql
```

### Writing a revision

```bash
uv run alembic -x soliplex.installation_path=<installation-dir> \
    revision --autogenerate -m "soliplex-vX.Y"
```

The tree's `script.py.mako` stamps out the per-database function pairs, and
the `[[tool.alembic.post_write_hooks]]` entry in `pyproject.toml` runs
`ruff check --fix` over the generated file. `--autogenerate` fills each pair
by comparing the models against the databases the installation points at,
so upgrade those to head first; without the flag, every function is just
`pass`. Autogenerate only sees what reaches the models' metadata, so an
empty pair after a model change means the change never got mapped.

Three conventions this tree follows. See
`src/soliplex/alembic_migrations/versions/63edaa5987f6_soliplex_v0_67.py`
for a worked example of
all three:

- **Freeze anything borrowed from application code.** A revision must keep
  replaying correctly long after the code moves on, so copy the helper into
  the revision instead of importing it. v0.67 carries its own
  `_token_field_json_path` for exactly this reason.
- **Split mode-dependent work.** Offline mode has no connection to read
  from, so a data migration cannot iterate rows there. Branch on
  `context.is_offline_mode()` in a small dispatcher, and write `_x_online()`
  row-by-row against the bind while `_x_offline()` expresses the same change
  as set-based `op.execute()` SQL.
- **Branch on dialect where the SQL differs.** Both SQLite and PostgreSQL
  are supported; read the backend from `op.get_context().dialect.name`.
  One case needs it whether the revision is autogenerated or written by
  hand: `op.add_column` with an `sa.Enum` does not emit PostgreSQL's
  `CREATE TYPE` (only `create_table` fires the events that do), so
  the upgrade must create the type before adding the column, and the
  downgrade drop it after dropping the column. SQLite has no such type,
  so neither the chain lint nor the unit suite notices the omission.
  `f13fea6c1953_soliplex_v0_83.py` shows the pattern.

### Where the configuration lives

There is no `alembic.ini`. Alembic reads `[tool.alembic]` from
`pyproject.toml` (support added in 1.16), which covers everything this
project configures:

| Setting | Lives in | Notes |
| --- | --- | --- |
| `script_location` | `[tool.alembic]` | `%(here)s/src/soliplex/alembic_migrations` -- the package directory doubles as the script location |
| `prepend_sys_path`, `post_write_hooks` | `[tool.alembic]` | the `post_write_hooks` entry runs `ruff` over a newly generated revision |
| the two database names | `soliplex.alembic_migrations.DATABASE_NAMES` | Alembic has no `databases` option of its own; `env.py` iterates the DBURIs it resolves, and `script.py.mako` imports the same tuple |
| logging | -- | nothing configures it. `configure_logging()` calls `fileConfig()` only when the file Alembic names actually exists, and the alembic CLI names a default whether or not it does |

In-process callers never build a config from a file at all:
`alembic_migrations.upgrade()` sets `script_location` from the package's own
directory, which is also what lets a deployment migrate from the wheel.

## Common tasks

### Adding a tool

1. Create or modify a tool module in `src/soliplex/tools/`.
2. Tool functions are async and accept `RunContext[AgentDependencies]`.
3. If the tool needs configuration, add a `ToolConfig` subclass in
   `config/tools.py`.
4. Register it in `TOOL_CONFIG_CLASSES_BY_TOOL_NAME` (in `config/tools.py`
   and `config/meta.py`).
5. Reference the tool in a room configuration under `agent.tools`.

### Adding a room

1. Create `example/rooms/<room_id>/room_config.yaml`.
2. Required fields: `id`, `name`, `description`, `agent`.
3. Optionally add `prompt.txt` for an external system prompt.

### Adding an API endpoint

1. Create or modify a router in `src/soliplex/views/`.
2. Register the router in `main.py` with the appropriate prefix.
3. Add unit tests achieving 100% branch coverage.

## Architecture overview

- The FastAPI app is created via `create_app()` in `main.py`.
- Rooms contain agents, each with tools, skills, and an LLM provider
  configuration.
- The AG-UI protocol handles the thread/run lifecycle with SSE event
  streaming.
- Authorization is handled by a policy engine in `authz/`.
- The MCP server exposes Soliplex tools; the MCP client consumes external
  tool servers.
- Authentication is via OIDC/JWT in `authn.py`.
- Public API models are defined in `models.py`.

## Key dependencies

See `pyproject.toml` for authoritative version constraints.

- FastAPI / Uvicorn -- REST API and ASGI server
- pydantic-ai-slim[google] -- agent framework
- haiku.rag-slim -- RAG functionality
- FastMCP -- Model Context Protocol
- ag-ui-protocol -- AG-UI event protocol
- SQLModel / aiosqlite -- database ORM

## Environment variables

See `.env.example` for the full reference. Key variables:

- `OLLAMA_BASE_URL` -- Ollama server URL (without the `/v1` suffix)
- `OPENAI_API_KEY` / `GEMINI_API_KEY` -- LLM provider keys
- `SOLIPLEX_URL_SAFE_TOKEN_SECRET` -- MCP token secret (auto-generated if
  unset)
- `LOGFIRE_TOKEN` -- Pydantic Logfire token (optional)

## Documentation

Detailed configuration and usage docs are in [docs/](docs/), published as a
[Zensical site](https://soliplex.github.io/soliplex/). Example
configurations are in [example/](example/).

## Releasing `soliplex` to PyPI

`soliplex` and `soliplex-skillkit` (the uv workspace member in
`skillkit/`) release together, with one version and one tag. `soliplex`
pins `soliplex-skillkit == <its own version>`, and
`tests/unit/test_release_versions.py` fails when the two versions or the
pin disagree.

Soliplex distributions get pushed to [PyPI](https://pypi.org) via a GitHub
workflow action, defined in `.github/workflows/pypi.yaml`. This workflow
is triggered by publishing a GitHub release, typically from a pre-existing
signed tag.

Once the upload succeeds, the same workflow calls
`.github/workflows/image.yaml`, which builds the `soliplex`,
`soliplex-postgres` and `soliplex-tui` container images from the wheels
just uploaded, smoke-tests each with `scripts/smoke_image.sh`, and pushes
them to `ghcr.io` (see [docs/docker.md](docs/docker.md)). It tags them from
the project version via `scripts/image_tags.py`. Moving `latest` happens
only when no released `v*` tag names a higher version.

`image.yaml` can also be run by hand (`workflow_dispatch`) from the
release tag, for instance after a failed image build: it then fetches that
version's wheels from PyPI, and does not touch PyPI otherwise. With
`dry-run` checked, a manual run on any branch instead builds that branch's
wheels and smoke-tests the amd64 images, pushing nothing: use it to try a
`Dockerfile` change before release day. The workflow deliberately does not
run on pull requests, as the image builds take far too long to gate one.

The `GITHUB_TOKEN` which pushes the images cannot change their visibility.
After the first push of each image, an org admin must make its GHCR package
public, once.

### Minor releases

Minor releases typically indicate new features (a la <https://semver.org>).

1. For each "minor" release, e.g. `v0.47`, the developer first creates
   a release branch (in the example case, `v0.47.x`), with an associated
   new [Git worktree](https://git-scm.com/docs/git-worktree):

   ```bash
   git worktree add -b v0.47.x ../soliplex-v0.47.x
   ```

2. In the new worktree, the developer captures a git log since the previous
   minor release:

   ```bash
   cd ../soliplex-v0.47.x
   git log v0.46..HEAD > ../soliplex-v0.47.txt
   ```

   and edits it into a condensed, human-focused change log, dropping
   any changes backported to previous patch releases (e.g., in `v0.46.1`,
   etc.).

   ```bash
   "$EDITOR" ../soliplex-v0.47.txt
   ```

3. The developer then prepares the new release, editing the version
   (no `v` prefix, e.g. `0.47`) in three places: `version` in
   `pyproject.toml`, its `soliplex-skillkit == 0.47` pin, and `version`
   in `skillkit/pyproject.toml`. Then they synchronize the `uv` lock
   file:

   ```bash
   uv sync --all-groups
   ```

   and commit the release prep changes:

   ```bash
   git commit pyproject.toml skillkit/pyproject.toml uv.lock \
       -m "chore: prep 'v0.47' release"
   ```

4. The developer then creates a signed tag using the changelog created
   in step #2:

   ```bash
   git tag -s -F ../soliplex-v0.47.txt v0.47
   ```

   and pushes the new branch and tag to GitHub:

   ```bash
   git push origin v0.47.x v0.47
   ```

5. The developer then visits the GitHub page for the new tag in the browser
   (in this case, <https://github.com/soliplex/soliplex/releases/tag/v0.47>)
   and clicks the "Create release from tag" button.

   After filling in the "Release title" value (e.g.,
   `soliplex v0.47: <terse summary>`), the developer pastes the changelog
   text into the "Describe this release" textarea, and submits the form.

### Patch releases

Patch releases typically indicate bug fixes (a la <https://semver.org>).

1. After merging a bugfix PR to `main`, the developer backports
   the fix onto the most recent minor release branch inside its worktree
   using [`git cherry-pick`](https://git-scm.com/docs/git-cherry-pick).

   In the worktree for `main`, where the bugfix branch was created:

   ```bash
   git checkout main && git fetch --prune origin && git merge origin/main
   git log # verify the PR squash-merge hash
   ```

   In the release branch worktree:

   ```bash
   cd ../soliplex-v0.47.x
   git cherry-pick <pr-squash-merge-release-hash>
   ```

2. Once all bugfix PRs to be released have been merged and backported, the
   developer creates a new changelog using `git log`, using as the base
   either the most recent patch release for the branch (e.g. `v0.47.2`
   when making a new `v0.47.3` release), or the minor release tag if
   making the first patch release (i.e., `v0.47` when making the `v0.47.1`
   release):

   ```bash
   git log <base-tag>..v0.47.x > ../soliplex-v0.47.<patch#>.txt
   "$EDITOR" ../soliplex-v0.47.<patch#>.txt
   ```

3. The developer then creates a patch release tag in the release branch
   worktree:

   ```bash
   cd ../soliplex-v0.47.x
   # 'version' and the 'soliplex-skillkit' pin: '0.47.<patch#>'
   "$EDITOR" pyproject.toml
   # 'version': '0.47.<patch#>'
   "$EDITOR" skillkit/pyproject.toml
   uv sync --all-groups
   git commit pyproject.toml skillkit/pyproject.toml uv.lock \
       -m "chore: prep 'v0.47.<patch#>' release"
   git tag -s -F ../soliplex-v0.47.<patch#>.txt v0.47.<patch#>
   ```

   and pushes the tag / branch to GitHub:

   ```bash
   git push origin v0.47.x v0.47.<patch#>
   ```

4. The developer then makes a GitHub release from the new tag, exactly as
   for the minor release tag above.
