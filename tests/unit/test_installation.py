import contextlib
import dataclasses
import logging
import pathlib
import sqlite3
import threading
import warnings
from unittest import mock

import fastapi
import pytest
import sqlalchemy
from ag_ui import core as agui_core
from sqlalchemy import pool as sqla_pool  # NullPool
from sqlalchemy.ext import asyncio as sqla_asyncio

from soliplex import agents
from soliplex import alembic_migrations
from soliplex import authz
from soliplex import installation
from soliplex import loggers
from soliplex import models
from soliplex import secrets
from soliplex import upload_hooks
from soliplex import util
from soliplex.agui import schema as agui_schema
from soliplex.authz import schema as authz_schema
from soliplex.config import agents as config_agents
from soliplex.config import completions as config_completions
from soliplex.config import installation as config_installation
from soliplex.config import logfire as config_logfire
from soliplex.config import quizzes as config_quizzes
from soliplex.config import rooms as config_rooms
from soliplex.config import secrets as config_secrets
from soliplex.config import skills as config_skills
from soliplex.config import tools as config_tools

KEY = "test-key"
VALUE = "test-value"
DEFAULT = "test-default"

ADMIN_USER_EMAIL = "admin@example.com"
LOG_CONFIG_FILE = "logging.yaml"

SECRET_NAME_1 = "TEST_SECRET"
SECRET_NAME_2 = "OTHER_SECRET"
SECRET_CONFIG_1 = config_secrets.SecretConfig(secret_name=SECRET_NAME_1)
SECRET_CONFIG_2 = config_secrets.SecretConfig(secret_name=SECRET_NAME_2)
MISS_ERROR = object()
OLLAMA_BASE_URL = "http://ollama.example.com:11434"
URL_SAFE_TOKEN_SECRET_KEY = "really, seriously seekrit"

ROOM_ID = "test-room"
THREAD_ID = "test-agui-thread"
RUN_ID = "test-agui-run"

RUN_AGENT_INPUT = mock.create_autospec(
    agui_core.RunAgentInput,
    thread_id=THREAD_ID,
    run_id=RUN_ID,
)

NoSuchSecret = pytest.raises(KeyError)
RaisesSecretError = pytest.raises(secrets.SecretError)
NoRaise = contextlib.nullcontext()


@pytest.fixture
def test_user() -> models.UserProfile:
    return models.UserProfile(
        given_name="Phreddy",
        family_name="Phlyntstone",
        email="phreddy@example.com",
        preferred_username="phreddy",
    )


@pytest.mark.parametrize(
    "secrets_map, expectation",
    [
        ({}, NoSuchSecret),
        ({SECRET_NAME_1: SECRET_CONFIG_1}, NoRaise),
    ],
)
@mock.patch("soliplex.config.secrets.get_secret")
def test_installation_get_secret(gs, secrets_map, expectation):
    i_config = mock.create_autospec(
        config_installation.InstallationConfig,
        secrets_map=secrets_map,
    )
    the_installation = installation.Installation(i_config)

    with mock.patch("os.environ", clear=True):
        with expectation as expected:
            found = the_installation.get_secret(SECRET_NAME_1)

    if expected is None:
        assert found is gs.return_value
        gs.assert_called_once_with(SECRET_CONFIG_1)
    else:
        gs.assert_not_called()


@pytest.mark.parametrize(
    "secret_configs, expectation",
    [
        ((), NoRaise),
        ([SECRET_CONFIG_1], RaisesSecretError),
        ([SECRET_CONFIG_1, SECRET_CONFIG_2], RaisesSecretError),
    ],
)
@mock.patch("soliplex.config.secrets.resolve_secrets")
def test_installation_resolve_secrets(srs, secret_configs, expectation):
    i_config = mock.create_autospec(
        config_installation.InstallationConfig,
    )
    i_config.secrets = secret_configs
    the_installation = installation.Installation(i_config)

    with expectation as expected:
        if expected is not None:
            srs.side_effect = secrets.SecretError("testing")

        the_installation.resolve_secrets()

    srs.assert_called_once_with(secret_configs)


@pytest.mark.parametrize("w_default", [False, True])
def test_installation_get_environment(w_default):
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    kwargs = {}

    if w_default:
        kwargs["default"] = DEFAULT

    found = the_installation.get_environment(KEY, **kwargs)

    assert found is i_config.get_environment.return_value

    if w_default:
        i_config.get_environment.assert_called_once_with(KEY, DEFAULT)
    else:
        i_config.get_environment.assert_called_once_with(KEY, None)


def test_installation_get_environment_sources():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    found = the_installation.get_environment_sources(KEY)

    assert found is i_config.get_environment_sources.return_value

    i_config.get_environment_sources.assert_called_once_with(KEY)


@pytest.mark.parametrize("w_raise", [False, True])
def test_installation_resolve_environment(w_raise):
    i_config = mock.create_autospec(config_installation.InstallationConfig)

    if w_raise:
        i_config.resolve_environment.side_effect = (
            config_installation.MissingEnvVars(
                "test1,test2",
                [
                    config_installation.MissingEnvVar("test1"),
                    config_installation.MissingEnvVar("test2"),
                ],
            )
        )
    else:
        i_config.resolve_environment.return_value = None

    the_installation = installation.Installation(i_config)

    if w_raise:
        with pytest.raises(config_installation.MissingEnvVars):
            the_installation.resolve_environment()
    else:
        the_installation.resolve_environment()
        i_config.resolve_environment.assert_called_once_with()


def test_installation_resolve_app_routers():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    the_installation.resolve_app_routers()

    i_config.resolve_app_routers.assert_called_once_with()


def test_installation_haiku_rag_config():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert the_installation.haiku_rag_config is i_config.haiku_rag_config


@pytest.fixture(params=[None, "agent", "factory"])
def standalone_agents(request):
    kw = {}
    agent_configs = kw["agent_configs"] = []

    if request.param == "agent":
        standalone_agent = mock.create_autospec(
            config_agents.AgentConfig,
            id="standalone-agent",
            provider_type=config_agents.LLMProviderType.OLLAMA,
            llm_provider_base_url=OLLAMA_BASE_URL,
            model_name="standalone-model",
        )

        agent_configs.append(
            standalone_agent,
        )

    elif request.param == "factory":
        standalone_factory_agent = mock.create_autospec(
            config_agents.FactoryAgentConfig,
            id="standalone-factory-agent",
        )

        agent_configs.append(
            standalone_factory_agent,
        )

    return kw


@pytest.fixture(params=[False, True])
def quiz_judge_agents(request):
    kw = {}

    if request.param:
        kw["judge_agent"] = mock.create_autospec(
            config_agents.AgentConfig,
            id="judge-agent",
            provider_type=config_agents.LLMProviderType.OLLAMA,
            llm_provider_base_url=OLLAMA_BASE_URL,
            model_name="judge-model",
        )
    else:
        kw["judge_agent"] = None

    return kw


@pytest.fixture(params=[False, True])
def room_quizzes(request, quiz_judge_agents):
    kw = {"quizzes": []}

    if request.param:
        kw["quizzes"].append(
            mock.create_autospec(
                config_quizzes.QuizConfig,
                **quiz_judge_agents,
            )
        )

    return kw


@pytest.fixture(params=[False, True])
def rooms_with_agents(request, room_quizzes):
    kw = {}
    room_configs = kw["room_configs"] = {}

    if request.param:
        room_agent = mock.create_autospec(
            config_agents.AgentConfig,
            id="room-agent",
            provider_type=config_agents.LLMProviderType.OLLAMA,
            llm_provider_base_url=OLLAMA_BASE_URL,
            llm_model_name="room-model",
        )
        room_config = mock.create_autospec(
            config_rooms.RoomConfig,
            id="test-room",
            agent_config=room_agent,
            **room_quizzes,
        )
        room_configs["test-room"] = room_config

    return kw


@pytest.fixture(params=[False, True])
def completions_with_agents(request):
    kw = {}
    completion_configs = kw["completion_configs"] = {}

    if request.param:
        completion_agent = mock.create_autospec(
            config_agents.AgentConfig,
            id="completion-agent",
            provider_type=config_agents.LLMProviderType.OLLAMA,
            llm_provider_base_url=OLLAMA_BASE_URL,
            llm_model_name="completion-model",
        )
        completion_config = mock.create_autospec(
            config_completions.CompletionConfig,
            id="test-completion",
            agent_config=completion_agent,
        )
        completion_configs["test-completion"] = completion_config

    return kw


def test_installation_all_agent_configs(
    standalone_agents,
    rooms_with_agents,
    completions_with_agents,
):
    i_config = mock.create_autospec(
        config_installation.InstallationConfig,
        **standalone_agents,
        **rooms_with_agents,
        **completions_with_agents,
    )

    expected = {}

    if standalone_agents["agent_configs"]:
        expected |= {
            agent.id: agent for agent in standalone_agents["agent_configs"]
        }

    if rooms_with_agents["room_configs"]:
        expected |= {
            room.agent_config.id: room.agent_config
            for room in rooms_with_agents["room_configs"].values()
        }
        quizzes = []

        for room in rooms_with_agents["room_configs"].values():
            quizzes.extend(room.quizzes)

        expected |= {
            quiz.judge_agent.id: quiz.judge_agent
            for quiz in quizzes
            if quiz.judge_agent is not None
        }

    if completions_with_agents["completion_configs"]:
        expected |= {
            completion.agent_config.id: completion.agent_config
            for completion in (
                completions_with_agents["completion_configs"].values()
            )
        }

    the_installation = installation.Installation(i_config)

    found = the_installation.all_agent_configs

    assert found == expected


def test_installation_agent_provider_info(
    standalone_agents,
    rooms_with_agents,
    completions_with_agents,
):
    i_config = mock.create_autospec(
        config_installation.InstallationConfig,
        **standalone_agents,
        **rooms_with_agents,
        **completions_with_agents,
    )

    expected = {}

    def _add_agent(agent):
        # FactoryAgentConfig has no provider info or model
        provider_type = getattr(agent, "provider_type", None)

        if provider_type is not None:
            type_urls = expected.setdefault(agent.provider_type, {})
            url_models = type_urls.setdefault(agent.llm_provider_base_url, {})
            url_models[agent.llm_model_name] = installation.ProviderRole.CHAT

    if standalone_agents["agent_configs"]:
        for agent in standalone_agents["agent_configs"]:
            _add_agent(agent)

    if rooms_with_agents["room_configs"]:
        for room in rooms_with_agents["room_configs"].values():
            _add_agent(room.agent_config)

            for quiz in room.quizzes:
                if quiz.judge_agent:
                    _add_agent(quiz.judge_agent)

    if completions_with_agents["completion_configs"]:
        completion_configs = completions_with_agents["completion_configs"]
        for completion in completion_configs.values():
            _add_agent(completion.agent_config)

    the_installation = installation.Installation(i_config)

    found = the_installation.agent_provider_info

    assert found == expected


HR_SECTION_ROLES = {
    "embeddings": installation.ProviderRole.EMBEDDING,
    "qa": installation.ProviderRole.CHAT,
    "reranking": installation.ProviderRole.RERANKING,
}
HR_CONFIG_SECTIONS = list(HR_SECTION_ROLES)
TEST_MODEL_PROVIDER = "test-model-provider"
TEST_MODEL_BASE_URL = "https://provider.example.com:11434"
TEST_MODEL_NAME = "test-model-name"


@dataclasses.dataclass
class FauxHRModel:
    provider: str = TEST_MODEL_PROVIDER
    base_url: str = TEST_MODEL_BASE_URL
    name: str = TEST_MODEL_NAME


@pytest.fixture(params=[None] + HR_CONFIG_SECTIONS)
def hr_config_w_providers(request):
    hr_config = mock.Mock(
        spec_set=HR_CONFIG_SECTIONS + ["which"],
        which=request.param,
        embeddings=None,
        qa=None,
        reranking=None,
    )
    model = FauxHRModel()
    section = mock.Mock(spec_set=["model"], model=model)

    for section_name in HR_CONFIG_SECTIONS:
        if section_name == request.param:
            setattr(hr_config, section_name, section)

    return hr_config


def test_installation_haiku_rag_provider_info(hr_config_w_providers):
    i_config = mock.create_autospec(
        config_installation.InstallationConfig,
        haiku_rag_config=hr_config_w_providers,
    )
    the_installation = installation.Installation(i_config)

    expected = {}

    if hr_config_w_providers.which is not None:
        expected[TEST_MODEL_PROVIDER] = {
            TEST_MODEL_BASE_URL: {
                TEST_MODEL_NAME: HR_SECTION_ROLES[hr_config_w_providers.which],
            },
        }

    found = the_installation.haiku_rag_provider_info

    assert found == expected


def test__add_provider_model_records_role():
    url_models = {}

    installation._add_provider_model(
        url_models,
        TEST_MODEL_BASE_URL,
        TEST_MODEL_NAME,
        installation.ProviderRole.CHAT,
    )

    assert url_models == {TEST_MODEL_NAME: installation.ProviderRole.CHAT}


def test__add_provider_model_allows_repeated_role():
    url_models = {TEST_MODEL_NAME: installation.ProviderRole.CHAT}

    installation._add_provider_model(
        url_models,
        TEST_MODEL_BASE_URL,
        TEST_MODEL_NAME,
        installation.ProviderRole.CHAT,
    )

    assert url_models == {TEST_MODEL_NAME: installation.ProviderRole.CHAT}


def test__add_provider_model_rejects_conflicting_role():
    url_models = {TEST_MODEL_NAME: installation.ProviderRole.CHAT}

    with pytest.raises(installation.ConflictingProviderRole) as exc_info:
        installation._add_provider_model(
            url_models,
            TEST_MODEL_BASE_URL,
            TEST_MODEL_NAME,
            installation.ProviderRole.EMBEDDING,
        )

    found = exc_info.value
    assert found.model_name == TEST_MODEL_NAME
    assert found.base_url == TEST_MODEL_BASE_URL
    assert found.existing == installation.ProviderRole.CHAT
    assert found.conflicting == installation.ProviderRole.EMBEDDING
    assert TEST_MODEL_NAME in str(found)


def test_installation_haiku_rag_provider_info_w_conflicting_roles():
    # One name serving as both the QA model and the embeddings model of
    # a single server cannot be probed two ways; say so rather than
    # silently letting one role win.
    model = FauxHRModel()
    hr_config = mock.Mock(
        spec_set=HR_CONFIG_SECTIONS,
        embeddings=mock.Mock(spec_set=["model"], model=model),
        qa=mock.Mock(spec_set=["model"], model=model),
        reranking=None,
    )
    i_config = mock.create_autospec(
        config_installation.InstallationConfig,
        haiku_rag_config=hr_config,
    )
    the_installation = installation.Installation(i_config)

    with pytest.raises(installation.ConflictingProviderRole) as exc_info:
        _ = the_installation.haiku_rag_provider_info

    assert exc_info.value.model_name == TEST_MODEL_NAME


def test_installation_all_provider_info_w_already():
    i_config = mock.create_autospec(
        config_installation.InstallationConfig,
    )
    already = object()
    the_installation = installation.Installation(i_config)
    the_installation._all_provider_info = already

    found = the_installation.all_provider_info

    assert found is already


def test_installation_all_provider_info_wo_already(
    standalone_agents,
    rooms_with_agents,
    completions_with_agents,
    hr_config_w_providers,
):
    i_config = mock.create_autospec(
        config_installation.InstallationConfig,
        haiku_rag_config=hr_config_w_providers,
        **standalone_agents,
        **rooms_with_agents,
        **completions_with_agents,
    )
    i_config.get_environment.side_effect = {
        "OLLAMA_BASE_URL": OLLAMA_BASE_URL,
    }.get
    the_installation = installation.Installation(i_config)

    expected = {}

    def _add_agent(agent):
        # FactoryAgentConfig has no provider info or model
        provider_type = getattr(agent, "provider_type", None)

        if provider_type is not None:
            type_urls = expected.setdefault(agent.provider_type, {})
            url_models = type_urls.setdefault(agent.llm_provider_base_url, {})
            url_models[agent.llm_model_name] = installation.ProviderRole.CHAT

    if standalone_agents["agent_configs"]:
        for agent in standalone_agents["agent_configs"]:
            _add_agent(agent)

    if rooms_with_agents["room_configs"]:
        for room in rooms_with_agents["room_configs"].values():
            _add_agent(room.agent_config)

            for quiz in room.quizzes:
                if quiz.judge_agent:
                    _add_agent(quiz.judge_agent)

    if completions_with_agents["completion_configs"]:
        completion_configs = completions_with_agents["completion_configs"]
        for completion in completion_configs.values():
            _add_agent(completion.agent_config)

    if hr_config_w_providers.which is not None:
        expected[TEST_MODEL_PROVIDER] = {
            TEST_MODEL_BASE_URL: {
                TEST_MODEL_NAME: HR_SECTION_ROLES[hr_config_w_providers.which],
            },
        }

    found = the_installation.all_provider_info

    assert found == expected


def test_installation_all_provider_info_folds_models_wo_base_url():
    # An Ollama agent that names no base URL is served by OLLAMA_BASE_URL,
    # so its model folds onto that URL's entry, keeping its role.
    agent = mock.create_autospec(
        config_agents.AgentConfig,
        id="no-url-agent",
        provider_type=config_agents.LLMProviderType.OLLAMA,
        llm_provider_base_url=None,
        llm_model_name="no-url-model",
    )
    i_config = mock.create_autospec(
        config_installation.InstallationConfig,
        agent_configs=[agent],
        room_configs={},
        completion_configs={},
        haiku_rag_config=mock.Mock(
            spec_set=HR_CONFIG_SECTIONS,
            embeddings=None,
            qa=None,
            reranking=None,
        ),
    )
    i_config.get_environment.side_effect = {
        "OLLAMA_BASE_URL": OLLAMA_BASE_URL,
    }.get
    the_installation = installation.Installation(i_config)

    found = the_installation.all_provider_info

    assert found == {
        config_agents.LLMProviderType.OLLAMA: {
            OLLAMA_BASE_URL: {
                "no-url-model": installation.ProviderRole.CHAT,
            },
        },
    }


def test_installation_rooms_upload_path():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert the_installation.rooms_upload_path is i_config.rooms_upload_path


def test_installation_threads_upload_path():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert the_installation.threads_upload_path is i_config.threads_upload_path


def test_installation_upload_staging_path():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert the_installation.upload_staging_path is i_config.upload_staging_path


@pytest.mark.parametrize("w_rooms", [False, True])
@pytest.mark.parametrize("w_threads", [False, True])
@pytest.mark.parametrize("w_staging", [False, True])
def test_installation_upload_staging_dirs(w_rooms, w_threads, w_staging):
    rooms = pathlib.Path("/uploads/rooms")
    threads = pathlib.Path("/uploads/threads")
    staging = pathlib.Path("/staging")
    i_config = mock.create_autospec(
        config_installation.InstallationConfig,
        rooms_upload_path=rooms if w_rooms else None,
        threads_upload_path=threads if w_threads else None,
        upload_staging_path=staging if w_staging else None,
    )
    the_installation = installation.Installation(i_config)

    found = the_installation.upload_staging_dirs

    if w_staging:
        # Both upload directories share the one staging directory.
        expected = [staging] if (w_rooms or w_threads) else []
    else:
        expected = [
            root / util.UPLOAD_STAGING_DIRNAME
            for root, configured in [(rooms, w_rooms), (threads, w_threads)]
            if configured
        ]

    assert found == expected


@pytest.mark.anyio
@pytest.mark.parametrize("w_stage", ["pre", "post"])
async def test_installation_run_upload_hooks(w_stage):
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)
    candidate = object()
    func_name = f"run_{w_stage}_store_hooks"

    with mock.patch.object(
        upload_hooks,
        func_name,
        new_callable=mock.AsyncMock,
    ) as run_hooks:
        method = getattr(the_installation, f"run_{w_stage}_store_upload_hooks")
        found = await method(candidate)

    assert found is run_hooks.return_value
    run_hooks.assert_awaited_once_with(
        candidate,
        i_config.upload_hooks,
        installation_config=i_config,
    )


def test_installation_sandbox_workdirs_path():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert (
        the_installation.sandbox_workdirs_path
        is i_config.sandbox_workdirs_path
    )


def test_installation_logfire_config():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert the_installation.logfire_config is i_config.logfire_config


def test_installation_thread_persistence_sync_dburi():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert (
        the_installation.thread_persistence_sync_dburi
        is i_config.thread_persistence_sync_dburi
    )


def test_installation_thread_persistence_async_dburi():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert (
        the_installation.thread_persistence_async_dburi
        is i_config.thread_persistence_async_dburi
    )


def test_installation_authorization_sync_dburi():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert (
        the_installation.authorization_sync_dburi
        is i_config.authorization_sync_dburi
    )


def test_installation_authorization_async_dburi():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert (
        the_installation.authorization_async_dburi
        is i_config.authorization_async_dburi
    )


def test_installation_thread_persistence_migration_dburi():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert (
        the_installation.thread_persistence_migration_dburi
        is i_config.thread_persistence_migration_dburi
    )


def test_installation_thread_persistence_migration_policy():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert (
        the_installation.thread_persistence_migration_policy
        is i_config.thread_persistence_migration_policy
    )


def test_installation_authorization_migration_dburi():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert (
        the_installation.authorization_migration_dburi
        is i_config.authorization_migration_dburi
    )


def test_installation_authorization_migration_policy():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert (
        the_installation.authorization_migration_policy
        is i_config.authorization_migration_policy
    )


@pytest.mark.parametrize("w_oidc_configs", [[], [object()]])
def test_installation_auth_disabled(w_oidc_configs):
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.oidc_auth_system_configs = w_oidc_configs

    the_installation = installation.Installation(i_config)

    assert the_installation.auth_disabled == (not w_oidc_configs)


def test_installation_oidc_auth_system_configs():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)

    assert (
        the_installation.oidc_auth_system_configs
        is i_config.oidc_auth_system_configs
    )


@pytest.fixture
def r_configs():
    r_config = mock.create_autospec(config_rooms.RoomConfig)
    return {"room_id": r_config}


class FauxRoomAuthz:
    def __init__(self, allowed):
        self.allowed = allowed

    async def check_room_access(
        self,
        room_id,
        user_token,
        permission: authz.Permission,
    ):
        return self.allowed

    async def filter_room_ids(
        self,
        room_ids,
        user_token,
        permission: authz.Permission,
    ):
        if self.allowed:
            return room_ids
        else:
            return []


@pytest.fixture(params=[None, False, True])
def authz_kwargs(request):
    kw = {}
    if request.param is not None:
        kw["the_room_authz"] = FauxRoomAuthz(request.param)
    return kw


@pytest.fixture
def the_logger():
    return mock.create_autospec(loggers.LogWrapper)


@pytest.mark.anyio
@pytest.mark.parametrize("w_the_logger", [False, True])
@mock.patch("soliplex.loggers.LogWrapper")
async def test_installation_get_room_configs(
    lw_klass,
    test_user,
    authz_kwargs,
    r_configs,
    the_logger,
    w_the_logger,
):
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.room_configs = r_configs

    the_installation = installation.Installation(i_config)

    if w_the_logger:
        exp_logger = the_logger.bind.return_value

        found = await the_installation.get_room_configs(
            user=test_user,
            **authz_kwargs,
            the_logger=the_logger,
        )

        the_logger.bind.assert_called_once_with(
            loggers.AUTHZ_LOGGER_NAME,
            user=test_user,
        )

    else:
        exp_logger = lw_klass.return_value

        found = await the_installation.get_room_configs(
            user=test_user,
            **authz_kwargs,
        )

        lw_klass.assert_called_once_with(
            loggers.AUTHZ_LOGGER_NAME,
            the_installation=the_installation,
            user=test_user,
        )

    if authz_kwargs:
        allowed = authz_kwargs["the_room_authz"].allowed
        exp_logger.debug.assert_called_once_with(
            loggers.AUTHZ_FILTERING_ROOMS,
        )
        if allowed:
            assert found == r_configs
        else:
            assert found == {}
    else:
        assert found == r_configs
        exp_logger.debug.assert_called_once_with(
            loggers.AUTHZ_NOT_FILTERING_ROOMS,
        )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_room_id, raises", [("room_id", False), ("nonesuch", True)]
)
async def test_installation_get_room_config(
    test_user,
    authz_kwargs,
    r_configs,
    w_room_id,
    raises,
):
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.room_configs = r_configs
    the_installation = installation.Installation(i_config)

    if authz_kwargs:
        denied = not authz_kwargs["the_room_authz"].allowed
    else:
        denied = False

    if raises or denied:
        with pytest.raises(KeyError):
            await the_installation.get_room_config(
                room_id=w_room_id,
                user=test_user,
                **authz_kwargs,
            )
    else:
        found = await the_installation.get_room_config(
            room_id=w_room_id,
            user=test_user,
            **authz_kwargs,
        )

        assert found is r_configs[w_room_id]


def test_roomconfigsreloaded_between():
    kept, old_changed, new_changed = object(), object(), object()
    before = {
        "kept": kept,
        "changed": old_changed,
        "removed": object(),
        "also_removed": object(),
    }
    after = {
        "kept": kept,
        "changed": new_changed,
        "added": object(),
    }

    found = installation.RoomConfigsReloaded.between(before, after)

    assert found == installation.RoomConfigsReloaded(
        added=("added",),
        removed=("also_removed", "removed"),
        changed=("changed",),
    )


@pytest.mark.anyio
async def test_installation_reload_room_configs():
    before = {"kept": object(), "removed": object()}
    after = {"kept": before["kept"], "added": object()}
    reloaded_in_threads = []

    def _reload_room_configs():
        reloaded_in_threads.append(threading.get_ident())
        return after

    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.room_configs = before
    i_config.reload_room_configs.side_effect = _reload_room_configs
    the_installation = installation.Installation(i_config)

    found = await the_installation.reload_room_configs()

    assert found == installation.RoomConfigsReloaded(
        added=("added",),
        removed=("removed",),
        changed=(),
    )
    # The blocking reload ran off the event loop's thread
    assert reloaded_in_threads != [threading.get_ident()]
    assert len(reloaded_in_threads) == 1


@pytest.mark.anyio
async def test_installation_reload_room_configs_w_failure():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.room_configs = {"kept": object()}
    i_config.reload_room_configs.side_effect = ValueError("broken room")
    the_installation = installation.Installation(i_config)

    with pytest.raises(ValueError, match="broken room"):
        await the_installation.reload_room_configs()


@pytest.mark.anyio
async def test_installation_get_completion_configs(test_user):
    c_config = mock.create_autospec(config_completions.CompletionConfig)
    c_configs = {"completion_id": c_config}
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.completion_configs = c_configs

    the_installation = installation.Installation(i_config)

    found = await the_installation.get_completion_configs(user=test_user)

    assert found == c_configs


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_completion_id, raises", [("completion_id", False), ("nonesuch", True)]
)
async def test_installation_get_completion_config(
    test_user,
    w_completion_id,
    raises,
):
    c_config = mock.create_autospec(config_completions.CompletionConfig)
    c_configs = {"completion_id": c_config}
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.completion_configs = c_configs

    the_installation = installation.Installation(i_config)

    if raises:
        with pytest.raises(KeyError):
            await the_installation.get_completion_config(
                completion_id=w_completion_id,
                user=test_user,
            )
    else:
        found = await the_installation.get_completion_config(
            completion_id=w_completion_id,
            user=test_user,
        )

        assert found is c_config


@pytest.mark.parametrize(
    "w_title_agent_config_id",
    [None, "title_agent"],
)
def test_installation_get_title_agent_config(
    w_title_agent_config_id,
):
    a_config = mock.create_autospec(config_agents.AgentConfig)

    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.title_agent_config_id = w_title_agent_config_id
    i_config.agent_configs_map = {"title_agent": a_config}

    the_installation = installation.Installation(i_config)

    found = the_installation.get_title_agent_config()

    if w_title_agent_config_id is None:
        assert found is None
    else:
        assert found is a_config


@pytest.mark.parametrize(
    "w_label_agent_config_id",
    [None, "label_agent"],
)
def test_installation_get_label_agent_config(
    w_label_agent_config_id,
):
    a_config = mock.create_autospec(config_agents.AgentConfig)

    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.label_agent_config_id = w_label_agent_config_id
    i_config.agent_configs_map = {"label_agent": a_config}

    the_installation = installation.Installation(i_config)

    found = the_installation.get_label_agent_config()

    if w_label_agent_config_id is None:
        assert found is None
    else:
        assert found is a_config


@pytest.mark.parametrize(
    "w_agent_id, raises", [("agent_id", False), ("nonesuch", True)]
)
@mock.patch("soliplex.agents.get_agent_from_configs")
def test_installation_get_agent_by_id(gafc, w_agent_id, raises):
    a_config = mock.create_autospec(config_agents.AgentConfig)

    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.agent_configs_map = {"agent_id": a_config}

    the_installation = installation.Installation(i_config)

    if raises:
        with pytest.raises(KeyError):
            the_installation.get_agent_by_id(w_agent_id)
    else:
        found = the_installation.get_agent_by_id(w_agent_id)
        assert found is gafc.return_value
        gafc.assert_called_once_with(
            agent_config=a_config,
            tool_configs={},
            mcp_client_toolset_configs={},
        )


@pytest.mark.anyio
@pytest.mark.parametrize("w_room_skills", [False, True])
@pytest.mark.parametrize(
    "w_room_id, raises", [("room_id", False), ("nonesuch", True)]
)
@mock.patch("soliplex.agents.get_agent_from_configs")
async def test_installation_get_agent_for_room(
    gafc,
    test_user,
    authz_kwargs,
    w_room_id,
    raises,
    w_room_skills,
):
    a_config = mock.create_autospec(config_agents.AgentConfig)

    tc_config = mock.create_autospec(config_tools.ToolConfig)
    sdtc_config = mock.create_autospec(config_tools.ToolConfig)

    mcp_stdio_config = mock.create_autospec(
        config_tools.Stdio_MCP_ClientToolsetConfig
    )
    mcp_http_streaming_config = mock.create_autospec(
        config_tools.HTTP_MCP_ClientToolsetConfig
    )
    mcp_sse_config = mock.create_autospec(
        config_tools.SSE_MCP_ClientToolsetConfig
    )

    r_config = mock.create_autospec(config_rooms.RoomConfig)
    r_config.agent_config = a_config

    exp_gafc_kwargs = {}

    if w_room_skills:
        r_config.skills = mock.create_autospec(config_skills.RoomSkillsConfig)
        exp_gafc_kwargs["capability_config"] = r_config.skills
    else:
        r_config.skills = None
        exp_gafc_kwargs["capability_config"] = None

    t_configs = r_config.tool_configs = {
        "test_tool": tc_config,
        "test_sdtc": sdtc_config,
    }
    mcp_configs = r_config.mcp_client_toolset_configs = {
        "test_stdio": mcp_stdio_config,
        "test_http": mcp_http_streaming_config,
        "test_sse": mcp_sse_config,
    }

    r_configs = {"room_id": r_config}
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.room_configs = r_configs

    if authz_kwargs:
        allowed = authz_kwargs["the_room_authz"].allowed
    else:
        allowed = True

    the_installation = installation.Installation(i_config)

    if raises:
        with pytest.raises(KeyError):
            await the_installation.get_agent_for_room(
                room_id=w_room_id,
                user=test_user,
                **authz_kwargs,
            )
    else:
        if not allowed:
            with pytest.raises(KeyError):
                await the_installation.get_agent_for_room(
                    room_id=w_room_id,
                    user=test_user,
                    **authz_kwargs,
                )

            gafc.assert_not_called()

        else:
            found = await the_installation.get_agent_for_room(
                room_id=w_room_id,
                user=test_user,
                **authz_kwargs,
            )

            assert found is gafc.return_value

            gafc.assert_called_once_with(
                agent_config=a_config,
                tool_configs=t_configs,
                mcp_client_toolset_configs=mcp_configs,
                **exp_gafc_kwargs,
            )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_completion_id, raises", [("completion_id", False), ("nonesuch", True)]
)
@mock.patch("soliplex.agents.get_agent_from_configs")
async def test_installation_get_agent_for_completion(
    gafc,
    test_user,
    w_completion_id,
    raises,
):
    a_config = mock.create_autospec(config_agents.AgentConfig)

    tc_config = mock.create_autospec(config_tools.ToolConfig)
    sdtc_config = mock.create_autospec(config_tools.ToolConfig)

    mcp_stdio_config = mock.create_autospec(
        config_tools.Stdio_MCP_ClientToolsetConfig
    )
    mcp_http_streaming_config = mock.create_autospec(
        config_tools.HTTP_MCP_ClientToolsetConfig
    )
    mcp_sse_config = mock.create_autospec(
        config_tools.SSE_MCP_ClientToolsetConfig
    )

    c_config = mock.create_autospec(config_completions.CompletionConfig)
    c_config.agent_config = a_config
    t_configs = c_config.tool_configs = {
        "test_tool": tc_config,
        "test_sdtc": sdtc_config,
    }
    mcp_configs = c_config.mcp_client_toolset_configs = {
        "test_stdio": mcp_stdio_config,
        "test_http": mcp_http_streaming_config,
        "test_sse": mcp_sse_config,
    }

    c_configs = {"completion_id": c_config}
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.completion_configs = c_configs

    the_installation = installation.Installation(i_config)

    if raises:
        with pytest.raises(KeyError):
            await the_installation.get_agent_for_completion(
                completion_id=w_completion_id,
                user=test_user,
            )
        gafc.assert_not_called()
    else:
        found = await the_installation.get_agent_for_completion(
            completion_id=w_completion_id,
            user=test_user,
        )
        assert found is gafc.return_value
        gafc.assert_called_once_with(
            agent_config=a_config,
            tool_configs=t_configs,
            mcp_client_toolset_configs=mcp_configs,
        )


@pytest.mark.anyio
@pytest.mark.parametrize("w_tp_engine", [False, True])
@pytest.mark.parametrize("w_run_agent_input", [False, True])
@pytest.mark.parametrize(
    "w_room_id, raises", [("room_id", False), ("nonesuch", True)]
)
async def test_installation_get_agent_deps_for_room(
    test_user,
    authz_kwargs,
    w_room_id,
    raises,
    w_run_agent_input,
    w_tp_engine,
):
    tc_config = mock.create_autospec(config_tools.ToolConfig)
    sdtc_config = mock.create_autospec(config_tools.ToolConfig)

    r_config = mock.create_autospec(config_rooms.RoomConfig)
    t_configs = r_config.tool_configs = {
        "test_tool": tc_config,
        "test_sdtc": sdtc_config,
    }

    r_configs = {"room_id": r_config}
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.room_configs = r_configs

    if authz_kwargs:
        allowed = authz_kwargs["the_room_authz"].allowed
    else:
        allowed = True

    the_installation = installation.Installation(i_config)

    kw = {}
    if w_run_agent_input:
        kw["run_agent_input"] = RUN_AGENT_INPUT

    tp_engine = mock.create_autospec(sqla_asyncio.AsyncEngine)
    if w_tp_engine:
        kw["thread_persistence_engine"] = tp_engine

    if raises:
        with pytest.raises(KeyError):
            await the_installation.get_agent_deps_for_room(
                room_id=w_room_id,
                user=test_user,
                **authz_kwargs,
                **kw,
            )
    else:
        if not allowed:
            with pytest.raises(KeyError):
                await the_installation.get_agent_deps_for_room(
                    room_id=w_room_id,
                    user=test_user,
                    **authz_kwargs,
                    **kw,
                )
        else:
            found = await the_installation.get_agent_deps_for_room(
                room_id=w_room_id,
                user=test_user,
                **authz_kwargs,
                **kw,
            )

            assert isinstance(found, agents.AgentDependencies)

            assert found.the_installation is the_installation
            assert found.room_id == w_room_id
            assert found.user == test_user
            assert found.tool_configs == t_configs

            if w_run_agent_input:
                assert found.thread_id == RUN_AGENT_INPUT.thread_id
                assert found.run_id == RUN_AGENT_INPUT.run_id

            if w_tp_engine:
                assert found.thread_persistence_engine is tp_engine
            else:
                assert found.thread_persistence_engine is None


@pytest.mark.anyio
@pytest.mark.parametrize("w_run_agent_input", [False, True])
@pytest.mark.parametrize(
    "w_completion_id, raises", [("completion_id", False), ("nonesuch", True)]
)
async def test_installation_get_agent_deps_for_completion(
    test_user,
    w_completion_id,
    raises,
    w_run_agent_input,
):
    tc_config = mock.create_autospec(config_tools.ToolConfig)
    sdtc_config = mock.create_autospec(config_tools.ToolConfig)

    c_config = mock.create_autospec(config_completions.CompletionConfig)
    t_configs = c_config.tool_configs = {
        "test_tool": tc_config,
        "test_sdtc": sdtc_config,
    }

    c_configs = {"completion_id": c_config}
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    i_config.completion_configs = c_configs

    the_installation = installation.Installation(i_config)

    kw = {}
    if w_run_agent_input:
        kw["run_agent_input"] = RUN_AGENT_INPUT

    if raises:
        with pytest.raises(KeyError):
            await the_installation.get_agent_deps_for_completion(
                completion_id=w_completion_id,
                user=test_user,
                **kw,
            )
    else:
        found = await the_installation.get_agent_deps_for_completion(
            completion_id=w_completion_id,
            user=test_user,
            **kw,
        )

        assert isinstance(found, agents.AgentDependencies)

        assert found.the_installation is the_installation
        assert found.room_id is None
        assert found.user == test_user
        assert found.tool_configs == t_configs


@pytest.mark.anyio
async def test_get_the_installation():
    i_config = mock.create_autospec(config_installation.InstallationConfig)
    the_installation = installation.Installation(i_config)
    request = mock.create_autospec(fastapi.Request)
    request.state.the_installation = the_installation

    found = await installation.get_the_installation(request)

    assert found is the_installation


@pytest.mark.parametrize("w_disable_lc", [None, False, True])
@pytest.mark.parametrize("w_logfire_config", [None, "bare", "ipydai", "ifapi"])
@mock.patch("soliplex.installation.logfire")
def test_apply_logfire_configuration(logfire, w_logfire_config, w_disable_lc):
    app = mock.Mock(spec_set=())
    the_installation = mock.Mock(spec_set=["logfire_config"])

    kwargs = {}

    if w_disable_lc is not None:
        kwargs["disable_logfire_console"] = w_disable_lc

    if w_logfire_config is not None:
        logfire_config = mock.create_autospec(config_logfire.LogfireConfig)
        logfire_config.logfire_config_kwargs = {"foo": "bar"}

        if w_logfire_config == "ipydai":
            ipydai = logfire_config.instrument_pydantic_ai
            ipydai.instrument_pydantic_ai_kwargs = {"baz": "bam"}
        else:
            logfire_config.instrument_pydantic_ai = None

        if w_logfire_config == "ifapi":
            ifapi = logfire_config.instrument_fast_api
            ifapi.instrument_fast_api_kwargs = {"qux": "spam"}
        else:
            logfire_config.instrument_fast_api = None

        the_installation.logfire_config = logfire_config
    else:
        the_installation.logfire_config = None

    installation.apply_logfire_configuration(app, the_installation, **kwargs)

    if w_logfire_config is not None:
        logfire.configure.assert_called_once_with(
            foo="bar",
            console=False,
        )

        if w_logfire_config == "ipydai":
            logfire.instrument_pydantic_ai.assert_called_once_with(
                baz="bam",
            )
        elif w_logfire_config == "ifapi":
            logfire.instrument_fastapi.assert_called_once_with(
                app,
                qux="spam",
            )
    else:
        if w_disable_lc:
            logfire.configure.assert_called_once_with(
                send_to_logfire="if-token-present",
                console=False,
            )
        else:
            logfire.configure.assert_called_once_with(
                send_to_logfire="if-token-present",
            )

        logfire.instrument_pydantic_ai.assert_called_with()
        logfire.instrument_fastapi.assert_called_with(
            app,
            capture_headers=True,
        )


def test_add_user_as_admin():
    conn = mock.create_autospec(sqlalchemy.Connection)

    installation.add_user_as_admin(conn, email=ADMIN_USER_EMAIL)

    (insert_call,) = conn.execute.call_args_list
    (insert,) = insert_call.args
    assert insert.table.name == "admin_users"


@pytest.mark.parametrize("w_admin_user", [False, True])
@mock.patch("soliplex.installation.add_user_as_admin")
def test_add_no_auth_user_as_admin(auaa, w_admin_user):
    already = object()
    query_result = mock.Mock(spec_set=["first"])
    insert_result = mock.Mock(spec_set=())

    if w_admin_user:
        query_result.first.return_value = already
    else:
        query_result.first.return_value = None

    conn = mock.create_autospec(sqlalchemy.Connection)

    if w_admin_user:  # no call to insert
        conn.execute.side_effect = [
            query_result,
        ]
    else:
        conn.execute.side_effect = [
            query_result,
            insert_result,
        ]

    installation.add_no_auth_user_as_admin(conn)

    (query_call,) = conn.execute.call_args_list
    (query,) = query_call.args
    assert str(query).startswith("SELECT admin_users")

    if not w_admin_user:
        (auaa_called,) = auaa.call_args_list
        (conn,) = auaa_called.args
        assert isinstance(conn, sqlalchemy.Connection)
        assert auaa_called.kwargs == {
            "email": installation.NO_AUTH_MODE_USER_TOKEN["email"],
        }


def _mock_mcp_app(key):
    async def _mock_lifespan(_ignored):
        yield None

    result = mock.MagicMock(spec_set=["lifespan"])
    result.lifespan = contextlib.asynccontextmanager(_mock_lifespan)
    return result


@pytest.fixture
def mcp_apps():
    return {key: _mock_mcp_app(key) for key in ["room1", "room2"]}


# --------------------------------------------------------------------------
# Engines / open_engines
# --------------------------------------------------------------------------
def _memory_installation():
    """An installation whose two databases are throwaway and in memory.

    A real 'InstallationConfig' rather than a double: its defaults already
    are what this needs -- both DBURIs in memory, no migration policy --
    and it keeps answering correctly as 'open_engines' reads more of it,
    where a double has to be taught each new property by hand.
    """
    return installation.Installation(
        config_installation.InstallationConfig(id="open-engines-testcase")
    )


def test_engines_as_context_names_the_engines():
    engines = installation.Engines(
        threads_engine=mock.sentinel.threads,
        authorization_engine=mock.sentinel.authorization,
    )

    found = engines.as_context

    assert found == {
        "threads_engine": mock.sentinel.threads,
        "authorization_engine": mock.sentinel.authorization,
    }


@pytest.mark.asyncio
async def test_engines_dispose_engines_releases_both():
    threads_engine = mock.AsyncMock()
    authorization_engine = mock.AsyncMock()
    engines = installation.Engines(
        threads_engine=threads_engine,
        authorization_engine=authorization_engine,
    )

    await engines.dispose_engines()

    threads_engine.dispose.assert_awaited_once_with()
    authorization_engine.dispose.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_open_engines_migrates_an_in_memory_pair():
    # The migration has to land on the engines handed back, which is the
    # only thing that works for a database living inside one engine.
    the_installation = _memory_installation()

    async with installation.open_engines(
        the_installation=the_installation,
        multiple_writers=False,
        no_auth_mode=False,
    ) as found:
        for engine, metadata in (
            (found.threads_engine, agui_schema.metadata),
            (found.authorization_engine, authz_schema.metadata),
        ):
            async with engine.connect() as connection:
                tables = await connection.run_sync(
                    lambda sync: set(
                        sqlalchemy.inspect(sync).get_table_names()
                    )
                )
                revision = await connection.run_sync(
                    alembic_migrations.current_revision
                )
            assert set(metadata.tables) <= tables
            assert revision == alembic_migrations.head_revision()


@pytest.mark.asyncio
@pytest.mark.parametrize("w_multiple_writers", [False, True])
async def test_open_engines_honors_multiple_writers(w_multiple_writers):
    the_installation = _memory_installation()

    with mock.patch.object(
        alembic_migrations, "ensure_current_engine"
    ) as ensure_current_engine:
        async with installation.open_engines(
            the_installation=the_installation,
            multiple_writers=w_multiple_writers,
            no_auth_mode=False,
        ):
            pass

    assert [
        call.kwargs["sole_writer"]
        for call in ensure_current_engine.call_args_list
    ] == [not w_multiple_writers] * 2


def _policy_installation(policy):
    """An in-memory installation whose stanzas both carry ``policy``."""
    return installation.Installation(
        config_installation.InstallationConfig(
            id="open-engines-testcase",
            _thread_persistence_migration_policy=policy,
            _authorization_migration_policy=policy,
        )
    )


@pytest.mark.asyncio
async def test_open_engines_passes_the_policy():
    the_installation = _policy_installation("explicit")

    with mock.patch.object(
        alembic_migrations, "ensure_current_engine"
    ) as ensure_current_engine:
        async with installation.open_engines(
            the_installation=the_installation,
            multiple_writers=False,
            no_auth_mode=False,
        ):
            pass

    assert [
        call.kwargs["policy"] for call in ensure_current_engine.call_args_list
    ] == [config_installation.MigrationPolicy.EXPLICIT] * 2


@pytest.mark.asyncio
async def test_open_engines_refuses_under_a_policy():
    # The server does not migrate for a deployment which has handed its
    # schema to another role; it refuses, and says which tool does.
    the_installation = _policy_installation("explicit")

    with pytest.raises(alembic_migrations.ExplicitMigrationRequired):
        async with installation.open_engines(
            the_installation=the_installation,
            multiple_writers=False,
            no_auth_mode=False,
        ):
            pass  # pragma: NO COVER -- the refusal precedes the body


@pytest.mark.asyncio
@pytest.mark.parametrize("w_authz_ram", [False, True])
@pytest.mark.parametrize("w_no_auth_mode", [False, True])
@mock.patch("soliplex.installation.add_no_auth_user_as_admin")
async def test_open_engines_handles_no_auth_mode(
    anauaa,
    tmp_path,
    w_no_auth_mode,
    w_authz_ram,
):
    authz_disk_dburi = f"sqlite+aiosqlite:///{tmp_path}/authz.db"
    the_installation = _memory_installation()

    if not w_authz_ram:
        the_installation._config._authorization_async_dburi = authz_disk_dburi

    with mock.patch.object(alembic_migrations, "ensure_current_engine"):
        async with installation.open_engines(
            the_installation=the_installation,
            multiple_writers=False,
            no_auth_mode=w_no_auth_mode,
        ):
            pass

    if w_no_auth_mode and w_authz_ram:
        (anauaa_called,) = anauaa.call_args_list
        (conn,) = anauaa_called.args
        assert isinstance(conn, sqlalchemy.Connection)
        assert anauaa_called.kwargs == {}
    else:
        anauaa.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("w_refusal", [False, True])
async def test_open_engines_disposes_on_the_way_out(w_refusal):
    # However the block ends -- normally, or on a refused migration --
    # both engines are released.
    the_installation = _memory_installation()
    disposed = []
    real_dispose = installation.Engines.dispose_engines

    async def spy(self):
        # Record *and* release: a stub here would leak the engines into
        # the next test, where aiosqlite finalizes them on a closed loop.
        disposed.append(True)
        await real_dispose(self)

    refusal = mock.patch.object(
        alembic_migrations,
        "ensure_current_engine",
        side_effect=alembic_migrations.MigrationRequired(["agui"]),
    )

    with (
        mock.patch.object(installation.Engines, "dispose_engines", new=spy),
        contextlib.ExitStack() as stack,
    ):
        if w_refusal:
            stack.enter_context(refusal)
            stack.enter_context(
                pytest.raises(alembic_migrations.MigrationRequired)
            )
        async with installation.open_engines(
            the_installation=the_installation,
            multiple_writers=False,
            no_auth_mode=False,
        ):
            pass

    assert disposed == [True]


def _warning_message(message, category):
    return warnings.WarningMessage(
        message=category(message),
        category=category,
        filename="config.py",
        lineno=1,
    )


@pytest.mark.parametrize(
    "w_records, exp_args",
    [
        ([], []),
        (
            [
                _warning_message("old stanza", DeprecationWarning),
                _warning_message("odd value", UserWarning),
            ],
            [
                ("DeprecationWarning", "old stanza"),
                ("UserWarning", "odd value"),
            ],
        ),
    ],
)
def test__log_config_warnings(caplog, w_records, exp_args):
    the_installation = mock.create_autospec(installation.Installation)
    caplog.set_level(logging.WARNING, logger=loggers.SOLIPLEX_LOGGER_NAME)

    installation._log_config_warnings(the_installation, w_records)

    found = [
        record
        for record in caplog.records
        if record.name == loggers.SOLIPLEX_LOGGER_NAME
    ]
    assert [record.levelno for record in found] == [logging.WARNING] * len(
        exp_args
    )
    assert [record.msg for record in found] == [
        loggers.INSTALLATION_CONFIG_WARNING
    ] * len(exp_args)
    assert [record.args for record in found] == exp_args


@pytest.mark.asyncio
@pytest.mark.parametrize("w_max_age", [7200, "7200"])
@pytest.mark.parametrize(
    "w_ic_logging_config",
    [
        None,
        {"version": 1, "root": {"level": "DEBUG"}},
    ],
)
@pytest.mark.parametrize("w_log_config_file", [None, LOG_CONFIG_FILE])
@pytest.mark.parametrize(
    "w_no_auth_mode, exp_oidc_paths",
    [
        (None, ["oidc"]),
        (False, ["oidc"]),
        (True, []),
    ],
)
@pytest.mark.parametrize("w_multiple_writers", [None, False, True])
@mock.patch("soliplex.util.sweep_upload_staging_dirs")
@mock.patch("soliplex.alembic_migrations.ensure_current_engine")
@mock.patch("soliplex.loggers.ProcessLifetimeAuditLog")
@mock.patch("soliplex.installation._log_config_warnings")
@mock.patch("soliplex.installation.add_no_auth_user_as_admin")
@mock.patch("soliplex.installation.apply_logfire_configuration")
@mock.patch("soliplex.config.secrets.resolve_secrets")
@mock.patch("soliplex.mcp_server.setup_mcp_for_rooms")
@mock.patch("soliplex.config.routing.add_registered_routers")
@mock.patch("soliplex.config.installation.load_installation")
@mock.patch("logging.config.dictConfig")
async def test_lifespan(
    lcdc,
    load_installation,
    arr,
    smfr,
    srs,
    alc,
    anauaa,
    lcw,
    plal_klass,
    ensure_current_engine,
    sweep_upload_staging_dirs,
    mcp_apps,
    temp_dir,
    w_no_auth_mode,
    exp_oidc_paths,
    w_log_config_file,
    w_ic_logging_config,
    w_max_age,
    w_multiple_writers,
):
    INSTALLATION_PATH = "/path/to/installation"
    ASYNC_ENGINE_URL = config_installation.ASYNC_MEMORY_ENGINE_URL

    smfr.return_value = mcp_apps

    r_config = mock.create_autospec(config_rooms.RoomConfig)
    s_config = mock.create_autospec(
        config_secrets.SecretConfig,
        resolved=URL_SAFE_TOKEN_SECRET_KEY,
    )

    ic_environment = {
        "OLLAMA_BASE_URL": OLLAMA_BASE_URL,
        "MCP_TOKEN_MAX_AGE": w_max_age,
    }
    i_config = mock.create_autospec(
        config_installation.InstallationConfig,
        secrets=(),
        secrets_map={"URL_SAFE_TOKEN_SECRET": s_config},
        oidc_paths=["oidc"],
        room_configs={ROOM_ID: r_config},
        environment=ic_environment,
        get_environment=ic_environment.get,
        logging_config=w_ic_logging_config,
        thread_persistence_async_dburi=ASYNC_ENGINE_URL,
        authorization_async_dburi=ASYNC_ENGINE_URL,
        rooms_upload_path=temp_dir / "rooms",
        threads_upload_path=None,
        upload_staging_path=None,
    )
    i_config.reload_configurations.side_effect = lambda: warnings.warn(
        "old stanza", DeprecationWarning, stacklevel=1
    )
    load_installation.return_value = i_config
    app = mock.create_autospec(fastapi.FastAPI)

    kwargs = {
        "installation_path": INSTALLATION_PATH,
    }
    if w_no_auth_mode is not None:
        exp_no_auth_mode = kwargs["no_auth_mode"] = w_no_auth_mode
    else:
        exp_no_auth_mode = False

    if w_multiple_writers is not None:
        exp_sole_writer = not kwargs.setdefault(
            "multiple_writers", w_multiple_writers
        )
    else:
        exp_sole_writer = True

    if w_log_config_file is not None:
        w_log_config_file = temp_dir / w_log_config_file
        w_log_config_file.write_text("""\
version: 1

root:
    level: INFO
""")
        kwargs["log_config_file"] = str(w_log_config_file)

    found = [
        item
        async for item in installation.lifespan(
            app,
            **kwargs,
        )
    ]

    assert len(found) == 1

    the_installation = found[0]["the_installation"]
    assert isinstance(the_installation, installation.Installation)
    assert the_installation._config is i_config

    assert i_config.oidc_paths == exp_oidc_paths

    # Both databases are brought to head before anything is served, each
    # through the engine the context goes on to carry, and only a sole
    # writer is allowed to do it.
    assert [
        (call.args[1], call.kwargs["sole_writer"])
        for call in ensure_current_engine.call_args_list
    ] == [
        ("agui", exp_sole_writer),
        ("authz", exp_sole_writer),
    ]
    assert [call.args[0] for call in ensure_current_engine.call_args_list] == [
        found[0]["threads_engine"],
        found[0]["authorization_engine"],
    ]

    i_config.reload_configurations.assert_called_once_with()
    # The warning raised while loading is handed on for logging.
    ((lcw_installation, lcw_records),) = [
        call.args for call in lcw.call_args_list
    ]
    assert lcw_installation is the_installation
    assert [record.category for record in lcw_records] == [DeprecationWarning]
    i_config.resolve_environment.assert_called_once_with()
    i_config.resolve_app_routers.assert_called_once_with()

    arr.assert_called_once_with(app)

    load_installation.assert_called_once_with(INSTALLATION_PATH)

    threads_engine = found[0]["threads_engine"]
    assert isinstance(threads_engine, sqla_asyncio.AsyncEngine)
    assert threads_engine.dialect._json_serializer is util.serialize_sqla_json

    authorization_engine = found[0]["authorization_engine"]
    assert isinstance(authorization_engine, sqla_asyncio.AsyncEngine)
    assert threads_engine.dialect._json_serializer is util.serialize_sqla_json

    for f_call, (key, mcp_app) in zip(
        app.mount.call_args_list,
        mcp_apps.items(),
        strict=True,
    ):
        assert f_call.args == ("/mcp/" + key, mcp_app)

    if w_log_config_file is not None:
        lcdc.assert_called_once_with({"version": 1, "root": {"level": "INFO"}})
        exp_lc_disable = True
    elif w_ic_logging_config is not None:
        lcdc.assert_called_once_with(w_ic_logging_config)
        exp_lc_disable = True
    else:
        lcdc.assert_not_called()
        exp_lc_disable = False

    if exp_no_auth_mode:
        (anauaa_called,) = anauaa.call_args_list
        (conn,) = anauaa_called.args
        assert isinstance(conn, sqlalchemy.Connection)
        assert anauaa_called.kwargs == {}
    else:
        anauaa.assert_not_called()

    alc.assert_called_once_with(app, the_installation, exp_lc_disable)
    srs.assert_called_once_with(the_installation._config.secrets)
    smfr.assert_called_once_with(
        available_rooms={ROOM_ID: r_config},
        auth_disabled=True,
        url_safe_token_secret=URL_SAFE_TOKEN_SECRET_KEY,
        max_token_age_secs=7200,
    )

    # Stale staged uploads are swept once, at startup.
    sweep_upload_staging_dirs.assert_called_once_with(
        [temp_dir / "rooms" / util.UPLOAD_STAGING_DIRNAME],
    )

    plal_klass.assert_called_once_with()
    plal = plal_klass.return_value
    plal.server_starting.assert_called_once_with()
    plal.server_started.assert_called_once_with()
    plal.server_stopping.assert_called_once_with()


@pytest.mark.asyncio
async def test_create_async_engine_sqlite_file(tmp_path):
    db_path = tmp_path / "test.db"
    url = f"sqlite+aiosqlite:///{db_path}"

    engine = installation._create_async_engine(url)

    try:
        # WAL mode is set on the database file

        db = sqlite3.connect(str(db_path))
        try:
            with db as conn:
                (mode,) = conn.execute("PRAGMA journal_mode").fetchone()
            assert mode == "wal"

        finally:
            db.close()

        # Engine works and the event listener fires
        async with engine.begin() as conn:
            rows = await conn.exec_driver_sql("PRAGMA synchronous")
            (sync,) = rows.fetchone()
            # NORMAL = 1
            assert sync == 1

            # Test https://github.com/soliplex/soliplex/issues/950
            rows = await conn.exec_driver_sql("PRAGMA foreign_keys")
            (fkeys,) = rows.fetchone()
            assert fkeys == 1

    finally:
        await engine.dispose()


def test_create_async_engine_non_sqlite():
    url = "postgresql+asyncpg://localhost/testdb"

    with mock.patch.object(sqla_asyncio, "create_async_engine") as cae:
        engine = installation._create_async_engine(url, pool_pre_ping=True)

    assert engine is cae.return_value
    cae.assert_called_once_with(
        url,
        connect_args={},
        pool_pre_ping=True,
    )


@pytest.mark.asyncio
async def test_create_async_engine_memory():
    url = "sqlite+aiosqlite:///:memory:"
    engine = installation._create_async_engine(url)
    try:
        # In-memory databases should not use NullPool
        assert not isinstance(engine.pool, sqla_pool.NullPool)

        # Engine works and the event listener fires
        async with engine.begin() as conn:
            # Test https://github.com/soliplex/soliplex/issues/950
            rows = await conn.exec_driver_sql("PRAGMA foreign_keys")
            (fkeys,) = rows.fetchone()
            assert fkeys == 1
    finally:
        await engine.dispose()
