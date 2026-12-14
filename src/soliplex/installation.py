import contextlib
import dataclasses
import enum
import pathlib
import sqlite3
import warnings
from logging import config as logging_config

import anyio
import fastapi
import logfire
import pydantic_ai
from ag_ui import core as agui_core
from haiku.rag import config as hr_config
from sqlalchemy import sql as sqla_sql
from sqlalchemy.engine import make_url
from sqlalchemy.event import listens_for
from sqlalchemy.ext import asyncio as sqla_asyncio
from sqlalchemy.pool import NullPool

from soliplex import agents
from soliplex import alembic_migrations
from soliplex import authz
from soliplex import loggers
from soliplex import mcp_server
from soliplex import upload_hooks
from soliplex import util
from soliplex.authz import schema as authz_schema
from soliplex.config import agents as config_agents
from soliplex.config import authsystem as config_authsystem
from soliplex.config import completions as config_completions
from soliplex.config import installation as config_installation
from soliplex.config import logfire as config_logfire
from soliplex.config import rooms as config_rooms
from soliplex.config import routing as config_routing
from soliplex.config import secrets as config_secrets


class ProviderRole(enum.StrEnum):
    """How the installation uses a model.

    - A chat model answers a completion request.
    - An embedding model an embeddings request
    - A reranking model has no well-defined provider-agnostic endpoint.
    """

    CHAT = "chat"
    EMBEDDING = "embedding"
    RERANKING = "reranking"


class ConflictingProviderRole(ValueError):
    """A model name is configured for two roles on one provider URL."""

    def __init__(self, model_name, base_url, existing, conflicting):
        self.model_name = model_name
        self.base_url = base_url
        self.existing = existing
        self.conflicting = conflicting
        super().__init__(
            f"{model_name!r} on {base_url!r} is configured as both "
            f"{str(existing)!r} and {str(conflicting)!r}"
        )


ProviderURL = str | None
ProviderModelNames = dict[str, ProviderRole]
ProviderTypeInfo = dict[ProviderURL, ProviderModelNames]
ProviderInfoMap = dict[config_agents.LLMProviderType, ProviderTypeInfo]


def _add_provider_model(url_models, base_url, model_name, role):
    """Record 'model_name' as filling 'role' in 'url_models'.

    Raises 'ConflictingProviderRole' if the name is already recorded
    under a different role: one model cannot be both the chat model and
    the embedding model of a single server.
    """
    existing = url_models.get(model_name)

    if existing is not None and existing != role:
        raise ConflictingProviderRole(model_name, base_url, existing, role)

    url_models[model_name] = role


NO_AUTH_MODE_USER_TOKEN = {
    "name": "Phreddy Phlyntstone",
    "email": "phreddy@example.com",
    "preferred_username": "phreddy",
}


def _create_async_engine(url, **kwargs):
    """Create an async engine, tuned for file-based SQLite.

    For file-based SQLite databases this applies three PRAGMAs, in two
    different ways depending on their scope in SQLite:

    - 'journal_mode=WAL' (Write-Ahead Logging) lets readers and the
      writer proceed concurrently. It is a *persistent*, database-level
      setting stored in the file header, so it is set exactly once on a
      dedicated throwaway connection before the engine (and its pool)
      exist -- switching journal mode requires no other connection to be
      holding a lock. It does not apply to ':memory:' databases.

    - 'synchronous=NORMAL' and 'foreign_keys=ON' are *per-connection*
      settings that SQLite resets to its defaults (and 'foreign_keys'
      defaults to OFF) on every new connection, so they are re-applied
      from a 'connect' event listener that fires for each pooled
      connection. 'synchronous=NORMAL' is the recommended, fsync-light
      companion to WAL (crash-safe; only an OS crash / power loss can
      drop the last un-checkpointed transactions, never corrupt the
      file). 'foreign_keys=ON' turns on FK enforcement -- including
      'ON DELETE CASCADE' -- which SQLite otherwise leaves off.

    File-based SQLite additionally uses NullPool to avoid
    pool-exhaustion under async concurrency, and a 30-second busy
    timeout so concurrent writers wait rather than raise immediately.
    """
    connect_args = {}
    if "sqlite" in url:
        connect_args["check_same_thread"] = False
        db_path = make_url(url).database
        if db_path and db_path != ":memory:":
            connect_args["timeout"] = 30
            kwargs["poolclass"] = NullPool
            # WAL is persisted in the database file, so set it once here
            # rather than on every connection.
            db = sqlite3.connect(db_path)
            try:
                with db as conn:
                    conn.execute("PRAGMA journal_mode=WAL")
            finally:
                db.close()

    engine = sqla_asyncio.create_async_engine(
        url,
        connect_args=connect_args,
        **kwargs,
    )

    if "sqlite" in url:

        @listens_for(engine.sync_engine, "connect")
        def _set_sqlite_pragma(  # pragma: no cover
            dbapi_connection, connection_record
        ):
            # Both PRAGMAs below are per-connection and reset to their
            # defaults on every new connection, so they must be set here
            # (unlike WAL, which persists in the file).

            # 'NORMAL' is the recommended fsync level under WAL: much
            # faster than the 'FULL' default, still crash-safe.
            cursor_sync = dbapi_connection.cursor()
            cursor_sync.execute("PRAGMA synchronous=NORMAL")
            cursor_sync.close()

            # Enable FK enforcement / 'ON DELETE CASCADE' (off by
            # default). Fix https://github.com/soliplex/soliplex/issues/950
            cursor_fk = dbapi_connection.cursor()
            cursor_fk.execute("PRAGMA foreign_keys=ON")
            cursor_fk.close()

    return engine


TYPE_SFX_DBURI_DEPRECATION = """\
The '{stem}_dburi_{type_}' installation property is deprecated,
and will be removed after soliplex v0.84 (configured in {config_path}).
Use instead '{stem}_{type_}_dburi'.
"""


@dataclasses.dataclass(frozen=True)
class RoomConfigsReloaded:
    """The room IDs a reload added, removed, or changed, each sorted

    A room is 'changed' when its reloaded config compares unequal to the
    one it replaced.
    """

    added: tuple[str, ...]
    removed: tuple[str, ...]
    changed: tuple[str, ...]

    @classmethod
    def between(
        cls,
        before: config_rooms.RoomConfigMap,
        after: config_rooms.RoomConfigMap,
    ) -> "RoomConfigsReloaded":
        kept = before.keys() & after.keys()
        return cls(
            added=tuple(sorted(after.keys() - before.keys())),
            removed=tuple(sorted(before.keys() - after.keys())),
            changed=tuple(
                sorted(
                    room_id
                    for room_id in kept
                    if before[room_id] != after[room_id]
                )
            ),
        )


@dataclasses.dataclass
class Installation:
    _config: config_installation.InstallationConfig

    def get_secret(self, secret_name) -> str:
        secret_config = self._config.secrets_map[secret_name]
        return config_secrets.get_secret(secret_config)

    def resolve_secrets(self):
        config_secrets.resolve_secrets(self._config.secrets)

    def get_environment_sources(
        self, key
    ) -> list[config_installation.EnvironmentSource]:
        return self._config.get_environment_sources(key)

    def get_environment(self, key, default=None) -> str:
        return self._config.get_environment(key, default)

    def resolve_environment(self):
        self._config.resolve_environment()

    def resolve_app_routers(self):
        self._config.resolve_app_routers()

    @property
    def haiku_rag_config(self) -> hr_config.AppConfig:
        return self._config.haiku_rag_config

    @property
    def all_agent_configs(self) -> config_agents.AgentConfigMap:
        """Return a mapping by ID of all defined agent configs"""
        found: config_agents.AgentConfigMap = {}

        for ac in self._config.agent_configs:
            found[ac.id] = ac

        for rc in self._config.room_configs.values():
            found[rc.agent_config.id] = rc.agent_config
            # Models from quiz judge agents
            for quiz in rc.quizzes:
                if quiz.judge_agent:
                    found[quiz.judge_agent.id] = quiz.judge_agent

        for cc in self._config.completion_configs.values():
            found[cc.agent_config.id] = cc.agent_config

        return found

    @property
    def agent_provider_info(self) -> ProviderInfoMap:
        """Return a set of unique provider info across all agent configs"""
        found: ProviderInfoMap = {}

        for agent_config in self.all_agent_configs.values():
            provider_type = getattr(agent_config, "provider_type", None)

            if provider_type is not None:
                type_info = found.setdefault(provider_type, {})
                base_url = agent_config.llm_provider_base_url
                url_models = type_info.setdefault(base_url, {})
                _add_provider_model(
                    url_models,
                    base_url,
                    agent_config.llm_model_name,
                    ProviderRole.CHAT,
                )

        return found

    @property
    def haiku_rag_provider_info(self) -> ProviderInfoMap:
        hr = self.haiku_rag_config
        found: ProviderInfoMap = {}

        sections = (
            (hr.embeddings, ProviderRole.EMBEDDING),
            (hr.qa, ProviderRole.CHAT),
            (hr.reranking, ProviderRole.RERANKING),
        )

        for section, role in sections:
            if section and section.model:
                provider_type = section.model.provider
                type_info = found.setdefault(provider_type, {})
                base_url = section.model.base_url
                url_models = type_info.setdefault(base_url, {})
                _add_provider_model(
                    url_models,
                    base_url,
                    section.model.name,
                    role,
                )

        return found

    _all_provider_info: ProviderInfoMap | None = None

    @property
    def all_provider_info(self) -> ProviderInfoMap:
        if self._all_provider_info is None:
            found = self.agent_provider_info

            for provider_type, hr_info in self.haiku_rag_provider_info.items():
                ac_info = found.setdefault(provider_type, {})

                for hr_url, hr_models in hr_info.items():
                    ac_models = ac_info.setdefault(hr_url, {})

                    for model_name, role in hr_models.items():
                        _add_provider_model(
                            ac_models,
                            hr_url,
                            model_name,
                            role,
                        )

            ollama_url_info = found.get(config_agents.LLMProviderType.OLLAMA)

            if ollama_url_info is not None:
                no_url_models = ollama_url_info.pop(None, {})
                base_url = self.get_environment("OLLAMA_BASE_URL")
                base_url_models = ollama_url_info.setdefault(base_url, {})

                for model_name, role in no_url_models.items():
                    _add_provider_model(
                        base_url_models,
                        base_url,
                        model_name,
                        role,
                    )

            self._all_provider_info = found

        return self._all_provider_info

    @property
    def rooms_upload_path(self) -> pathlib.Path | None:
        return self._config.rooms_upload_path

    @property
    def threads_upload_path(self) -> pathlib.Path | None:
        return self._config.threads_upload_path

    @property
    def upload_staging_path(self) -> pathlib.Path | None:
        return self._config.upload_staging_path

    @property
    def upload_staging_dirs(self) -> list[pathlib.Path]:
        """The staging directories of the configured upload directories"""
        return list(
            dict.fromkeys(
                util.upload_staging_dir(uploads_root, self.upload_staging_path)
                for uploads_root in (
                    self.rooms_upload_path,
                    self.threads_upload_path,
                )
                if uploads_root is not None
            )
        )

    async def run_pre_store_upload_hooks(
        self,
        candidate: upload_hooks.UploadCandidate,
    ) -> list[upload_hooks.UploadHookFailure]:
        """Run the configured 'pre_store' upload hooks on 'candidate'

        See 'upload_hooks.run_pre_store_hooks', whose exceptions this
        raises.
        """
        return await upload_hooks.run_pre_store_hooks(
            candidate,
            self._config.upload_hooks,
            installation_config=self._config,
        )

    async def run_post_store_upload_hooks(
        self,
        candidate: upload_hooks.UploadCandidate,
    ) -> list[upload_hooks.UploadHookFailure]:
        """Run the configured 'post_store' upload hooks on 'candidate'"""
        return await upload_hooks.run_post_store_hooks(
            candidate,
            self._config.upload_hooks,
            installation_config=self._config,
        )

    @property
    def sandbox_workdirs_path(self) -> pathlib.Path | None:
        return self._config.sandbox_workdirs_path

    @property
    def logfire_config(self) -> config_logfire.LogfireConfig | None:
        return self._config.logfire_config

    @property
    def thread_persistence_sync_dburi(self) -> str:
        return self._config.thread_persistence_sync_dburi

    @property
    def thread_persistence_async_dburi(self) -> str:
        return self._config.thread_persistence_async_dburi

    @property
    def authorization_sync_dburi(self) -> str:
        return self._config.authorization_sync_dburi

    @property
    def authorization_async_dburi(self) -> str:
        return self._config.authorization_async_dburi

    @property
    def thread_persistence_migration_dburi(self) -> str | None:
        return self._config.thread_persistence_migration_dburi

    @property
    def thread_persistence_migration_policy(self):
        return self._config.thread_persistence_migration_policy

    @property
    def authorization_migration_dburi(self) -> str | None:
        return self._config.authorization_migration_dburi

    @property
    def authorization_migration_policy(self):
        return self._config.authorization_migration_policy

    @property
    def auth_disabled(self):
        return len(self._config.oidc_auth_system_configs) == 0

    @property
    def oidc_auth_system_configs(
        self,
    ) -> list[config_authsystem.OIDCAuthSystemConfig]:
        return self._config.oidc_auth_system_configs

    async def get_room_configs(
        self,
        *,
        user: dict,
        the_room_authz: authz.RoomAuthorizationPolicy = None,
        the_logger: loggers.LogWrapper = None,
    ) -> config_rooms.RoomConfigMap:
        """Return room configs available to the user"""
        if the_logger is None:
            logger = loggers.LogWrapper(
                loggers.AUTHZ_LOGGER_NAME,
                the_installation=self,
                user=user,
            )
        else:
            logger = the_logger.bind(loggers.AUTHZ_LOGGER_NAME, user=user)

        configs = self._config.room_configs

        if the_room_authz is not None:
            logger.debug(loggers.AUTHZ_FILTERING_ROOMS)
            allowed = await the_room_authz.filter_room_ids(
                configs.keys(),
                user_token=user,
                permission=authz.Permission.READ,
            )

            configs = {
                room_id: room_config
                for room_id, room_config in configs.items()
                if room_id in allowed
            }
        else:
            logger.debug(loggers.AUTHZ_NOT_FILTERING_ROOMS)

        return configs

    async def get_room_config(
        self,
        *,
        room_id: str,
        user: dict,
        the_room_authz: authz.RoomAuthorizationPolicy = None,
        the_logger: loggers.LogWrapper = None,
    ) -> config_rooms.RoomConfig:
        """Return a room config IFF available to the user.

        The room-access grant/deny decision is recorded on the audit trail
        by 'check_room_access' itself; 'the_logger' is accepted for
        signature symmetry with 'get_room_configs' (which still uses it for
        operational room-filtering traces).
        """
        if the_room_authz is not None:
            if not await the_room_authz.check_room_access(
                room_id=room_id,
                user_token=user,
                permission=authz.Permission.READ,
            ):
                raise KeyError(room_id)

        return self._config.room_configs[room_id]

    async def reload_room_configs(self) -> RoomConfigsReloaded:
        """Reload the room configs, off the event loop

        Reading and parsing the room configs is blocking file I/O, so it
        runs in a worker thread.  As 'InstallationConfig.reload_room_configs'
        does, a room config which fails to load raises, leaving the rooms
        already loaded in place.
        """
        before = self._config.room_configs
        after = await anyio.to_thread.run_sync(
            self._config.reload_room_configs,
        )

        return RoomConfigsReloaded.between(before, after)

    async def get_completion_configs(
        self,
        *,
        user: dict,
    ) -> dict[str, config_completions.CompletionConfig]:
        return self._config.completion_configs

    async def get_completion_config(
        self,
        *,
        completion_id: str,
        user: dict,
    ) -> config_completions.CompletionConfig:
        return self._config.completion_configs[completion_id]

    def _get_optional_agent_config(
        self,
        agent_config_id: str | None,
    ) -> config_agents.AgentConfig | None:
        if agent_config_id is None:
            return None
        return self._config.agent_configs_map[agent_config_id]

    def get_title_agent_config(
        self,
    ) -> config_agents.AgentConfig | None:
        return self._get_optional_agent_config(
            self._config.title_agent_config_id
        )

    def get_label_agent_config(
        self,
    ) -> config_agents.AgentConfig | None:
        return self._get_optional_agent_config(
            self._config.label_agent_config_id
        )

    def get_agent_by_id(
        self,
        agent_id: str,
    ) -> pydantic_ai.Agent:
        return agents.get_agent_from_configs(
            agent_config=self._config.agent_configs_map[agent_id],
            tool_configs={},
            mcp_client_toolset_configs={},
        )

    async def get_agent_for_room(
        self,
        *,
        room_id: str,
        user: dict,
        the_room_authz: authz.RoomAuthorizationPolicy = None,
        the_logger: loggers.LogWrapper = None,
    ) -> pydantic_ai.Agent:
        room_config = await self.get_room_config(
            room_id=room_id,
            user=user,
            the_room_authz=the_room_authz,
            the_logger=the_logger,
        )
        mcpcts_configs = room_config.mcp_client_toolset_configs

        return agents.get_agent_from_configs(
            agent_config=room_config.agent_config,
            tool_configs=room_config.tool_configs,
            mcp_client_toolset_configs=mcpcts_configs,
            capability_config=room_config.skills,
        )

    async def get_agent_for_completion(
        self,
        *,
        completion_id: str,
        user: dict,
    ) -> pydantic_ai.Agent:
        completion_config = await self.get_completion_config(
            completion_id=completion_id,
            user=user,
        )
        mcpcts_configs = completion_config.mcp_client_toolset_configs

        return agents.get_agent_from_configs(
            agent_config=completion_config.agent_config,
            tool_configs=completion_config.tool_configs,
            mcp_client_toolset_configs=mcpcts_configs,
        )

    async def get_agent_deps_for_room(
        self,
        *,
        room_id: str,
        user: dict,
        thread_persistence_engine: sqla_asyncio.AsyncEngine = None,
        the_room_authz: authz.RoomAuthorizationPolicy = None,
        run_agent_input: agui_core.RunAgentInput = None,
        the_logger: loggers.LogWrapper = None,
    ) -> pydantic_ai.Agent:
        room_config = await self.get_room_config(
            room_id=room_id,
            user=user,
            the_room_authz=the_room_authz,
            the_logger=the_logger,
        )

        kwargs = {}

        thread_id = run_id = None
        if run_agent_input is not None:
            thread_id = run_agent_input.thread_id
            run_id = run_agent_input.run_id

        if thread_persistence_engine is not None:
            kwargs["thread_persistence_engine"] = thread_persistence_engine

        return agents.AgentDependencies(
            the_installation=self,
            user=user,
            tool_configs=room_config.tool_configs,
            room_id=room_id,
            thread_id=thread_id,
            run_id=run_id,
            **kwargs,
        )

    async def get_agent_deps_for_completion(
        self,
        *,
        completion_id: str,
        user: dict,
        run_agent_input: agui_core.RunAgentInput = None,
    ) -> pydantic_ai.Agent:
        completion_config = await self.get_completion_config(
            completion_id=completion_id,
            user=user,
        )

        kwargs = {}

        return agents.AgentDependencies(
            the_installation=self,
            user=user,
            tool_configs=completion_config.tool_configs,
            **kwargs,
        )


async def get_the_installation(
    request: fastapi.Request,
) -> config_installation.InstallationConfig:
    return request.state.the_installation


depend_the_installation = fastapi.Depends(get_the_installation)


def apply_logfire_configuration(
    app: fastapi.FastAPI,
    the_installation: Installation,
    disable_logfire_console=False,
):
    logfire_config = the_installation.logfire_config

    if logfire_config is not None:
        # Disable Logfire's console output if we are sending data to Logfire
        logfire_kw = logfire_config.logfire_config_kwargs | {
            "console": False,
        }
        logfire.configure(**logfire_kw)

        ipydai = logfire_config.instrument_pydantic_ai

        if ipydai is not None:
            logfire.instrument_pydantic_ai(
                **ipydai.instrument_pydantic_ai_kwargs,
            )
        else:
            logfire.instrument_pydantic_ai()

        ifapi = logfire_config.instrument_fast_api

        if ifapi is not None:
            logfire.instrument_fastapi(
                app,
                **ifapi.instrument_fast_api_kwargs,
            )
        else:
            logfire.instrument_fastapi(app, capture_headers=True)
    else:
        # 'if-token-present' means nothing will be sent (and the example
        # will work) if you don't have logfire configured
        logfire_kw = {
            "send_to_logfire": "if-token-present",
        }

        if disable_logfire_console:
            logfire_kw["console"] = False

        logfire.configure(**logfire_kw)
        logfire.instrument_pydantic_ai()
        logfire.instrument_fastapi(app, capture_headers=True)


def add_user_as_admin(connection, *, email):
    json_path = authz.token_field_json_path("email", email)
    insert_stmt = sqla_sql.insert(authz_schema.AdminUser).values(
        json_path=json_path,
    )
    connection.execute(insert_stmt)


def add_no_auth_user_as_admin(connection):
    query = sqla_sql.select(authz_schema.AdminUser)
    result = connection.execute(query)
    has_admin_users = result.first() is not None

    if not has_admin_users:
        email = NO_AUTH_MODE_USER_TOKEN["email"]
        add_user_as_admin(connection, email=email)


@dataclasses.dataclass(frozen=True)
class Engines:
    """The two database engines an installation runs on."""

    threads_engine: sqla_asyncio.AsyncEngine
    authorization_engine: sqla_asyncio.AsyncEngine

    @property
    def as_context(self) -> dict:
        """The engines, under the names the app context knows them by."""
        return {
            "threads_engine": self.threads_engine,
            "authorization_engine": self.authorization_engine,
        }

    async def dispose_engines(self) -> None:
        """Release both engines' connection pools."""
        await self.threads_engine.dispose()
        await self.authorization_engine.dispose()


@contextlib.asynccontextmanager
async def open_engines(
    *,
    the_installation: Installation,
    multiple_writers: bool,
    no_auth_mode: bool,
):
    """Yield both engines, at the revision this release of soliplex expects.

    Handle the special case for `no_auth_mode` here, adding the default user
    as an admin for RAM-based authz databases.  See #1512.

    The engines are disposed on the way out, however the block ends -- a
    refused migration included.

    Each database is migrated through the engine returned here, and is
    created that way when it does not exist yet: the revisions are the
    schema (see 'soliplex.alembic_migrations').

    Refuse migrations prohibited by the installation's 'migration_policy',
    as well as in the case that the application runs with 'multiple_writers'.
    """
    threads_engine = _create_async_engine(
        the_installation.thread_persistence_async_dburi,
        json_serializer=util.serialize_sqla_json,
        pool_pre_ping=True,
    )
    authz_is_ram = (
        the_installation.authorization_async_dburi
        == config_installation.ASYNC_MEMORY_ENGINE_URL
    )
    authz_engine = _create_async_engine(
        the_installation.authorization_async_dburi,
        json_serializer=util.serialize_sqla_json,
        pool_pre_ping=True,
    )
    engines = Engines(
        threads_engine=threads_engine,
        authorization_engine=authz_engine,
    )
    try:
        for database, engine in (
            (alembic_migrations.AGUI, engines.threads_engine),
            (alembic_migrations.AUTHZ, engines.authorization_engine),
        ):
            await alembic_migrations.ensure_current_engine(
                engine,
                database,
                sole_writer=not multiple_writers,
                policy=alembic_migrations.migration_policy(
                    the_installation, database
                ),
            )

        if no_auth_mode and authz_is_ram:
            async with authz_engine.begin() as ra_connection:
                await ra_connection.run_sync(
                    add_no_auth_user_as_admin,
                )

        yield engines
    finally:
        await engines.dispose_engines()


def _log_config_warnings(the_installation, records):
    """Log each warning recorded while loading the installation config.

    ``records`` holds 'warnings.WarningMessage' instances.
    """
    the_logger = loggers.LogWrapper(
        loggers.SOLIPLEX_LOGGER_NAME,
        the_installation,
    )

    for record in records:
        the_logger.warning(
            loggers.INSTALLATION_CONFIG_WARNING,
            record.category.__name__,
            str(record.message),
        )


async def lifespan(
    app: fastapi.FastAPI,
    *,
    installation_path: pathlib.Path,
    no_auth_mode: bool = False,
    log_config_file: str = None,
    multiple_writers: bool = False,
):
    with warnings.catch_warnings(record=True) as config_warnings:
        warnings.simplefilter("always")
        i_config = config_installation.load_installation(installation_path)

        if no_auth_mode:
            del i_config.oidc_paths[:]

        i_config.reload_configurations()
        the_installation = Installation(i_config)
        the_installation.resolve_secrets()
        the_installation.resolve_environment()
        the_installation.resolve_app_routers()

    config_routing.add_registered_routers(app)

    if log_config_file is not None:
        log_config_file = pathlib.Path(log_config_file)
        logging_config_dict = config_installation._load_config_yaml(
            log_config_file
        )
    else:
        logging_config_dict = i_config.logging_config

    if logging_config_dict is not None:
        logging_config.dictConfig(logging_config_dict)
        disable_logfire_console = True
    else:
        disable_logfire_console = False

    apply_logfire_configuration(app, the_installation, disable_logfire_console)

    # Logging is now configured, so the audit log reaches its handlers.
    audit_log = loggers.ProcessLifetimeAuditLog()
    _log_config_warnings(the_installation, config_warnings)
    audit_log.server_starting()

    # Staged uploads left behind by a crash:  old enough that no upload
    # can still be in flight, so other workers' uploads are safe.
    await anyio.to_thread.run_sync(
        util.sweep_upload_staging_dirs,
        the_installation.upload_staging_dirs,
    )

    # Extract room configs FBO mcp_server.setup_mcp_for_rooms
    available_rooms = the_installation._config.room_configs

    # Extract values needed by the FastMCPTokenProvider
    auth_disabled = the_installation.auth_disabled
    url_safe_token_secret = the_installation.get_secret(
        "URL_SAFE_TOKEN_SECRET"
    )
    max_token_age_secs = the_installation.get_environment(
        "MCP_TOKEN_MAX_AGE",
        3600,
    )
    if isinstance(max_token_age_secs, str):
        max_token_age_secs = int(max_token_age_secs)

    async with open_engines(
        the_installation=the_installation,
        multiple_writers=multiple_writers,
        no_auth_mode=no_auth_mode,
    ) as the_engines:
        async with contextlib.AsyncExitStack() as stack:
            mcp_apps = mcp_server.setup_mcp_for_rooms(
                available_rooms=available_rooms,
                auth_disabled=auth_disabled,
                url_safe_token_secret=url_safe_token_secret,
                max_token_age_secs=max_token_age_secs,
            )

            for mcp_name, mcp_app in mcp_apps.items():
                mcp_lifespan = mcp_app.lifespan(app)
                await stack.enter_async_context(mcp_lifespan)
                app.mount(f"/mcp/{mcp_name}", mcp_app, name=f"mcp_{mcp_name}")

            audit_log.server_started()

            yield {
                "the_installation": the_installation
            } | the_engines.as_context

            audit_log.server_stopping()
