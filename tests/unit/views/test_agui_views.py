import asyncio
import base64
import contextlib
import datetime
import functools
import uuid
from unittest import mock

import _test_features as agui_features
import fastapi
import pytest
from ag_ui import core as agui_core
from sqlalchemy import exc as sqla_exc

from soliplex import agui
from soliplex import authz
from soliplex import installation
from soliplex import loggers
from soliplex import models
from soliplex.config import agui as config_agui
from soliplex.config import rooms as config_rooms
from soliplex.config import sse_delivery as config_sse_delivery
from soliplex.views import agui as agui_views
from soliplex.views import streaming as streaming_views

FRS = agui.FeedbackReviewStatus

NOW = datetime.datetime.now(datetime.UTC)
USER_NAME = "phreddy"
GIVEN_NAME = "Phred"
FAMILY_NAME = "Phlyntstone"
EMAIL = "phreddy@example.com"

THE_USER_CLAIMS = {"preferred_username": USER_NAME, "email": EMAIL}


class _TestLabel(agui.Label):
    """A stand-in label.

    A plain instance rather than a mock: 'name' is reserved in 'Mock's
    constructor -- it names the mock instead of setting an attribute --
    so an autospec'd label has no readable name at all.
    """

    def __init__(self, label_id=1, label_name="Urgent", color="#123456"):
        self.id_ = label_id
        self.name = label_name
        self.name_key = label_name.lower()
        self.color = color


TEST_LABEL = _TestLabel()

AUTH_USER = {
    "preferred_username": USER_NAME,
    "given_name": GIVEN_NAME,
    "family_name": FAMILY_NAME,
    "email": EMAIL,
}

UNKNOWN_USER = {
    "preferred_username": "<unknown>",
    "given_name": "<unknown>",
    "family_name": "<unknown>",
    "email": "<unknown>",
}

TEST_ROOM_ID = "test-room"
OTHER_ROOM_ID = "other-room"

TEST_THREAD_ID_UUID = uuid.uuid4()
TEST_THREAD_ID_STR = str(TEST_THREAD_ID_UUID)
TEST_THREAD_NAME = "Test thread #123"
TEST_THREAD_DESC = "Test thread description"

TEST_PARENT_RUN_ID_UUID = uuid.uuid4()
TEST_PARENT_RUN_ID_STR = str(TEST_PARENT_RUN_ID_UUID)

TEST_RUN_ID_UUID = uuid.uuid4()
TEST_RUN_ID_STR = str(TEST_RUN_ID_UUID)
TEST_RUN_LABEL = "My test run #456"
TEST_RUN_FEEDBACK = "test-feedback"
TEST_RUN_FEEDBACK_REASON = "Just because"

REVIEWED_NOTE = "test feedback reviewed note"
RESOLVED_NOTE = "test feedback resolved note"

EMPTY_FEATURE_NAME = "test-empty-feature"
EMPTY_FEATURE = config_agui.AGUI_Feature(
    name=EMPTY_FEATURE_NAME,
    model_klass=agui_features.EmptyFeatureModel,
    source=config_agui.AGUI_FeatureSource.SERVER,
)

EMPTY_RUN_INPUT = agui_core.RunAgentInput(
    thread_id=TEST_THREAD_ID_STR,
    run_id=TEST_RUN_ID_STR,
    state=None,
    messages=(),
    tools=(),
    context=(),
    forwarded_props=None,
)

AGUI_EVENTS = [
    agui_core.RunStartedEvent(
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    ),
    agui_core.RunFinishedEvent(
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    ),
]


@pytest.fixture
def test_thread():
    a_thread = mock.create_autospec(
        agui.Thread,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        thread_metadata=None,
        created=NOW,
        awaitable_attrs=mock.AsyncMock(),
        instance=True,
    )
    # Handlers that render a single thread read its labels off the
    # instance; the bare 'AsyncMock' would hand back a mock that is not
    # a list.
    a_thread.awaitable_attrs.labels = _AwaitableValue([])
    return a_thread


def _make_thread_metadata(
    name=TEST_THREAD_NAME,
    description=None,
):
    class TestMetadata(agui.ThreadMetadata):
        def __init__(self):
            self.name = name
            self.description = description

    return TestMetadata()


@pytest.fixture
def test_run():
    return mock.create_autospec(
        agui.Run,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
        parent_run_id=None,
        run_metadata=None,
        created=NOW,
        finished=None,
        awaitable_attrs=mock.AsyncMock(),
        instance=True,
    )


@pytest.fixture
def test_run_metadata():
    return mock.create_autospec(
        agui.RunMetadata,
        label=TEST_RUN_LABEL,
    )


@pytest.fixture
def test_run_feedback():
    return mock.create_autospec(
        agui.RunFeedback,
        feedback=TEST_RUN_FEEDBACK,
        reason=TEST_RUN_FEEDBACK_REASON,
    )


@pytest.fixture
def run_input():
    return agui_core.RunAgentInput(
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
        state={},
        messages=[],
        tools=[],
        context=[],
        forwarded_props=None,
    )


class _AwaitableValue:
    """An 'awaitable_attrs' entry that need not be awaited exactly once.

    '_awaitable' builds its coroutine eagerly, so a fixture that sets one
    for every test leaves it un-awaited -- and warned about -- in each
    test that never renders a thread. This builds the coroutine at await
    time instead, so it is free to be awaited never, once, or twice.
    """

    def __init__(self, value):
        self._value = value

    def __await__(self):
        async def getter():
            return self._value

        return getter().__await__()


def _awaitable(name, value):
    async def getter():
        return value

    getter_co = getter()
    getter_co.__qualname__ = f"_awaitable.locals.getter_{name}"
    return getter_co


no_error = contextlib.nullcontext

UNKNOWN_THREAD = agui.UnknownThread(USER_NAME, TEST_THREAD_ID_STR)
THREAD_ROOM_MISMATCH = agui.ThreadRoomMismatch(
    OTHER_ROOM_ID,
    TEST_ROOM_ID,
)
UNKNOWN_PARENT_RUN = agui.MissingParentRun(TEST_PARENT_RUN_ID_STR)
UNKNOWN_RUN = agui.UnknownRun(TEST_RUN_ID_STR)
ALREADY_STARTED = agui.RunAlreadyStarted(
    USER_NAME,
    TEST_THREAD_ID_STR,
    TEST_RUN_ID_STR,
)


def raises_httpexc(*, match, code) -> pytest.raises:
    def _check(exc):
        return exc.status_code == code

    return pytest.raises(fastapi.HTTPException, match=match, check=_check)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_miss, expectation",
    [
        (False, no_error(USER_NAME)),
        (True, raises_httpexc(code=404, match="No such room")),
    ],
)
async def test__check_user_in_room(w_miss, expectation):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    if w_miss:
        the_installation.get_room_config.side_effect = KeyError("testing")

    with expectation as expected_username:
        room_config = await agui_views._check_user_in_room(
            room_id=TEST_ROOM_ID,
            the_installation=the_installation,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if isinstance(expected_username, str):
        assert room_config is the_installation.get_room_config.return_value

    the_installation.get_room_config.assert_awaited_once_with(
        room_id=TEST_ROOM_ID,
        user=THE_USER_CLAIMS,
        the_room_authz=the_room_authz,
        the_logger=the_logger,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_miss, expectation",
    [
        (False, no_error(USER_NAME)),
        (True, raises_httpexc(code=404, match="No such room")),
    ],
)
async def test__check_user_room_agent(w_miss, expectation):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    if w_miss:
        the_installation.get_agent_for_room.side_effect = KeyError("testing")

    with expectation as expected:
        found = await agui_views._check_user_room_agent(
            room_id=TEST_ROOM_ID,
            the_installation=the_installation,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if isinstance(expected, str):
        user_profile, agent = found
        assert agent is the_installation.get_agent_for_room.return_value
        assert user_profile.preferred_username == expected

    the_installation.get_agent_for_room.assert_awaited_once_with(
        room_id=TEST_ROOM_ID,
        user=THE_USER_CLAIMS,
        the_room_authz=the_room_authz,
        the_logger=the_logger,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_miss, expectation",
    [
        (None, no_error(USER_NAME)),
        ("room", raises_httpexc(code=404, match="No such room")),
        ("thread", raises_httpexc(code=404, match="No such thread")),
        ("mismatch", raises_httpexc(code=404, match="No such thread")),
    ],
)
@mock.patch("soliplex.views.agui._check_user_in_room")
async def test__check_thread_ownership_wo_run(
    cuir,
    the_threads,
    w_miss,
    expectation,
):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    if w_miss == "room":
        cuir.side_effect = fastapi.HTTPException(
            status_code=404,
            detail=f"No such room: {TEST_ROOM_ID}",
        )
    elif w_miss == "thread":
        the_threads.get_thread.side_effect = agui.UnknownThread(
            USER_NAME,
            TEST_THREAD_ID_STR,
        )
    elif w_miss == "mismatch":
        the_threads.get_thread.side_effect = agui.ThreadRoomMismatch(
            TEST_ROOM_ID,
            "other-room_id",
        )

    with expectation as expected:
        found = await agui_views._check_thread_ownership(
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_STR,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if isinstance(expected, str):
        assert found is cuir.return_value

    cuir.assert_awaited_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )
    if w_miss != "room":
        the_threads.get_thread.assert_awaited_once_with(
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_STR,
        )
    else:
        the_threads.get_thread.assert_not_awaited()

    the_threads.get_run.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_miss, expectation",
    [
        (None, no_error(USER_NAME)),
        ("room", raises_httpexc(code=404, match="No such room")),
        ("thread", raises_httpexc(code=404, match="No such thread")),
        ("run", raises_httpexc(code=404, match="No such run")),
    ],
)
@mock.patch("soliplex.views.agui._check_user_in_room")
async def test__check_thread_ownership_w_run(
    cuir,
    the_threads,
    w_miss,
    expectation,
):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    if w_miss == "room":
        cuir.side_effect = fastapi.HTTPException(
            status_code=404,
            detail=f"No such room: {TEST_ROOM_ID}",
        )
    elif w_miss == "thread":
        the_threads.get_thread.side_effect = agui.UnknownThread(
            USER_NAME,
            TEST_THREAD_ID_STR,
        )
    elif w_miss == "run":
        the_threads.get_run.side_effect = agui.UnknownRun(
            TEST_THREAD_ID_STR,
        )

    with expectation as expected:
        found = await agui_views._check_thread_ownership(
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_STR,
            run_id=TEST_RUN_ID_STR,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if isinstance(expected, str):
        assert found is cuir.return_value

    cuir.assert_awaited_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )
    if w_miss != "room":
        the_threads.get_thread.assert_awaited_once_with(
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_STR,
        )
    else:
        the_threads.get_thread.assert_not_awaited()

    if w_miss not in ("room", "thread"):
        the_threads.get_run.assert_awaited_once_with(
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_STR,
            run_id=TEST_RUN_ID_STR,
        )
    else:
        the_threads.get_run.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("w_thread_meta", [False, True])
@mock.patch("soliplex.views.agui._check_user_in_room")
async def test_get_room_agui_only(
    cuir,
    the_threads,
    test_thread,
    w_thread_meta,
):
    room_config = mock.create_autospec(config_rooms.RoomConfig)
    cuir.return_value = room_config

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    if w_thread_meta:
        thread_meta = test_thread.thread_metadata = _make_thread_metadata()
        test_thread.awaitable_attrs.thread_metadata = _awaitable(
            "thread_metadata",
            thread_meta,
        )
    else:
        test_thread.thread_meta = None
        test_thread.awaitable_attrs.thread_metadata = _awaitable(
            "thread_metadata", None
        )

    the_threads.list_user_threads.return_value = [test_thread]
    the_threads.get_threads_last_activity.return_value = {
        TEST_THREAD_ID_STR: NOW,
    }

    found = await agui_views.get_room_agui(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_threads=the_threads,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    (m_thread,) = found.threads

    assert m_thread.room_id == TEST_ROOM_ID
    assert m_thread.thread_id == TEST_THREAD_ID_UUID
    assert m_thread.runs is None
    assert m_thread.last_activity == NOW

    if w_thread_meta:
        assert m_thread.metadata.name == TEST_THREAD_NAME
    else:
        assert m_thread.metadata is None

    the_threads.list_user_threads.assert_called_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
    )
    the_threads.get_threads_last_activity.assert_called_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
    )

    cuir.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    the_logger.debug.assert_called_once_with(loggers.AGUI_GET_ROOM)


# A measured run, as the stored row holds it: the tuple slots are the
# 'RunUsageStats' fields in order.
MEASURED_USAGE_STATS = (1, 2, 3, 4, 5, "gpt-4o-2024-11-20", 6)


def _run_usage(values):
    """A stored usage row yielding 'values', or None for an unmeasured run.

    'AGUI_Run.from_run' feeds 'as_tuple()' straight into the pydantic
    model, so it has to yield real values, not child mocks.
    """
    if values is None:
        return None

    usage = mock.create_autospec(
        agui.RunUsage,
        input_tokens=values[0],
        output_tokens=values[1],
        requests=values[2],
        tool_calls=values[3],
        final_input_tokens=values[4],
        resolved_model_name=values[5],
        final_output_tokens=values[6],
    )
    usage.as_tuple.return_value = agui.RunUsageStats(*values)
    return usage


@pytest.mark.anyio
@pytest.mark.parametrize(
    "tsgt_side_effect, expectation",
    [
        (None, no_error(None)),
        (UNKNOWN_THREAD, raises_httpexc(code=404, match="Unknown thread")),
        (THREAD_ROOM_MISMATCH, raises_httpexc(code=400, match="Thread room")),
    ],
)
@pytest.mark.parametrize(
    "w_usage",
    [None, MEASURED_USAGE_STATS],
)
@pytest.mark.parametrize("w_parent", [False, True])
@pytest.mark.parametrize("w_run_meta", [False, True])
@pytest.mark.parametrize("w_thread_meta", [False, True])
@mock.patch("soliplex.views.agui._check_user_in_room")
async def test_get_room_agui_thread_id_only(
    cuir,
    the_threads,
    test_thread,
    test_run,
    test_run_metadata,
    run_input,
    w_thread_meta,
    w_run_meta,
    w_parent,
    w_usage,
    tsgt_side_effect,
    expectation,
):
    room_config = mock.create_autospec(config_rooms.RoomConfig)
    cuir.return_value = room_config

    test_thread.list_runs.return_value = [test_run]

    if w_thread_meta:
        thread_meta = test_thread.thread_metadata = _make_thread_metadata()
        test_thread.awaitable_attrs.thread_metadata = _awaitable(
            "thread_metadata",
            thread_meta,
        )
    else:
        test_thread.thread_meta = None
        test_thread.awaitable_attrs.thread_metadata = _awaitable(
            "thread_metadata", None
        )

    test_run.awaitable_attrs.thread = _awaitable(
        "thread",
        test_thread,
    )

    run_agent_input = mock.Mock(spec_set=["to_agui_model"])
    run_agent_input.to_agui_model.return_value = run_input
    test_run.awaitable_attrs.run_agent_input = _awaitable(
        "run_agent_input",
        run_agent_input,
    )

    if w_run_meta:
        test_run.run_metadata = test_run_metadata
        test_run.awaitable_attrs.run_metadata = _awaitable(
            "run_metadata",
            test_run_metadata,
        )
    else:
        test_run.run_metadata = None
        test_run.awaitable_attrs.run_metadata = _awaitable(
            "run_metadata",
            None,
        )

    if w_parent:
        test_run.parent_run_id = TEST_PARENT_RUN_ID_STR
    else:
        test_run.parent_run_id = None

    # Each listed run carries its usage, so a client opening a thread
    # can show the latest measured context without a second request.
    test_run.awaitable_attrs.run_usage = _awaitable(
        "run_usage", _run_usage(w_usage)
    )

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    if tsgt_side_effect is not None:
        the_threads.get_thread.side_effect = tsgt_side_effect
    else:
        the_threads.get_thread.return_value = test_thread

    with expectation as expected:
        found = await agui_views.get_room_agui_thread_id(
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_UUID,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if expected is None:
        assert found.room_id == TEST_ROOM_ID
        assert found.thread_id == TEST_THREAD_ID_UUID

        exp_model_run = models.AGUI_Run.from_run(
            a_run=test_run,
            a_run_input=run_input,
            a_run_meta=test_run.run_metadata,
            a_run_events=None,
            a_run_usage=(
                agui.RunUsageStats(*w_usage) if w_usage is not None else None
            ),
        )
        assert found.runs == {TEST_RUN_ID_UUID: exp_model_run}

        if w_usage is not None:
            usage = found.runs[TEST_RUN_ID_UUID].usage
            assert usage.final_input_tokens == 5
            assert usage.final_output_tokens == 6
        else:
            assert found.runs[TEST_RUN_ID_UUID].usage is None

        if w_thread_meta:
            assert found.metadata.name == TEST_THREAD_NAME
        else:
            assert found.metadata is None

    else:  # silence resource warnings
        await test_thread.awaitable_attrs.thread_metadata
        await test_run.awaitable_attrs.thread
        await test_run.awaitable_attrs.run_agent_input
        await test_run.awaitable_attrs.run_metadata
        await test_run.awaitable_attrs.run_usage

    the_threads.get_thread.assert_called_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
    )
    cuir.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    the_logger.debug.assert_called_once_with(loggers.AGUI_GET_ROOM_THREAD)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "tsgr_side_effect, expectation",
    [
        (None, no_error(None)),
        (UNKNOWN_THREAD, raises_httpexc(code=404, match="Unknown thread")),
        (THREAD_ROOM_MISMATCH, raises_httpexc(code=400, match="Thread room")),
        (UNKNOWN_RUN, raises_httpexc(code=404, match="Unknown run")),
    ],
)
@pytest.mark.parametrize(
    "w_usage",
    [None, MEASURED_USAGE_STATS],
)
@pytest.mark.parametrize("w_events", [[], AGUI_EVENTS])
@pytest.mark.parametrize("w_parent", [False, True])
@pytest.mark.parametrize("w_run_meta", [False, True])
@mock.patch("soliplex.views.agui._check_user_in_room")
async def test_get_room_agui_thread_id_run_id(
    cuir,
    the_threads,
    test_thread,
    test_run,
    test_run_metadata,
    run_input,
    w_run_meta,
    w_parent,
    w_events,
    w_usage,
    tsgr_side_effect,
    expectation,
):
    room_config = mock.create_autospec(config_rooms.RoomConfig)
    cuir.return_value = room_config

    test_run.list_events.return_value = w_events

    run_agent_input = mock.Mock(spec_set=["to_agui_model"])
    run_agent_input.to_agui_model.return_value = run_input
    test_run.awaitable_attrs.run_agent_input = _awaitable(
        "run_agent_input",
        run_agent_input,
    )

    if w_run_meta:
        test_run.run_metadata = test_run_metadata
        test_run.awaitable_attrs.run_metadata = _awaitable(
            "run_metadata",
            test_run_metadata,
        )
    else:
        test_run.run_metadata = None
        test_run.awaitable_attrs.run_metadata = _awaitable(
            "run_metadata",
            None,
        )

    if w_parent:
        test_run.parent_run_id = TEST_PARENT_RUN_ID_STR
    else:
        test_run.parent_run_id = None

    test_run.awaitable_attrs.run_usage = _awaitable(
        "run_usage", _run_usage(w_usage)
    )

    test_run.awaitable_attrs.thread = _awaitable(
        "thread",
        test_thread,
    )

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    if tsgr_side_effect is not None:
        the_threads.get_run.side_effect = tsgr_side_effect
    else:
        the_threads.get_run.return_value = test_run

    with expectation as expected:
        found = await agui_views.get_room_agui_thread_id_run_id(
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_UUID,
            run_id=TEST_RUN_ID_UUID,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if expected is None:
        assert found.thread_id == TEST_THREAD_ID_UUID
        assert found.run_id == TEST_RUN_ID_UUID

        assert found.events == w_events

        if w_parent:
            assert found.parent_run_id == TEST_PARENT_RUN_ID_UUID
        else:
            assert found.parent_run_id is None

        if w_run_meta:
            assert found.metadata.label == TEST_RUN_LABEL
        else:
            assert found.metadata is None

    else:  # silence resource warnings
        await test_run.awaitable_attrs.run_agent_input
        await test_run.awaitable_attrs.run_metadata
        await test_run.awaitable_attrs.run_usage
        await test_run.awaitable_attrs.thread

    the_threads.get_run.assert_called_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )
    cuir.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    the_logger.debug.assert_called_once_with(loggers.AGUI_GET_ROOM_THREAD_RUN)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_agui_feature_names",
    [
        [],
        [EMPTY_FEATURE_NAME],
    ],
)
@pytest.mark.parametrize(
    "w_thread_meta",
    [
        {},
        {"name": "NAME"},
        {"name": "NAME", "description": "DESCRIPTION"},
    ],
)
@mock.patch("soliplex.views.agui._check_user_in_room")
async def test_post_room_agui_only(
    cuir,
    patched_agui_features,
    the_threads,
    test_thread,
    test_run,
    w_thread_meta,
    w_agui_feature_names,
):
    room_config = mock.create_autospec(config_rooms.RoomConfig)
    room_config.agui_feature_names = w_agui_feature_names
    cuir.return_value = room_config

    exp_inital_state_keys = set(w_agui_feature_names)

    test_thread.list_runs.return_value = [test_run]

    if w_thread_meta:
        thread_meta = _make_thread_metadata(**w_thread_meta)
        test_thread.thread_metadata = thread_meta
        test_thread.awaitable_attrs.thread_metadata = _awaitable(
            "thread_metadata",
            thread_meta,
        )
        exp_meta = {"description": None} | w_thread_meta
        ntr = {"metadata": w_thread_meta}
        new_thread_request = models.AGUI_NewThreadRequest.model_validate(ntr)
    else:
        test_thread.thread_metadata = None
        test_thread.awaitable_attrs.thread_metadata = _awaitable(
            "thread_metadata",
            None,
        )
        exp_meta = None
        new_thread_request = models.AGUI_NewThreadRequest()

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    the_threads.new_thread.return_value = test_thread
    test_thread.list_runs.return_value = [test_run]

    test_run.parent_run_id = None

    test_run.run_metadata = None
    test_run.awaitable_attrs.run_metadata = _awaitable("run_metadata", None)

    test_run.awaitable_attrs.thread = _awaitable(
        "thread",
        test_thread,
    )

    patched_agui_features[EMPTY_FEATURE_NAME] = EMPTY_FEATURE

    found = await agui_views.post_room_agui(
        room_id=TEST_ROOM_ID,
        new_thread_request=new_thread_request,
        the_installation=the_installation,
        the_threads=the_threads,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    assert found.room_id == TEST_ROOM_ID
    assert found.thread_id == TEST_THREAD_ID_UUID
    assert found.metadata == new_thread_request.metadata

    (m_run,) = found.runs.values()
    assert m_run.thread_id == TEST_THREAD_ID_UUID
    assert m_run.run_id == TEST_RUN_ID_UUID
    assert m_run.parent_run_id is None

    m_run_state = m_run.run_input.state
    assert set(m_run_state) == exp_inital_state_keys

    for state_key in exp_inital_state_keys:
        exp_klass = patched_agui_features[state_key].model_klass
        exp_inst = exp_klass()
        assert m_run_state[state_key] == exp_inst.model_dump(mode="python")

    the_threads.new_thread.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        user_name=USER_NAME,
        email=EMAIL,
        thread_metadata=exp_meta,
        initial_run=True,
    )

    cuir.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    the_logger.debug.assert_called_once_with(loggers.AGUI_POST_ROOM)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_parent_id, missing_parent, expectation",
    [
        (None, False, no_error()),
        (TEST_PARENT_RUN_ID_UUID, False, no_error()),
        (
            TEST_PARENT_RUN_ID_UUID,
            True,
            raises_httpexc(code=400, match="Unknown parent run"),
        ),
    ],
)
@pytest.mark.parametrize("w_run_meta", [False, True])
@mock.patch("soliplex.views.agui._check_user_in_room")
async def test_post_room_agui_thread_id_only(
    cuir,
    the_threads,
    test_run,
    test_run_metadata,
    run_input,
    w_run_meta,
    w_parent_id,
    missing_parent,
    expectation,
):
    room_config = mock.create_autospec(config_rooms.RoomConfig)
    cuir.return_value = room_config

    nrr = {}

    if w_parent_id:
        nrr = {"parent_run_id": w_parent_id}

    if missing_parent:
        the_threads.new_run.side_effect = UNKNOWN_PARENT_RUN
    else:
        the_threads.new_run.return_value = test_run

        test_run.awaitable_attrs.run_id = _awaitable("run_id", TEST_RUN_ID_STR)
        test_run.awaitable_attrs.created = _awaitable("created", NOW)

        if w_run_meta:
            run_meta_kw = nrr["metadata"] = {"label": TEST_RUN_LABEL}
            test_run.run_metadata = test_run_metadata
            test_run.awaitable_attrs.run_metadata = _awaitable(
                "run_metadata",
                test_run_metadata,
            )
        else:
            run_meta_kw = test_run.run_metadata = None
            test_run.awaitable_attrs.run_metadata = _awaitable(
                "run_metadata",
                None,
            )

        test_run.run_input = run_input
        run_agent_input = mock.Mock(spec_set=["to_agui_model"])
        run_agent_input.to_agui_model.return_value = run_input
        test_run.awaitable_attrs.run_agent_input = _awaitable(
            "run_agent_input",
            run_agent_input,
        )

    test_run.list_events.return_value = []

    new_run_request = models.AGUI_NewRunRequest.model_validate(nrr)

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    with expectation as expected:
        found = await agui_views.post_room_agui_thread_id(
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_UUID,
            new_run_request=new_run_request,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if expected is None:
        assert found.thread_id == TEST_THREAD_ID_UUID

        if w_run_meta:
            assert found.metadata == models.AGUI_RunMetadata.from_run_meta(
                test_run_metadata,
            )
        else:
            assert found.metadata is None

        assert found.parent_run_id == w_parent_id

        the_threads.new_run.assert_called_once_with(
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_STR,
            run_metadata=run_meta_kw,
            # Persistence compares run IDs as strings.
            parent_run_id=str(w_parent_id) if w_parent_id else None,
        )

    cuir.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    the_logger.debug.assert_called_once_with(loggers.AGUI_POST_ROOM_THREAD)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "tsutm_side_effect, expectation",
    [
        (None, no_error(205)),
        (UNKNOWN_THREAD, raises_httpexc(code=404, match="Unknown thread")),
        (THREAD_ROOM_MISMATCH, raises_httpexc(code=400, match="Thread room")),
    ],
)
@pytest.mark.parametrize(
    "w_meta",
    [
        None,
        {"name": TEST_THREAD_NAME},
        {"name": TEST_THREAD_NAME, "description": TEST_THREAD_DESC},
    ],
)
@mock.patch("soliplex.views.agui._check_user_in_room")
async def test_post_room_agui_thread_id_meta(
    cuir,
    the_threads,
    w_meta,
    tsutm_side_effect,
    expectation,
):
    room_config = mock.create_autospec(config_rooms.RoomConfig)
    cuir.return_value = room_config

    if w_meta is not None:
        exp_t_meta = w_meta
        r_meta = models.AGUI_ThreadMetadata.model_validate(w_meta)
    else:
        exp_t_meta = None
        r_meta = models.AGUI_ThreadMetadata()

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    the_threads.update_thread_metadata.side_effect = tsutm_side_effect

    with expectation as expected:
        found = await agui_views.post_room_agui_thread_id_meta(
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_UUID,
            new_metadata=r_meta,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if isinstance(expected, int):
        assert isinstance(found, fastapi.Response)
        assert found.status_code == expected

    the_threads.update_thread_metadata.assert_called_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        thread_metadata=exp_t_meta,
    )
    cuir.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )
    the_logger.debug.assert_called_once_with(
        loggers.AGUI_POST_ROOM_THREAD_META,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "tsdr_side_effect, expectation",
    [
        (None, no_error((204, b""))),
        (UNKNOWN_THREAD, raises_httpexc(code=404, match="Unknown thread")),
        (THREAD_ROOM_MISMATCH, raises_httpexc(code=400, match="Thread room")),
    ],
)
@mock.patch("soliplex.views.agui._check_user_in_room")
async def test_delete_room_agui_thread_id(
    cuir,
    the_threads,
    test_thread,
    tsdr_side_effect,
    expectation,
):
    room_config = mock.create_autospec(config_rooms.RoomConfig)
    cuir.return_value = room_config

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    the_threads.delete_thread.side_effect = tsdr_side_effect

    with expectation as expected:
        found = await agui_views.delete_room_agui_thread_id(
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_UUID,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if isinstance(expected, tuple):
        assert isinstance(found, fastapi.Response)
        exp_code, exp_body = expected
        assert found.status_code == exp_code
        assert found.body == exp_body

    the_threads.delete_thread.assert_called_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
    )
    cuir.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )
    the_logger.debug.assert_called_once_with(loggers.AGUI_DELETE_ROOM_THREAD)


@pytest.mark.asyncio
@mock.patch("soliplex.agui.persistence.ThreadStorage")
async def test_save_thread_run_events(t_storage, fake_async_session):
    w_session = fake_async_session.session
    the_threads = t_storage.return_value
    the_threads.save_run_events = mock.AsyncMock(spec_set=())
    sqla_engine = object()
    event_list = [object()]

    with mock.patch(
        "soliplex.views.agui.sqla_asyncio.AsyncSession",
        new=fake_async_session.cls,
    ):
        await agui_views.save_thread_run_events(
            sqla_engine=sqla_engine,
            event_list=event_list,
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_STR,
            run_id=TEST_RUN_ID_STR,
        )

    the_threads.save_run_events.assert_called_once_with(
        events=event_list,
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )

    t_storage.assert_called_once_with(w_session)

    fake_async_session.cls.assert_called_once_with(bind=sqla_engine)


@pytest.mark.parametrize(
    "header, expected",
    [
        (None, None),
        ("", None),
        ("malformed", None),
        ("run-1:abc", None),
        ("run-1:0", ("run-1", 0)),
        ("run-1:42", ("run-1", 42)),
        (
            "a1b2c3d4-e5f6-7890-abcd-ef1234567890:99",
            ("a1b2c3d4-e5f6-7890-abcd-ef1234567890", 99),
        ),
    ],
)
def test_parse_last_event_id(header, expected):
    assert agui_views.parse_last_event_id(header) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sse_side_effect, expected",
    [
        (None, True),
        (sqla_exc.SQLAlchemyError("db write failed"), False),
    ],
)
@mock.patch("soliplex.agui.persistence.save_single_event")
@mock.patch("soliplex.views.agui.logfire")
async def test__save_event(logfire, sse, sse_side_effect, expected):
    sse.side_effect = sse_side_effect
    sqla_engine = object()
    event = agui_core.events.RawEvent(event="test")

    found = await agui_views._save_event(
        sqla_engine,
        event,
        3,
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )

    assert found is expected
    sse.assert_awaited_once_with(
        sqla_engine,
        event=event,
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )
    if expected:
        logfire.error.assert_not_called()
    else:
        logfire.error.assert_called_once_with(
            "Error saving event {event_index}: {error_message}",
            event_index=3,
            error_message="db write failed",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("w_event_count", [0, 1, 10])
@pytest.mark.parametrize("w_finished_error", [None, "finished", "error"])
@pytest.mark.parametrize("w_label_config", [False, True])
@pytest.mark.parametrize("w_title_config", [False, True])
@mock.patch("soliplex.views.agui.labels.maybe_apply_labels")
@mock.patch("soliplex.views.agui.titles.maybe_generate_title")
@mock.patch("soliplex.agui.persistence.index_run_text")
@mock.patch("soliplex.agui.persistence.finish_run")
@mock.patch("soliplex.agui.persistence.save_single_event")
@mock.patch("soliplex.views.agui.logfire")
async def test_drive_llm_stream(
    logfire,
    sse,
    fr,
    irt,
    maybe_gen_title,
    maybe_apply_labels,
    w_title_config,
    w_label_config,
    w_finished_error,
    w_event_count,
):
    sqla_engine = mock.AsyncMock(spec_set=())
    event_queue = asyncio.Queue()
    title_agent_config = mock.MagicMock() if w_title_config else None
    label_agent_config = mock.MagicMock() if w_label_config else None
    messages = [mock.MagicMock()]
    finished_event = agui_core.events.RunFinishedEvent(
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )
    error_event = agui_core.events.RunErrorEvent(message="test error")
    queued_at_save = []

    async def _record_save(*args, event, **kwargs):
        queued_at_save.append(event_queue.qsize())

    sse.side_effect = _record_save

    async def event_iter():
        for i_event in range(w_event_count):
            yield agui_core.events.RawEvent(event=i_event)

        if w_finished_error == "finished":
            yield finished_event

        elif w_finished_error == "error":
            yield error_event

    expected = [event async for event in event_iter()]

    await agui_views.drive_llm_stream(
        event_iter(),
        sqla_engine=sqla_engine,
        event_queue=event_queue,
        title_agent_config=title_agent_config,
        messages=messages,
        label_agent_config=label_agent_config,
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )

    logfire.span.assert_called_once_with(
        "AG-UI event stream: {room_id}/{thread_id}/{run_id}",
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )
    found = [event_queue.get_nowait() for _ in range(event_queue.qsize())]
    assert found == expected + [None]  # sentinel
    assert sse.call_args_list == [
        mock.call(
            sqla_engine,
            event=exp_event,
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_STR,
            run_id=TEST_RUN_ID_STR,
        )
        for exp_event in expected
    ]
    # Each event is queued before it is saved, except a terminal event,
    # which is queued only after its save has marked the run finished.
    assert queued_at_save == list(range(1, w_event_count + 1)) + (
        [w_event_count] if w_finished_error is not None else []
    )

    if w_finished_error is None:
        fr.assert_awaited_once_with(
            sqla_engine,
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_STR,
            run_id=TEST_RUN_ID_STR,
        )
        irt.assert_not_awaited()
    else:
        fr.assert_not_awaited()
        irt.assert_awaited_once_with(
            sqla_engine,
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_STR,
            run_id=TEST_RUN_ID_STR,
        )

    if len(expected) == 0:
        logfire.info.assert_called_once_with(
            "Stream status: {status}",
            status="EMPTY",
        )
    elif w_finished_error == "finished":
        logfire.info.assert_called_once_with(
            "Stream status: {status}",
            status="FINISHED",
        )
    elif w_finished_error == "error":
        logfire.error.assert_called_once_with(
            "Stream error: {error_message}",
            error_message="test error",
        )

    finished = w_finished_error == "finished"
    run_kwargs = dict(
        threads_engine=sqla_engine,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        user_name=USER_NAME,
        messages=messages,
        event_list=expected,
    )

    if finished and w_title_config:
        maybe_gen_title.assert_awaited_once_with(
            title_agent_config=title_agent_config,
            **run_kwargs,
        )
    else:
        maybe_gen_title.assert_not_awaited()

    if finished and w_label_config:
        maybe_apply_labels.assert_awaited_once_with(
            label_agent_config=label_agent_config,
            **run_kwargs,
        )
    else:
        maybe_apply_labels.assert_not_awaited()


@pytest.mark.asyncio
@mock.patch("soliplex.agui.persistence.index_run_text")
@mock.patch("soliplex.agui.persistence.finish_run")
@mock.patch("soliplex.agui.persistence.save_single_event")
@mock.patch("soliplex.views.agui.logfire")
async def test_drive_llm_stream_w_finish_error(logfire, sse, fr, irt):
    """A stream without a terminal event still ends when 'finish_run' fails"""
    finish_error = sqla_exc.SQLAlchemyError("finish error")
    fr.side_effect = finish_error
    event_queue = asyncio.Queue()
    event = agui_core.events.RawEvent(event="only")

    async def event_iter():
        yield event

    with pytest.raises(sqla_exc.SQLAlchemyError):
        await agui_views.drive_llm_stream(
            event_iter(),
            sqla_engine=mock.AsyncMock(spec_set=()),
            event_queue=event_queue,
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_STR,
            run_id=TEST_RUN_ID_STR,
        )

    found = [event_queue.get_nowait() for _ in range(event_queue.qsize())]
    assert found == [event, None]
    logfire.error.assert_called_once_with(
        "Error finishing run: {error_message}",
        error_message="finish error",
    )
    irt.assert_not_awaited()


@pytest.mark.asyncio
@mock.patch("soliplex.agui.persistence.index_run_text")
@mock.patch("soliplex.agui.persistence.finish_run")
@mock.patch("soliplex.agui.persistence.save_single_event")
@mock.patch("soliplex.views.agui.logfire")
async def test_drive_llm_stream_w_terminal_save_error(logfire, sse, fr, irt):
    """A terminal event whose save fails waits for 'finish_run'"""
    sqla_engine = mock.AsyncMock(spec_set=())
    event_queue = asyncio.Queue()
    before = agui_core.events.RawEvent(event="before")
    terminal = agui_core.events.RunFinishedEvent(
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )
    save_error = sqla_exc.SQLAlchemyError("db write failed")

    async def _fail_terminal(*args, event, **kwargs):
        if event is terminal:
            raise save_error

    sse.side_effect = _fail_terminal
    queued_at_finish = []

    async def _record_finish(*args, **kwargs):
        queued_at_finish.append(event_queue.qsize())

    fr.side_effect = _record_finish

    async def event_iter():
        yield before
        yield terminal

    await agui_views.drive_llm_stream(
        event_iter(),
        sqla_engine=sqla_engine,
        event_queue=event_queue,
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )

    assert queued_at_finish == [1]
    found = [event_queue.get_nowait() for _ in range(event_queue.qsize())]
    assert found == [before, terminal, None]
    fr.assert_awaited_once_with(
        sqla_engine,
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )
    irt.assert_not_awaited()  # 'finish_run' indexes for itself


@pytest.mark.asyncio
@mock.patch("soliplex.views.agui.titles.maybe_generate_title")
@mock.patch("soliplex.agui.persistence.index_run_text")
@mock.patch("soliplex.agui.persistence.finish_run")
@mock.patch("soliplex.agui.persistence.save_single_event")
@mock.patch("soliplex.views.agui.logfire")
async def test_drive_llm_stream_save_event_error(
    logfire,
    sse,
    fr,
    irt,
    maybe_gen_title,
):
    """A failed save of a non-terminal event is logged; the stream goes on"""
    event_queue = asyncio.Queue()
    raw = agui_core.events.RawEvent(event="raw")
    terminal = agui_core.events.RunFinishedEvent(
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )
    save_error = sqla_exc.SQLAlchemyError("db write failed")

    async def _fail_raw(*args, event, **kwargs):
        if event is raw:
            raise save_error

    sse.side_effect = _fail_raw

    async def event_iter():
        yield raw
        yield terminal

    await agui_views.drive_llm_stream(
        event_iter(),
        sqla_engine=mock.AsyncMock(spec_set=()),
        event_queue=event_queue,
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )

    found = [event_queue.get_nowait() for _ in range(event_queue.qsize())]
    assert found == [raw, terminal, None]
    logfire.error.assert_any_call(
        "Error saving event {event_index}: {error_message}",
        event_index=0,
        error_message="db write failed",
    )
    fr.assert_not_awaited()  # the terminal save marked the run finished


@pytest.mark.asyncio
@pytest.mark.parametrize("num_events", [0, 1, 10, 100])
async def test_stream_llm_events(num_events):
    expected = [
        agui_core.events.RawEvent(event=i_event)
        for i_event in range(num_events)
    ]

    event_queue = asyncio.Queue()

    for event in expected:
        event_queue.put_nowait(event)

    event_queue.put_nowait(None)

    found = [
        event async for event in agui_views.stream_llm_events(event_queue)
    ]

    assert found == expected


# -- init_agent_stream -------------------------------------------------

IAS_RUN_STARTED_EVENT = agui_core.RunStartedEvent(
    thread_id=TEST_THREAD_ID_STR,
    run_id=TEST_RUN_ID_STR,
)
IAS_RUN_FINISHED_EVENT = agui_core.RunFinishedEvent(
    thread_id=TEST_THREAD_ID_STR,
    run_id=TEST_RUN_ID_STR,
)


IAS_DRIVE_KWARGS = {
    "sqla_engine": object(),
    "user_name": USER_NAME,
    "room_id": TEST_ROOM_ID,
    "thread_id": TEST_THREAD_ID_STR,
    "run_id": TEST_RUN_ID_STR,
    "title_agent_config": None,
    "messages": [],
}


# 'agui_sse_delivery.with_final_state' owns which events get a snapshot (see
# 'test_agui_package.test_with_final_state'):  here we check only that
# 'init_agent_stream' wires it up, ahead of the delivery strategy, with the
# run's deps.
@pytest.mark.asyncio
@mock.patch("soliplex.views.agui.drive_llm_stream")
@mock.patch("soliplex.agui.sse_delivery.apply_delivery_strategy")
async def test_init_agent_stream_adds_final_state(ads, dls):
    adapter = mock.MagicMock()
    deps = mock.Mock(state={"rag": {"citations": ["c1"]}})
    run_stream_kwargs = {"deps": deps, "on_complete": object()}
    delivery = object()
    drive_kwargs = IAS_DRIVE_KWARGS | {"event_queue": asyncio.Queue()}
    found = []

    async def events():
        yield IAS_RUN_STARTED_EVENT
        yield IAS_RUN_FINISHED_EVENT

    async def drive(*, llm_stream, **kwargs):
        assert kwargs == drive_kwargs
        found.extend([event async for event in llm_stream])

    adapter.run_stream.return_value = events()
    ads.side_effect = lambda stream, delivery: stream
    dls.side_effect = drive

    await agui_views.init_agent_stream(
        agui_adapter=adapter,
        run_stream_kwargs=run_stream_kwargs,
        delivery=delivery,
        **drive_kwargs,
    )

    adapter.run_stream.assert_called_once_with(**run_stream_kwargs)
    assert ads.call_args.args[1] is delivery
    assert [event.type for event in found] == [
        agui_core.EventType.RUN_STARTED,
        agui_core.EventType.STATE_SNAPSHOT,
        agui_core.EventType.RUN_FINISHED,
    ]
    assert found[1].snapshot == deps.state


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "drive_error",
    [None, RuntimeError("driver failed"), asyncio.CancelledError()],
)
@mock.patch("soliplex.views.agui.drive_llm_stream")
@mock.patch("soliplex.agui.sse_delivery.apply_delivery_strategy")
async def test_init_agent_stream_closes_delivered_stream(
    ads,
    dls,
    drive_error,
):
    closed = []

    async def delivered():
        try:
            yield IAS_RUN_STARTED_EVENT
        finally:
            closed.append(True)

    async def drive(*, llm_stream, **kwargs):
        await anext(llm_stream)
        if drive_error is not None:
            raise drive_error

    ads.return_value = delivered()
    dls.side_effect = drive

    if drive_error is None:
        expectation = contextlib.nullcontext()
    else:
        expectation = pytest.raises(type(drive_error))

    with expectation:
        await agui_views.init_agent_stream(
            agui_adapter=mock.MagicMock(),
            run_stream_kwargs={"deps": None},
            delivery=object(),
            **IAS_DRIVE_KWARGS,
            event_queue=asyncio.Queue(),
        )

    assert closed == [True]


DELIVERY_PROFILES = config_sse_delivery.SSEDeliveryProfilesConfig(
    default="plain",
    configs={
        "plain": config_sse_delivery.SSEDeliveryConfig(
            strategy=config_sse_delivery.SSEDeliveryStrategy.MESSAGE,
        ),
        "fast": config_sse_delivery.SSEDeliveryConfig(
            strategy=config_sse_delivery.SSEDeliveryStrategy.BOUNDED,
            max_deltas=8,
            max_bytes=256,
            max_ms=250,
        ),
    },
)
FAST_DELIVERY = DELIVERY_PROFILES.configs["fast"]
ROOM_DELIVERY = object()


def _fp_map(name):
    return {agui_views._DELIVERY_PROP: name}


@pytest.mark.parametrize(
    "forwarded_props, profiles, expected",
    [
        # Happy paths: use client's selected profile
        pytest.param("fast", DELIVERY_PROFILES, FAST_DELIVERY, id="bare_name"),
        pytest.param(
            _fp_map("fast"),
            DELIVERY_PROFILES,
            FAST_DELIVERY,
            id="mapped_name",
        ),
        # Misses:  fall back to room's effective profile
        pytest.param(None, DELIVERY_PROFILES, ROOM_DELIVERY, id="absent"),
        pytest.param({}, DELIVERY_PROFILES, ROOM_DELIVERY, id="no_key"),
        pytest.param(
            {"other": "fast"},
            DELIVERY_PROFILES,
            ROOM_DELIVERY,
            id="other_key",
        ),
        pytest.param(
            "nope",
            DELIVERY_PROFILES,
            ROOM_DELIVERY,
            id="unknown_bare_name",
        ),
        pytest.param(
            _fp_map("nope"),
            DELIVERY_PROFILES,
            ROOM_DELIVERY,
            id="unknown_map_key",
        ),
        pytest.param(
            _fp_map(None),
            DELIVERY_PROFILES,
            ROOM_DELIVERY,
            id="null_value",
        ),
        pytest.param(
            _fp_map(42),
            DELIVERY_PROFILES,
            ROOM_DELIVERY,
            id="non_str_value",
        ),
        pytest.param(
            # the full-config-in-request shape the client once tried:
            # never honored, never an error
            _fp_map({"strategy": "bounded"}),
            DELIVERY_PROFILES,
            ROOM_DELIVERY,
            id="full_config",
        ),
        pytest.param(42, DELIVERY_PROFILES, ROOM_DELIVERY, id="bare_nonstr"),
        pytest.param(
            _fp_map("fast"),
            None,
            ROOM_DELIVERY,
            id="no_stanza",
        ),
        pytest.param("fast", None, ROOM_DELIVERY, id="bare_no_stanza"),
    ],
)
def test_resolve_delivery(forwarded_props, profiles, expected):
    room_config = mock.Mock(effective_agui_sse_delivery=ROOM_DELIVERY)

    found = agui_views._resolve_delivery(
        forwarded_props,
        profiles,
        room_config,
    )

    assert found is expected


@pytest.mark.asyncio
async def test__with_parent_messages(
    run_input,
    fake_async_session,
    mock_thread_storage,
):
    sqla_engine = object()
    prompt = agui_core.UserMessage(id="user-1", content="first prompt")
    reply = agui_core.AssistantMessage(id="reply-1", content="first reply")
    new_prompt = agui_core.UserMessage(id="user-2", content="next prompt")
    mock_thread_storage.get_parent_messages.return_value = [prompt, reply]
    run_input.messages = [new_prompt]

    with (
        mock.patch(
            "soliplex.views.agui.sqla_asyncio.AsyncSession",
            new=fake_async_session.cls,
        ),
        mock.patch(
            "soliplex.views.agui.agui_persistence.ThreadStorage",
            return_value=mock_thread_storage,
        ),
    ):
        found = await agui_views._with_parent_messages(
            run_input,
            sqla_engine=sqla_engine,
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
        )

    assert found.messages == [prompt, reply, new_prompt]
    assert found.thread_id == run_input.thread_id
    assert found.run_id == run_input.run_id
    assert run_input.messages == [new_prompt]  # not mutated
    fake_async_session.cls.assert_called_once_with(bind=sqla_engine)
    mock_thread_storage.get_parent_messages.assert_awaited_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )


@pytest.mark.asyncio
async def test__with_parent_messages_w_client_history(
    run_input,
    fake_async_session,
    mock_thread_storage,
):
    prompt = agui_core.UserMessage(id="user-1", content="first prompt")
    reply = agui_core.AssistantMessage(id="reply-1", content="first reply")
    client_reply = agui_core.AssistantMessage(
        id="reply-1",
        content="client's copy",
    )
    new_prompt = agui_core.UserMessage(id="user-2", content="next prompt")
    mock_thread_storage.get_parent_messages.return_value = [prompt, reply]
    run_input.messages = [prompt, client_reply, new_prompt]

    with (
        mock.patch(
            "soliplex.views.agui.sqla_asyncio.AsyncSession",
            new=fake_async_session.cls,
        ),
        mock.patch(
            "soliplex.views.agui.agui_persistence.ThreadStorage",
            return_value=mock_thread_storage,
        ),
    ):
        found = await agui_views._with_parent_messages(
            run_input,
            sqla_engine=object(),
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
        )

    assert found is run_input
    assert found.messages == [prompt, client_reply, new_prompt]


@pytest.mark.asyncio
async def test__with_parent_messages_wo_parent_messages(
    run_input,
    fake_async_session,
    mock_thread_storage,
):
    mock_thread_storage.get_parent_messages.return_value = []
    run_input.messages = [
        agui_core.UserMessage(id="user-1", content="first prompt"),
    ]

    with (
        mock.patch(
            "soliplex.views.agui.sqla_asyncio.AsyncSession",
            new=fake_async_session.cls,
        ),
        mock.patch(
            "soliplex.views.agui.agui_persistence.ThreadStorage",
            return_value=mock_thread_storage,
        ),
    ):
        found = await agui_views._with_parent_messages(
            run_input,
            sqla_engine=object(),
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
        )

    assert found is run_input


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "grh_side_effect, expectation",
    [
        (UNKNOWN_THREAD, raises_httpexc(code=404, match="Unknown thread")),
        (UNKNOWN_RUN, raises_httpexc(code=404, match="Unknown run")),
    ],
)
async def test__with_parent_messages_w_error(
    run_input,
    fake_async_session,
    mock_thread_storage,
    grh_side_effect,
    expectation,
):
    mock_thread_storage.get_parent_messages.side_effect = grh_side_effect

    with (
        mock.patch(
            "soliplex.views.agui.sqla_asyncio.AsyncSession",
            new=fake_async_session.cls,
        ),
        mock.patch(
            "soliplex.views.agui.agui_persistence.ThreadStorage",
            return_value=mock_thread_storage,
        ),
        expectation,
    ):
        await agui_views._with_parent_messages(
            run_input,
            sqla_engine=object(),
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "w_bogus_thread_id, w_bogus_run_id",
    [
        (None, "bogus-run-id"),
        ("bogus-thread-id", None),
        ("bogus-thread-id", "bogus-run-id"),
    ],
)
@mock.patch("pydantic_ai.ui.ag_ui.AGUIAdapter")
@mock.patch("soliplex.views.agui._check_user_room_agent")
@mock.patch("soliplex.views.agui.logfire")
async def test_post_room_agui_thread_id_run_id_w_bogus_ids(
    logfire,
    cura,
    aga,
    run_input,
    w_bogus_thread_id,
    w_bogus_run_id,
):
    if w_bogus_thread_id is not None:
        run_input.thread_id = w_bogus_thread_id

    if w_bogus_run_id is not None:
        run_input.run_id = w_bogus_run_id

    USER_PROFILE = models.UserProfile(**AUTH_USER)
    agent = object()
    cura.return_value = (USER_PROFILE, agent)

    request = fastapi.Request(
        scope={
            "type": "http",
            "headers": [],
        },
    )

    the_installation = mock.create_autospec(installation.Installation)
    the_installation.get_agent_for_room.return_value = agent
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    aga.from_request = mock.AsyncMock()
    exp_adapter = aga.from_request.return_value
    exp_adapter.run_input = run_input

    with raises_httpexc(code=400, match="Invalid run input"):
        await agui_views.post_room_agui_thread_id_run_id(
            request,
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_UUID,
            run_id=TEST_RUN_ID_UUID,
            the_installation=the_installation,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("w_run_input_fixup", [False, True])
@pytest.mark.parametrize(
    "ari_side_effect, expectation",
    [
        (None, no_error()),
        (UNKNOWN_THREAD, raises_httpexc(code=404, match="Unknown thread")),
        (THREAD_ROOM_MISMATCH, raises_httpexc(code=400, match="Thread room")),
        (UNKNOWN_RUN, raises_httpexc(code=404, match="Unknown run")),
        (ALREADY_STARTED, raises_httpexc(code=400, match="already started")),
    ],
)
@mock.patch("soliplex.views.agui._with_parent_messages")
@mock.patch("soliplex.views.streaming.stream_sse_with_keepalive")
@mock.patch("soliplex.views.streaming.add_sse_event_ids")
@mock.patch("soliplex.views.agui._resolve_delivery")
@mock.patch("soliplex.views.agui._check_user_room_agent")
@mock.patch("soliplex.views.agui.stream_llm_events")
@mock.patch("soliplex.views.agui.logfire")
@mock.patch("soliplex.views.agui.init_agent_stream")
@mock.patch("soliplex.agui.persistence.capture_usage_after_stream")
@mock.patch("pydantic_ai.ui.ag_ui.AGUIAdapter")
@mock.patch("fastapi.responses.StreamingResponse")
async def test_post_room_agui_thread_id_run_id_streaming(
    frsr,
    aga,
    cuas,
    ias,
    logfire,
    sle,
    cura,
    rdy,
    asei,
    sswk,
    wpm,
    the_threads,
    test_run,
    run_input,
    fake_async_session,
    mock_thread_storage,
    patched_run_input_fixups,
    ari_side_effect,
    expectation,
    w_run_input_fixup,
):
    USER_PROFILE = models.UserProfile(**AUTH_USER)
    agent = object()
    cura.return_value = (USER_PROFILE, agent)

    state = mock.Mock()
    global_agui_bg_tasks = state.agui_background_tasks = set()
    app = mock.create_autospec(fastapi.FastAPI, state=state)
    request = fastapi.Request(
        scope={
            "type": "http",
            "app": app,
            "headers": [],
        },
    )
    sqla_engine = request.state.threads_engine = object()

    the_installation = mock.create_autospec(installation.Installation)
    the_installation.get_agent_for_room.return_value = agent
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    exp_deps = the_installation.get_agent_deps_for_room.return_value

    # Instance-private config: the class-spec autospec hides '_config'
    # until the test seeds it; 'sse_delivery=None' means no stanza, so
    # the run falls back to the room's effective delivery.
    the_installation._config = mock.Mock(sse_delivery=None)

    test_run.run_input = None

    # 'add_run_input' now runs on its own short-lived, committed session
    # rather than the request-scoped 'the_threads'. The shared
    # 'fake_async_session' / 'mock_thread_storage' fixtures stand that
    # session + storage in so the call (and its AGUI_Exception ->
    # HTTPException translation, which relies on 'session.begin()' not
    # swallowing the error) can be exercised and asserted.
    if ari_side_effect is not None:
        mock_thread_storage.add_run_input.side_effect = ari_side_effect
    else:
        mock_thread_storage.add_run_input.return_value = test_run

    history_input = run_input.model_copy(
        update={
            "messages": [
                agui_core.UserMessage(id="user-1", content="prompt"),
            ],
        },
    )
    wpm.return_value = history_input

    fixed_up_fp = object()
    fixed_up = agui_core.RunAgentInput(
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
        state={"fixed_up": True},
        messages=[],
        tools=[],
        context=[],
        forwarded_props=fixed_up_fp,
    )
    faux_run_input_fixup = mock.create_autospec(
        config_agui.RunInputFixup,
        return_value=fixed_up,
    )
    if w_run_input_fixup:
        patched_run_input_fixups.append(faux_run_input_fixup)
        exp_run_input = fixed_up
    else:
        exp_run_input = history_input

    aga.from_request = mock.AsyncMock()
    exp_adapter = aga.from_request.return_value
    exp_adapter.run_input = run_input
    exp_adapter.encode_stream = mock.MagicMock()

    exp_sse_stream = exp_adapter.encode_stream.return_value

    with (
        mock.patch(
            "soliplex.views.agui.sqla_asyncio.AsyncSession",
            new=fake_async_session.cls,
        ),
        mock.patch(
            "soliplex.views.agui.agui_persistence.ThreadStorage",
            return_value=mock_thread_storage,
        ),
        expectation as expected,
    ):
        found = await agui_views.post_room_agui_thread_id_run_id(
            request,
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_UUID,
            run_id=TEST_RUN_ID_UUID,
            the_installation=the_installation,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    wpm.assert_awaited_once_with(
        run_input,
        sqla_engine=sqla_engine,
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
    )

    if expected is None:
        assert found is frsr.return_value

        frsr.assert_called_once_with(
            sswk.return_value,
            media_type=exp_adapter.accept,
            headers=streaming_views.HEADERS_DO_NOT_BUFFER_SSE,
        )

        sswk.assert_called_once_with(
            asei.return_value,
            request=request,
            log_info=logfire.info,
        )

        asei.assert_called_once_with(
            exp_sse_stream,
            run_id=TEST_RUN_ID_STR,
        )

        exp_adapter.encode_stream.assert_called_once_with(sle.return_value)

        sle.assert_called_once()
        assert sle.call_args_list[0].kwargs == {}
        (event_queue,) = sle.call_args_list[0].args

        # asyncio.task starts 'init_agent_stream' right away.
        exp_title_config = the_installation.get_title_agent_config.return_value
        exp_label_config = the_installation.get_label_agent_config.return_value
        ias.assert_called_once()
        ias_kwargs = ias.call_args_list[0].kwargs
        assert ias_kwargs["agui_adapter"] is exp_adapter
        assert ias_kwargs["sqla_engine"] is sqla_engine
        assert ias_kwargs["event_queue"] is event_queue
        assert ias_kwargs["user_name"] == USER_NAME
        assert ias_kwargs["room_id"] == TEST_ROOM_ID
        assert ias_kwargs["thread_id"] == TEST_THREAD_ID_STR
        assert ias_kwargs["run_id"] == TEST_RUN_ID_STR
        assert ias_kwargs["title_agent_config"] is exp_title_config
        assert ias_kwargs["label_agent_config"] is exp_label_config
        assert ias_kwargs["messages"] is exp_run_input.messages
        assert ias_kwargs["delivery"] is rdy.return_value
        the_installation.get_room_config.assert_awaited_with(
            room_id=TEST_ROOM_ID,
            user=THE_USER_CLAIMS,
        )
        # Verify run_stream_kwargs contains deps, conversation_id,
        # and on_complete
        rsk = ias_kwargs["run_stream_kwargs"]
        assert rsk["deps"] is exp_deps
        assert rsk["conversation_id"] == TEST_THREAD_ID_STR
        capture = rsk["on_complete"]
        assert isinstance(capture, functools.partial)
        assert capture.func is cuas

        faux_result = object()
        await capture(faux_result)

        cuas.assert_awaited_once_with(
            faux_result,
            sqla_engine=sqla_engine,
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_STR,
            run_id=TEST_RUN_ID_STR,
        )

        the_installation.get_agent_deps_for_room.assert_called_once_with(
            room_id=TEST_ROOM_ID,
            user=USER_PROFILE,
            run_agent_input=history_input,  # called before fixups
            thread_persistence_engine=request.state.threads_engine,
            the_logger=the_logger,
        )

        aga.from_request.assert_called_once_with(
            request=request,
            agent=agent,
        )

        mock_thread_storage.add_run_input.assert_called_once_with(
            user_name=USER_NAME,
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_STR,
            run_id=TEST_RUN_ID_STR,
            run_input=exp_run_input,
        )
        # The input write ran on its own session bound to the request's
        # threads engine, not the request-scoped 'the_threads'.
        fake_async_session.cls.assert_called_once_with(bind=sqla_engine)

        cura.assert_called_once_with(
            room_id=TEST_ROOM_ID,
            the_installation=the_installation,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

        assert state.agui_background_tasks is global_agui_bg_tasks
        assert len(global_agui_bg_tasks) == 1

        if w_run_input_fixup:
            rdy.assert_called_once_with(
                fixed_up_fp,
                the_installation._config.sse_delivery,
                the_installation.get_room_config.return_value,
            )
            faux_run_input_fixup.assert_called_once_with(
                run_input=history_input,
                request=request,
                agent_deps=exp_deps,
            )
        else:
            rdy.assert_called_once_with(
                None,
                the_installation._config.sse_delivery,
                the_installation.get_room_config.return_value,
            )
            faux_run_input_fixup.assert_not_called()

    the_logger.debug.assert_called_once_with(loggers.AGUI_POST_ROOM_THREAD_RUN)


@pytest.mark.asyncio
@mock.patch("fastapi.responses.StreamingResponse")
@mock.patch("soliplex.views.streaming.stream_sse_with_keepalive")
@mock.patch("soliplex.views.streaming.add_sse_event_ids")
@mock.patch("soliplex.views.streaming.stream_from_db")
@mock.patch("pydantic_ai.ui.ag_ui.AGUIAdapter")
@mock.patch("soliplex.views.agui._check_user_in_room")
@mock.patch("soliplex.views.agui.logfire")
async def test_post_room_agui_reconnect(
    logfire,
    cuir,
    aga,
    sfdb,
    asei,
    sswk,
    frsr,
):
    """Reconnect path: Last-Event-ID present."""
    agent = object()

    the_installation = mock.create_autospec(installation.Installation)
    the_installation.get_agent_for_room = mock.AsyncMock(
        return_value=agent,
    )
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    # SSE reconnect branch does not call 'from_request', because it does
    # not need an 'agent' or 'run_input' for its only role, which is to
    # encode the event stream read from the database.
    # Instead, it creates the adapter directly.
    aga.from_request = object()
    exp_adapter = aga.return_value
    exp_adapter.encode_stream = mock.MagicMock()

    last_event_id = f"{TEST_RUN_ID_STR}:5"
    threads_engine = object()
    request = fastapi.Request(
        scope={
            "type": "http",
            "headers": [
                (b"last-event-id", last_event_id.encode()),
            ],
            "state": {"threads_engine": threads_engine},
        },
    )

    found = await agui_views.post_room_agui_thread_id_run_id(
        request,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_UUID,
        run_id=TEST_RUN_ID_UUID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    assert found is frsr.return_value

    frsr.assert_called_once_with(
        sswk.return_value,
        media_type=exp_adapter.accept,
        headers=streaming_views.HEADERS_DO_NOT_BUFFER_SSE,
    )

    sswk.assert_called_once_with(
        asei.return_value,
        request=request,
        log_info=logfire.info,
    )

    asei.assert_called_once_with(
        exp_adapter.encode_stream.return_value,
        run_id=TEST_RUN_ID_STR,
        start_index=6,
    )

    sfdb.assert_called_once_with(
        threads_engine,
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
        after_index=5,
    )

    exp_adapter.encode_stream.assert_called_once_with(
        sfdb.return_value,
    )

    cuir.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "tsurm_side_effect, expectation",
    [
        (None, no_error(205)),
        (UNKNOWN_THREAD, raises_httpexc(code=404, match="Unknown thread")),
        (THREAD_ROOM_MISMATCH, raises_httpexc(code=400, match="Thread room")),
        (UNKNOWN_RUN, raises_httpexc(code=404, match="Unknown run")),
    ],
)
@pytest.mark.parametrize(
    "w_meta",
    [
        None,
        {"label": TEST_RUN_LABEL},
    ],
)
@mock.patch("soliplex.views.agui._check_user_in_room")
async def test_post_room_agui_thread_id_run_id_meta(
    cuir,
    the_threads,
    w_meta,
    tsurm_side_effect,
    expectation,
):
    room_config = mock.create_autospec(config_rooms.RoomConfig)
    cuir.return_value = room_config

    if w_meta is not None:
        exp_t_meta = w_meta
        r_meta = models.AGUI_RunMetadata.model_validate(w_meta)
    else:
        exp_t_meta = {}
        r_meta = models.AGUI_RunMetadata()

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    the_threads.update_run_metadata.side_effect = tsurm_side_effect

    with expectation as expected:
        found = await agui_views.post_room_agui_thread_id_run_id_meta(
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_UUID,
            run_id=TEST_RUN_ID_UUID,
            new_metadata=r_meta,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if isinstance(expected, int):
        assert isinstance(found, fastapi.Response)
        assert found.status_code == expected

    the_threads.update_run_metadata.assert_called_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
        run_metadata=exp_t_meta,
    )
    cuir.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )
    the_logger.debug.assert_called_once_with(
        loggers.AGUI_POST_ROOM_THREAD_RUN_META,
    )


@pytest.mark.anyio
@mock.patch("soliplex.views.agui._check_user_in_room")
async def test_get_room_agui_thread_id_run_id_feedback_w_no_feedback(
    cuir,
    the_threads,
):
    room_config = mock.create_autospec(config_rooms.RoomConfig)
    cuir.return_value = room_config

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)
    the_threads.get_run_feedback.return_value = None

    found = await agui_views.get_room_agui_thread_id_run_id_feedback(
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_UUID,
        run_id=TEST_RUN_ID_UUID,
        the_installation=the_installation,
        the_threads=the_threads,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    assert found == models.AGUI_RunFeedback(feedback=None, reason=None)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "tsgrf_side_effect, expectation",
    [
        (None, no_error(None)),
        (UNKNOWN_THREAD, raises_httpexc(code=404, match="Unknown thread")),
        (THREAD_ROOM_MISMATCH, raises_httpexc(code=400, match="Thread room")),
        (UNKNOWN_RUN, raises_httpexc(code=404, match="Unknown run")),
    ],
)
@mock.patch("soliplex.views.agui._check_user_in_room")
async def test_get_room_agui_thread_id_run_id_feedback(
    cuir,
    the_threads,
    test_run_feedback,
    tsgrf_side_effect,
    expectation,
):
    room_config = mock.create_autospec(config_rooms.RoomConfig)
    cuir.return_value = room_config

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    if tsgrf_side_effect is None:
        the_threads.get_run_feedback.return_value = test_run_feedback
        expected_rf_model = models.AGUI_RunFeedback(
            feedback=TEST_RUN_FEEDBACK,
            reason=TEST_RUN_FEEDBACK_REASON,
        )
    else:
        the_threads.get_run_feedback.side_effect = tsgrf_side_effect

    with expectation as expected:
        found = await agui_views.get_room_agui_thread_id_run_id_feedback(
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_UUID,
            run_id=TEST_RUN_ID_UUID,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if expected is None:
        assert found == expected_rf_model

    the_threads.get_run_feedback.assert_called_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )
    cuir.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )
    the_logger.debug.assert_called_once_with(
        loggers.AGUI_GET_ROOM_THREAD_RUN_FEEDBACK,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "tssrf_side_effect, expectation",
    [
        (None, no_error(205)),
        (UNKNOWN_THREAD, raises_httpexc(code=404, match="Unknown thread")),
        (THREAD_ROOM_MISMATCH, raises_httpexc(code=400, match="Thread room")),
        (UNKNOWN_RUN, raises_httpexc(code=404, match="Unknown run")),
    ],
)
@mock.patch("soliplex.views.agui._check_user_in_room")
async def test_post_room_agui_thread_id_run_id_feedback(
    cuir,
    the_threads,
    tssrf_side_effect,
    expectation,
):
    room_config = mock.create_autospec(config_rooms.RoomConfig)
    cuir.return_value = room_config

    r_feedback = models.AGUI_RunFeedback(
        feedback=TEST_RUN_FEEDBACK,
        reason=TEST_RUN_FEEDBACK_REASON,
    )

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    the_threads.save_run_feedback.side_effect = tssrf_side_effect

    with expectation as expected:
        found = await agui_views.post_room_agui_thread_id_run_id_feedback(
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_UUID,
            run_id=TEST_RUN_ID_UUID,
            new_feedback=r_feedback,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if isinstance(expected, int):
        assert isinstance(found, fastapi.Response)
        assert found.status_code == expected

    the_threads.save_run_feedback.assert_called_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
        feedback=TEST_RUN_FEEDBACK,
        reason=TEST_RUN_FEEDBACK_REASON,
    )
    cuir.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )
    the_logger.debug.assert_called_once_with(
        loggers.AGUI_POST_ROOM_THREAD_RUN_FEEDBACK,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("limit_kw", [{}, {"limit": 5}])
@pytest.mark.parametrize("since_kw", [{}, {"since": NOW}])
@pytest.mark.parametrize(
    "tslrrf_side_effect, expectation",
    [
        (None, no_error(None)),
        # XXX error conditions?
    ],
)
async def test_post_agui_recent_feedback(
    the_threads,
    test_run_feedback,
    tslrrf_side_effect,
    expectation,
    limit_kw,
    since_kw,
):
    query_terms = models.AGUI_FeedbackQueryTerms(
        **limit_kw,
        **since_kw,
    )

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    tslrrf = the_threads.list_recent_run_feedback = mock.AsyncMock()

    if tslrrf_side_effect is None:
        tslrrf.return_value = [test_run_feedback]
        expected_rf_models = [
            models.AGUI_RunFeedback(
                feedback=TEST_RUN_FEEDBACK,
                reason=TEST_RUN_FEEDBACK_REASON,
            )
        ]
    else:  # pragma NO COVER XXX error conditions?
        tslrrf.side_effect = tslrrf_side_effect

    with expectation as expected:
        found = await agui_views.post_agui_recent_feedback(
            query_terms=query_terms,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if expected is None:
        assert found == expected_rf_models
    else:  # pragma NO COVER XXX error conditions?
        pass

    the_threads.list_recent_run_feedback.assert_called_once_with(
        **limit_kw,
        **since_kw,
    )
    the_logger.debug.assert_called_once_with(
        loggers.AGUI_POST_RECENT_FEEDBACK,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("limit_kw", [{}, {"limit": 5}])
@pytest.mark.parametrize("since_kw", [{}, {"since": NOW}])
@pytest.mark.parametrize(
    "tslrrf_side_effect, expectation",
    [
        (None, no_error(None)),
        # XXX error conditions?
    ],
)
async def test_post_agui_recent_room_feedback(
    the_threads,
    test_run_feedback,
    tslrrf_side_effect,
    expectation,
    limit_kw,
    since_kw,
):
    query_terms = models.AGUI_FeedbackQueryTerms(
        **limit_kw,
        **since_kw,
    )

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    tslrrf = the_threads.list_recent_run_feedback = mock.AsyncMock()

    if tslrrf_side_effect is None:
        tslrrf.return_value = [test_run_feedback]
        expected_rf_models = [
            models.AGUI_RunFeedback(
                feedback=TEST_RUN_FEEDBACK,
                reason=TEST_RUN_FEEDBACK_REASON,
            )
        ]
    else:  # pragma NO COVER XXX error conditions?
        tslrrf.side_effect = tslrrf_side_effect

    with expectation as expected:
        found = await agui_views.post_agui_recent_room_feedback(
            room_id=TEST_ROOM_ID,
            query_terms=query_terms,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if expected is None:
        assert found == expected_rf_models
    else:  # pragma NO COVER XXX error conditions?
        pass

    the_threads.list_recent_run_feedback.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        **limit_kw,
        **since_kw,
    )
    the_logger.debug.assert_called_once_with(
        loggers.AGUI_POST_RECENT_ROOM_FEEDBACK,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("since_kw", [{}, {"since": NOW}])
@pytest.mark.parametrize("limit_kw", [{}, {"limit": 5}])
@pytest.mark.parametrize(
    "tslrrf_side_effect, expectation",
    [
        (None, no_error(None)),
        # XXX error conditions?
    ],
)
async def test_post_agui_recent_user_feedback(
    the_threads,
    test_run_feedback,
    tslrrf_side_effect,
    expectation,
    limit_kw,
    since_kw,
):
    query_terms = models.AGUI_FeedbackQueryTerms(
        **limit_kw,
        **since_kw,
    )

    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    tslrrf = the_threads.list_recent_run_feedback = mock.AsyncMock()

    if tslrrf_side_effect is None:
        tslrrf.return_value = [test_run_feedback]
        expected_rf_models = [
            models.AGUI_RunFeedback(
                feedback=TEST_RUN_FEEDBACK,
                reason=TEST_RUN_FEEDBACK_REASON,
            )
        ]
    else:  # pragma NO COVER XXX error conditions?
        tslrrf.side_effect = tslrrf_side_effect

    with expectation as expected:
        found = await agui_views.post_agui_recent_user_feedback(
            user_name=USER_NAME,
            query_terms=query_terms,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if expected is None:
        assert found == expected_rf_models
    else:  # pragma NO COVER XXX error conditions?
        pass

    the_threads.list_recent_run_feedback.assert_called_once_with(
        user_name=USER_NAME,
        **limit_kw,
        **since_kw,
    )
    the_logger.debug.assert_called_once_with(
        loggers.AGUI_POST_RECENT_USER_FEEDBACK,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("limit_kw", [{}, {"limit": 5}])
@pytest.mark.parametrize("since_kw", [{}, {"since": NOW}])
@pytest.mark.parametrize(
    "tsrvwrf_side_effect, expectation",
    [
        (None, no_error(None)),
        # XXX error conditions?
    ],
)
async def test_post_agui_review_recent_feedback(
    the_threads,
    test_run_feedback,
    tsrvwrf_side_effect,
    expectation,
    limit_kw,
    since_kw,
):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    review_payload = models.AGUI_RunFeedbackReview(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_UUID,
        run_id=TEST_RUN_ID_UUID,
        note=REVIEWED_NOTE,
    )

    tsrvwrf = the_threads.review_run_feedback = mock.AsyncMock()

    if tsrvwrf_side_effect is None:
        review_entry = mock.create_autospec(
            agui.RunFeedbackReviewEntry,
            status=FRS.REVIEWED,
            note=REVIEWED_NOTE,
            created=NOW,
        )
        tsrvwrf.return_value = review_entry
        expected_rv_model = models.AGUI_RunFeedbackHistoryEntry(
            status=FRS.REVIEWED,
            note=REVIEWED_NOTE,
        )
    else:  # pragma NO COVER XXX error conditions?
        tsrvwrf.side_effect = tsrvwrf_side_effect

    with expectation as expected:
        found = await agui_views.post_agui_review_recent_feedback(
            review=review_payload,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if expected is None:
        assert found == expected_rv_model
    else:  # pragma NO COVER XXX error conditions?
        pass

    the_threads.review_run_feedback.assert_called_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
        note=REVIEWED_NOTE,
    )
    the_logger.debug.assert_called_once_with(
        loggers.AGUI_POST_REVIEW_RECENT_FEEDBACK,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("limit_kw", [{}, {"limit": 5}])
@pytest.mark.parametrize("since_kw", [{}, {"since": NOW}])
@pytest.mark.parametrize(
    "tsrslvrf_side_effect, expectation",
    [
        (None, no_error(None)),
        # XXX error conditions?
    ],
)
async def test_post_agui_resolve_recent_feedback(
    the_threads,
    test_run_feedback,
    tsrslvrf_side_effect,
    expectation,
    limit_kw,
    since_kw,
):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    resolution_payload = models.AGUI_RunFeedbackReview(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_UUID,
        run_id=TEST_RUN_ID_UUID,
        note=RESOLVED_NOTE,
    )

    tsrslvrf = the_threads.resolve_run_feedback = mock.AsyncMock()

    if tsrslvrf_side_effect is None:
        review_entry = mock.create_autospec(
            agui.RunFeedbackReviewEntry,
            status=FRS.REVIEWED,
            note=RESOLVED_NOTE,
            created=NOW,
        )
        tsrslvrf.return_value = review_entry
        expected_rv_model = models.AGUI_RunFeedbackHistoryEntry(
            status=FRS.REVIEWED,
            note=RESOLVED_NOTE,
        )
    else:  # pragma NO COVER XXX error conditions?
        tsrslvrf.side_effect = tsrslvrf_side_effect

    with expectation as expected:
        found = await agui_views.post_agui_resolve_recent_feedback(
            resolution=resolution_payload,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if expected is None:
        assert found == expected_rv_model
    else:  # pragma NO COVER XXX error conditions?
        pass

    the_threads.resolve_run_feedback.assert_called_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
        note=RESOLVED_NOTE,
    )
    the_logger.debug.assert_called_once_with(
        loggers.AGUI_POST_RESOLVE_RECENT_FEEDBACK,
    )


# The measured run as the endpoint reports it. Spelling the model out by
# field rather than round-tripping 'from_tuple' pins which tuple slot
# each name comes from.
MEASURED_USAGE = models.AGUI_RunUsage(
    input_tokens=1,
    output_tokens=2,
    requests=3,
    tool_calls=4,
    final_input_tokens=5,
    resolved_model_name="gpt-4o-2024-11-20",
    final_output_tokens=6,
)


@pytest.mark.parametrize(
    "w_usage, tsgru_side_effect, expectation",
    [
        (MEASURED_USAGE_STATS, None, no_error(MEASURED_USAGE)),
        (None, None, no_error(None)),
        (
            None,
            UNKNOWN_THREAD,
            raises_httpexc(code=404, match="Unknown thread"),
        ),
        (
            None,
            THREAD_ROOM_MISMATCH,
            raises_httpexc(code=400, match="Thread room"),
        ),
        (None, UNKNOWN_RUN, raises_httpexc(code=404, match="Unknown run")),
    ],
    ids=[
        "measured",
        "unmeasured",
        "unknown-thread",
        "thread-room-mismatch",
        "unknown-run",
    ],
)
@mock.patch("soliplex.views.agui._check_user_in_room")
@pytest.mark.anyio
async def test_get_room_agui_thread_id_run_id_usage(
    cuir,
    the_threads,
    w_usage,
    tsgru_side_effect,
    expectation,
):
    """The usage alone, for a client that just drove the run.

    Null is an answer: a run that never reached the model recorded no
    usage, and the client falls back to the previous run's rather than
    treating it as a failure.
    """
    cuir.return_value = mock.create_autospec(config_rooms.RoomConfig)
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    if tsgru_side_effect is not None:
        the_threads.get_run_usage.side_effect = tsgru_side_effect
    else:
        the_threads.get_run_usage.return_value = _run_usage(w_usage)

    with expectation as expected:
        found = await agui_views.get_room_agui_thread_id_run_id_usage(
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_UUID,
            run_id=TEST_RUN_ID_UUID,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    if tsgru_side_effect is None:
        assert found == expected

    the_threads.get_run_usage.assert_called_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        run_id=TEST_RUN_ID_STR,
    )
    cuir.assert_called_once_with(
        room_id=TEST_ROOM_ID,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )
    the_logger.debug.assert_called_once_with(
        loggers.AGUI_GET_ROOM_THREAD_RUN_USAGE,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("w_more", [False, True])
@pytest.mark.parametrize("w_thread_meta", [False, True])
async def test_get_agui_threads(
    the_threads,
    test_thread,
    w_thread_meta,
    w_more,
):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    the_installation.get_room_configs.return_value = {
        TEST_ROOM_ID: mock.create_autospec(config_rooms.RoomConfig),
    }

    if w_thread_meta:
        thread_meta = test_thread.thread_metadata = _make_thread_metadata()
        test_thread.awaitable_attrs.thread_metadata = _awaitable(
            "thread_metadata",
            thread_meta,
        )
    else:
        test_thread.awaitable_attrs.thread_metadata = _awaitable(
            "thread_metadata",
            None,
        )

    position = agui.ThreadPagePosition(
        last_activity=NOW,
        thread_id=TEST_THREAD_ID_STR,
    )
    the_threads.list_user_threads_page.return_value = (
        [(test_thread, NOW)],
        position if w_more else None,
    )

    found = await agui_views.get_agui_threads(
        limit=25,
        cursor=None,
        label_ids=None,
        unlabeled=False,
        q=None,
        the_installation=the_installation,
        the_threads=the_threads,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    (m_thread,) = found.threads

    assert m_thread.room_id == TEST_ROOM_ID
    assert m_thread.thread_id == TEST_THREAD_ID_UUID
    assert m_thread.runs is None
    assert m_thread.last_activity == NOW

    if w_thread_meta:
        assert m_thread.metadata.name == TEST_THREAD_NAME
    else:
        assert m_thread.metadata is None

    if w_more:
        # The token round-trips to the position the storage reported.
        assert agui_views._decode_threads_cursor(found.next_cursor) == (
            position
        )
    else:
        assert found.next_cursor is None

    the_threads.list_user_threads_page.assert_called_once_with(
        user_name=USER_NAME,
        room_ids=[TEST_ROOM_ID],
        limit=25,
        after=None,
        label_ids=None,
        unlabeled=False,
        text_query=None,
    )

    the_logger.debug.assert_called_once_with(loggers.AGUI_GET_THREADS)


@pytest.mark.anyio
async def test_get_agui_threads_resumes_after_cursor(the_threads):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    the_installation.get_room_configs.return_value = {
        TEST_ROOM_ID: mock.create_autospec(config_rooms.RoomConfig),
    }
    the_threads.list_user_threads_page.return_value = ([], None)
    position = agui.ThreadPagePosition(
        last_activity=NOW,
        thread_id=TEST_THREAD_ID_STR,
    )

    await agui_views.get_agui_threads(
        limit=50,
        cursor=agui_views._encode_threads_cursor(position),
        label_ids=None,
        unlabeled=False,
        q=None,
        the_installation=the_installation,
        the_threads=the_threads,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    _args, kwargs = the_threads.list_user_threads_page.call_args
    assert kwargs["after"] == position


@pytest.mark.anyio
@pytest.mark.parametrize(
    "cursor",
    [
        "not base64!",
        base64.urlsafe_b64encode(b"not json").decode(),
        base64.urlsafe_b64encode(b"[1]").decode(),
        base64.urlsafe_b64encode(b'[1, "thread"]').decode(),
        base64.urlsafe_b64encode(b'["yesterday", "thread"]').decode(),
    ],
    ids=["base64", "json", "shape", "type", "timestamp"],
)
async def test_get_agui_threads_rejects_a_foreign_cursor(the_threads, cursor):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    with pytest.raises(fastapi.HTTPException) as exc:
        await agui_views.get_agui_threads(
            limit=50,
            cursor=cursor,
            label_ids=None,
            unlabeled=False,
            q=None,
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    assert exc.value.status_code == 400
    the_threads.list_user_threads_page.assert_not_called()


@pytest.mark.anyio
async def test_get_agui_threads_restricts_to_authorized_rooms(the_threads):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    the_installation.get_room_configs.return_value = {
        TEST_ROOM_ID: mock.create_autospec(config_rooms.RoomConfig),
    }
    the_threads.list_user_threads_page.return_value = ([], None)

    found = await agui_views.get_agui_threads(
        limit=50,
        cursor=None,
        label_ids=None,
        unlabeled=False,
        q=None,
        the_installation=the_installation,
        the_threads=the_threads,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    assert found.threads == []
    assert found.next_cursor is None

    # The room set must come from the authz-filtering helper, and only
    # those rooms may reach the query -- this is the boundary that stops
    # the endpoint returning threads from rooms the user cannot see.
    the_installation.get_room_configs.assert_called_once_with(
        user=THE_USER_CLAIMS,
        the_room_authz=the_room_authz,
        the_logger=the_logger,
    )
    _args, kwargs = the_threads.list_user_threads_page.call_args
    assert kwargs["room_ids"] == [TEST_ROOM_ID]


@pytest.mark.anyio
async def test_get_agui_threads_batches_label_lookups(the_threads):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    the_installation.get_room_configs.return_value = {
        TEST_ROOM_ID: mock.create_autospec(config_rooms.RoomConfig),
    }

    def _thread(thread_id):
        a_thread = mock.create_autospec(
            agui.Thread,
            room_id=TEST_ROOM_ID,
            thread_id=thread_id,
            thread_metadata=None,
            created=NOW,
            awaitable_attrs=mock.AsyncMock(),
            instance=True,
        )
        a_thread.awaitable_attrs.thread_metadata = _awaitable(
            "thread_metadata",
            None,
        )
        return a_thread

    threads = [_thread(TEST_THREAD_ID_STR), _thread(str(uuid.uuid4()))]
    the_threads.list_user_threads_page.return_value = (
        [(a_thread, NOW) for a_thread in threads],
        None,
    )

    found = await agui_views.get_agui_threads(
        limit=50,
        cursor=None,
        label_ids=None,
        unlabeled=False,
        q=None,
        the_installation=the_installation,
        the_threads=the_threads,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    assert len(found.threads) == 2

    # One batched query for the whole page rather than awaiting each
    # thread's collection in turn.
    the_threads.get_threads_labels.assert_awaited_once_with(
        thread_ids=[a_thread.thread_id for a_thread in threads],
    )


@pytest.mark.anyio
async def test_get_agui_threads_forwards_the_filters(the_threads):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    the_installation.get_room_configs.return_value = {
        TEST_ROOM_ID: mock.create_autospec(config_rooms.RoomConfig),
    }
    the_threads.list_user_threads_page.return_value = ([], None)

    await agui_views.get_agui_threads(
        limit=50,
        cursor=None,
        label_ids=[1, 2],
        unlabeled=True,
        q="manual",
        the_installation=the_installation,
        the_threads=the_threads,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    # Every part of the search box reaches the query. 'q' is the wire
    # name; the storage layer calls it 'text_query'.
    _args, kwargs = the_threads.list_user_threads_page.call_args
    assert kwargs["label_ids"] == [1, 2]
    assert kwargs["unlabeled"] is True
    assert kwargs["text_query"] == "manual"


@pytest.mark.anyio
async def test_get_agui_threads_carries_labels(the_threads, test_thread):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    the_installation.get_room_configs.return_value = {
        TEST_ROOM_ID: mock.create_autospec(config_rooms.RoomConfig),
    }
    test_thread.awaitable_attrs.thread_metadata = _awaitable(
        "thread_metadata",
        None,
    )
    the_threads.list_user_threads_page.return_value = (
        [(test_thread, NOW)],
        None,
    )
    the_threads.get_threads_labels.return_value = {
        TEST_THREAD_ID_STR: [TEST_LABEL],
    }

    found = await agui_views.get_agui_threads(
        limit=50,
        cursor=None,
        label_ids=None,
        unlabeled=False,
        q=None,
        the_installation=the_installation,
        the_threads=the_threads,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    (m_thread,) = found.threads

    # Whole labels, not bare IDs: the client paints coloured chips
    # straight from the listing rather than joining it against a
    # separately-fetched catalogue.
    (m_label,) = m_thread.labels
    assert m_label.id == TEST_LABEL.id_
    assert m_label.name == TEST_LABEL.name
    assert m_label.color == TEST_LABEL.color


@pytest.mark.anyio
async def test_post_room_agui_thread_id_labels(the_threads, test_thread):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    test_thread.awaitable_attrs.thread_metadata = _awaitable(
        "thread_metadata",
        None,
    )
    test_thread.awaitable_attrs.labels = _AwaitableValue([TEST_LABEL])
    the_threads.set_thread_labels.return_value = test_thread

    found = await agui_views.post_room_agui_thread_id_labels(
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_UUID,
        new_labels=models.AGUI_SetThreadLabelsRequest(label_ids=[1]),
        the_installation=the_installation,
        the_threads=the_threads,
        the_room_authz=the_room_authz,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
    )

    # The thread comes back rather than a bare 205: the caller sent only
    # IDs and needs the label objects to repaint its chips.
    (m_label,) = found.labels
    assert m_label.name == TEST_LABEL.name

    the_threads.set_thread_labels.assert_awaited_once_with(
        user_name=USER_NAME,
        room_id=TEST_ROOM_ID,
        thread_id=TEST_THREAD_ID_STR,
        label_ids=[1],
    )
    the_logger.debug.assert_called_once_with(
        loggers.AGUI_POST_ROOM_THREAD_LABELS,
    )


@pytest.mark.anyio
async def test_post_room_agui_thread_id_labels_reports_an_unknown_label(
    the_threads,
):
    the_installation = mock.create_autospec(installation.Installation)
    the_room_authz = mock.create_autospec(authz.RoomAuthorizationPolicy)
    the_logger = mock.create_autospec(loggers.LogWrapper)

    the_threads.set_thread_labels.side_effect = agui.UnknownLabel(404)

    with pytest.raises(fastapi.HTTPException) as exc:
        await agui_views.post_room_agui_thread_id_labels(
            room_id=TEST_ROOM_ID,
            thread_id=TEST_THREAD_ID_UUID,
            new_labels=models.AGUI_SetThreadLabelsRequest(label_ids=[404]),
            the_installation=the_installation,
            the_threads=the_threads,
            the_room_authz=the_room_authz,
            the_user_claims=THE_USER_CLAIMS,
            the_logger=the_logger,
        )

    # Attaching never coins a label, whoever is asking.
    assert exc.value.status_code == 404
