from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime
import functools
import json

import fastapi
import logfire
import pydantic
import pydantic_ai
from ag_ui import core as agui_core
from fastapi import responses
from pydantic_ai.ui import ag_ui as ai_ag_ui
from sqlalchemy import exc as sqla_exc
from sqlalchemy.ext import asyncio as sqla_asyncio

from soliplex import agui
from soliplex import authn
from soliplex import authz
from soliplex import installation
from soliplex import labels
from soliplex import loggers
from soliplex import models
from soliplex import titles
from soliplex import util
from soliplex import views
from soliplex.agui import persistence as agui_persistence
from soliplex.agui import sse_delivery as agui_sse_delivery
from soliplex.config import agents as config_agents
from soliplex.config import agui as config_agui
from soliplex.config import rooms as config_rooms
from soliplex.config import sse_delivery as config_sse_delivery
from soliplex.views import streaming as streaming_views

router = fastapi.APIRouter(tags=["rooms"])

depend_the_installation = installation.depend_the_installation
depend_the_threads = agui.depend_the_threads
depend_the_room_authz = views.depend_the_room_authz_policy
depend_the_user_claims = views.depend_the_user_claims
depend_the_logger = views.depend_the_logger


async def _check_user_in_room(
    *,
    room_id: str,
    the_installation: installation.Installation,
    the_room_authz: authz.RoomAuthorizationPolicy,
    the_user_claims: authn.UserClaims,
    the_logger: loggers.LogWrapper,
) -> config_rooms.RoomConfig:
    """Check that the user has access to the given room.

    If so, return the room configuration.

    If not, raise a 404.
    """
    try:
        room_config = await the_installation.get_room_config(
            room_id=room_id,
            user=the_user_claims,
            the_room_authz=the_room_authz,
            the_logger=the_logger,
        )
    except KeyError:
        # logged in 'get_room_config'
        raise fastapi.HTTPException(
            status_code=404,
            detail=f"No such room: {room_id}",
        ) from None

    return room_config


async def _check_user_room_agent(
    *,
    room_id: str,
    the_installation: installation.Installation,
    the_room_authz: authz.RoomAuthorizationPolicy,
    the_user_claims: authn.UserClaims,
    the_logger: loggers.LogWrapper,
) -> tuple[models.UserProfile, pydantic_ai.Agent]:
    """Check that the user has access to the given room.

    If so, return the user profile and the room's agent

    If not, raise a 404.
    """
    try:
        agent = await the_installation.get_agent_for_room(
            room_id=room_id,
            user=the_user_claims,
            the_room_authz=the_room_authz,
            the_logger=the_logger,
        )
    except KeyError:
        raise fastapi.HTTPException(
            status_code=404,
            detail=f"No such room: {room_id}",
        ) from None

    user_profile = models.UserProfile.from_user_claims(the_user_claims)
    return user_profile, agent


async def _check_thread_ownership(
    *,
    room_id: str,
    thread_id: str,
    run_id: str | None = None,
    the_installation: installation.Installation,
    the_threads: agui.ThreadStorage,
    the_room_authz: authz.RoomAuthorizationPolicy,
    the_user_claims: authn.UserClaims,
    the_logger: loggers.LogWrapper,
) -> config_rooms.RoomConfig:
    """Raise if user is not the owner of the thread

    If 'run_id' is passed, also check that it is a valid member of the thread.
    """
    user_name = the_user_claims.get("preferred_username", "<unknown>")

    _room_config = await _check_user_in_room(  # raises
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )

    try:  # verify user's ownership of the thread
        await the_threads.get_thread(
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
        )
    except agui.AGUI_Exception:
        raise fastapi.HTTPException(
            status_code=404,
            detail="No such thread",
        ) from None

    if run_id is not None:
        try:
            await the_threads.get_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
            )

        except agui.AGUI_Exception:
            raise fastapi.HTTPException(
                status_code=404,
                detail="No such run",
            ) from None

    return _room_config


#   Cap the page size so a client cannot ask for the whole table in one
#   request; the default matches what the lobby's threads tab renders.
_THREADS_PAGE_DEFAULT = 50
_THREADS_PAGE_MAX = 200

#   A search term longer than this is not a search; capping it keeps the
#   generated LIKE pattern bounded.
_THREAD_QUERY_MAX = 200

#   The same ceiling the assignment body carries: filtering on more
#   labels than a thread can hold is never a real query.
_THREAD_LABELS_MAX = models.MAX_THREAD_LABELS

#   Hoisted to a module-level singleton because the other query
#   parameters here are annotated with immutable types, which exempts
#   them from the "no calls in argument defaults" rule; 'list[int]' is
#   not, so this one has to be built once, up here.
_LABEL_IDS_QUERY = fastapi.Query(
    default=None,
    max_length=_THREAD_LABELS_MAX,
)


def _encode_threads_cursor(position: agui.ThreadPagePosition) -> str:
    """Pack where a page ended into the token a client hands back.

    Opaque to the client by contract: it only ever echoes the token, so
    the sort key can change without a client change.
    """
    raw = json.dumps(
        [position.last_activity.isoformat(), position.thread_id],
    )
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode_threads_cursor(cursor: str) -> agui.ThreadPagePosition:
    try:
        last_activity, thread_id = json.loads(
            base64.urlsafe_b64decode(cursor.encode()),
        )
        return agui.ThreadPagePosition(
            last_activity=datetime.datetime.fromisoformat(last_activity),
            thread_id=str(thread_id),
        )
    except (ValueError, TypeError):
        # A token this server did not issue: say so, without echoing it.
        raise fastapi.HTTPException(
            status_code=400,
            detail="Invalid cursor",
        ) from None


@util.logfire_span("GET /v1/agui/threads")
@router.get("/v1/agui/threads")
async def get_agui_threads(
    limit: int = fastapi.Query(
        default=_THREADS_PAGE_DEFAULT,
        ge=1,
        le=_THREADS_PAGE_MAX,
    ),
    cursor: str = fastapi.Query(default=None),
    label_ids: list[int] = _LABEL_IDS_QUERY,
    unlabeled: bool = fastapi.Query(default=False),
    q: str = fastapi.Query(default=None, max_length=_THREAD_QUERY_MAX),
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> models.AGUI_ThreadPage:
    """Return a page of the user's threads across every room they may see

    Most recently active first. Pass the previous page's 'next_cursor'
    as 'cursor' to continue; a page without one is the last.

    'label_ids' keeps threads carrying any of those labels, and
    'unlabeled' threads carrying none; given both, a thread passes on
    either.
    """
    the_logger.debug(loggers.AGUI_GET_THREADS)

    after = None if cursor is None else _decode_threads_cursor(cursor)

    user_name = the_user_claims.get("preferred_username", "<unknown>")

    # There is no room in the path to authorize against, so the room set
    # has to be resolved up front. Going through 'get_room_configs' means
    # this endpoint inherits exactly the filtering that 'GET /v1/rooms'
    # already applies -- rather than reimplementing authz here, where a
    # mistake would leak other users' threads.
    room_configs = await the_installation.get_room_configs(
        user=the_user_claims,
        the_room_authz=the_room_authz,
        the_logger=the_logger,
    )

    rows, next_position = await the_threads.list_user_threads_page(
        user_name=user_name,
        room_ids=list(room_configs),
        limit=limit,
        after=after,
        label_ids=label_ids,
        unlabeled=unlabeled,
        text_query=q,
    )

    threads_labels = await the_threads.get_threads_labels(
        thread_ids=[a_thread.thread_id for a_thread, _ in rows],
    )

    model_threads = []
    for a_thread, last_activity in rows:
        thread_meta = await a_thread.awaitable_attrs.thread_metadata

        model_threads.append(
            models.AGUI_Thread.from_thread(
                a_thread,
                a_thread_meta=models.AGUI_ThreadMetadata.from_thread_meta(
                    thread_meta,
                ),
                a_thread_runs=None,
                a_thread_last_activity=last_activity,
                a_thread_labels=threads_labels.get(a_thread.thread_id),
            )
        )

    return models.AGUI_ThreadPage(
        threads=model_threads,
        next_cursor=(
            None
            if next_position is None
            else _encode_threads_cursor(next_position)
        ),
    )


@util.logfire_span("GET /v1/rooms/{room_id}/agui")
@router.get("/v1/rooms/{room_id}/agui")
async def get_room_agui(
    room_id: str,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> models.AGUI_Threads:
    """Return user's extant AGUI threads within the given room"""
    the_logger.debug(loggers.AGUI_GET_ROOM)

    user_name = the_user_claims.get("preferred_username", "<unknown>")
    _room_config = await _check_user_in_room(
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )
    # Per-thread last-activity in one grouped query, so the listing can mark
    # threads with unseen activity without replaying each thread's runs.
    last_activity = await the_threads.get_threads_last_activity(
        user_name=user_name,
        room_id=room_id,
    )

    threads = list(
        await the_threads.list_user_threads(
            user_name=user_name,
            room_id=room_id,
        )
    )
    threads_labels = await the_threads.get_threads_labels(
        thread_ids=[a_thread.thread_id for a_thread in threads],
    )

    model_threads = []
    for a_thread in threads:
        thread_meta = await a_thread.awaitable_attrs.thread_metadata

        model_threads.append(
            models.AGUI_Thread.from_thread(
                a_thread,
                a_thread_meta=models.AGUI_ThreadMetadata.from_thread_meta(
                    thread_meta,
                ),
                a_thread_runs=None,
                a_thread_last_activity=last_activity.get(a_thread.thread_id),
                a_thread_labels=threads_labels.get(a_thread.thread_id),
            )
        )

    return models.AGUI_Threads(threads=model_threads)


async def _get_run_input(
    run: agui_persistence.Run,
) -> agui_core.RunAgentInput | None:
    rai = await run.awaitable_attrs.run_agent_input
    return rai.to_agui_model() if rai is not None else None


@util.logfire_span("GET /v1/rooms/{room_id}/agui/{thread_id}")
@router.get("/v1/rooms/{room_id}/agui/{thread_id}")
async def get_room_agui_thread_id(
    room_id: str,
    thread_id: pydantic.UUID4,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> models.AGUI_Thread:
    """Return metadata about a specific thread and its runs"""
    thread_id = str(thread_id)
    the_logger.debug(loggers.AGUI_GET_ROOM_THREAD)

    user_name = the_user_claims.get("preferred_username", "<unknown>")
    _room_config = await _check_user_in_room(
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )
    try:
        thread = await the_threads.get_thread(
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
        )

    except agui.AGUI_Exception as exc:
        raise fastapi.HTTPException(
            status_code=exc.status_code,
            detail=exc.args,
        ) from None

    thread_meta = await thread.awaitable_attrs.thread_metadata

    a_thread_runs = {}

    for a_run in await thread.list_runs():
        await a_run.awaitable_attrs.thread
        usage = await a_run.awaitable_attrs.run_usage
        a_thread_runs[a_run.run_id] = models.AGUI_Run.from_run(
            a_run=a_run,
            a_run_input=await _get_run_input(a_run),
            a_run_meta=await a_run.awaitable_attrs.run_metadata,
            a_run_events=None,
            a_run_usage=usage.as_tuple() if usage else None,
        )

    return models.AGUI_Thread.from_thread(
        a_thread=thread,
        a_thread_meta=models.AGUI_ThreadMetadata.from_thread_meta(
            thread_meta,
        ),
        a_thread_runs=a_thread_runs,
        a_thread_labels=await thread.awaitable_attrs.labels,
    )


@util.logfire_span("GET /v1/rooms/{room_id}/agui/{thread_id}/{run_id}")
@router.get("/v1/rooms/{room_id}/agui/{thread_id}/{run_id}")
async def get_room_agui_thread_id_run_id(
    room_id: str,
    thread_id: pydantic.UUID4,
    run_id: pydantic.UUID4,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> models.AGUI_Run:
    """Return metadata about a specific run"""
    thread_id = str(thread_id)
    run_id = str(run_id)
    the_logger.debug(loggers.AGUI_GET_ROOM_THREAD_RUN)

    user_name = the_user_claims.get("preferred_username", "<unknown>")
    _room_config = await _check_user_in_room(
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )
    try:
        run = await the_threads.get_run(
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
            run_id=run_id,
        )

    except agui.AGUI_Exception as exc:
        raise fastapi.HTTPException(
            status_code=exc.status_code,
            detail=exc.args,
        ) from None

    await run.awaitable_attrs.thread
    usage = await run.awaitable_attrs.run_usage

    return models.AGUI_Run.from_run(
        a_run=run,
        a_run_input=await _get_run_input(run),
        a_run_meta=await run.awaitable_attrs.run_metadata,
        a_run_events=await run.list_events(),
        a_run_usage=usage.as_tuple() if usage else None,
    )


@util.logfire_span("POST /v1/rooms/{room_id}/agui")
@router.post("/v1/rooms/{room_id}/agui")
async def post_room_agui(
    room_id: str,
    new_thread_request: models.AGUI_NewThreadRequest,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> models.AGUI_Thread:
    """Create a new AGUI thread within the given room

    Add the initial AGUI run to the thread.
    """
    the_logger.debug(loggers.AGUI_POST_ROOM)

    user_name = the_user_claims.get("preferred_username", "<unknown>")
    email = the_user_claims.get("email", "<unknown>")
    room_config = await _check_user_in_room(
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )

    if new_thread_request.metadata is not None:
        t_metadata = new_thread_request.metadata.model_dump()
    else:
        t_metadata = None

    thread = await the_threads.new_thread(
        room_id=room_id,
        user_name=user_name,
        email=email,
        thread_metadata=t_metadata,
        initial_run=True,
    )

    run_map = {}

    (run,) = await thread.list_runs()
    await run.awaitable_attrs.thread
    run_meta = await run.awaitable_attrs.run_metadata

    # Synthesize a RunAgentInput with a default AG-UI state based on
    # the room's 'agui_feature_names'.
    # See: https://github.com/soliplex/soliplex/issues/586
    agui_state = {}

    for feature_name in room_config.agui_feature_names:
        feature_klass = config_agui.AGUI_FEATURES_BY_NAME[
            feature_name
        ].model_klass
        agui_state[feature_name] = feature_klass().model_dump(mode="python")

    run_input = agui_core.RunAgentInput(
        thread_id=thread.thread_id,
        run_id=run.run_id,
        state=agui_state,
        messages=(),
        tools=(),
        context=(),
        forwarded_props=None,
    )

    run_map[run.run_id] = models.AGUI_Run.from_run(
        a_run=run,
        a_run_input=run_input,
        a_run_meta=run_meta,
        a_run_events=[],
        a_run_usage=None,
    )

    return models.AGUI_Thread(
        room_id=room_id,
        thread_id=thread.thread_id,
        runs=run_map,
        created=thread.created,
        metadata=models.AGUI_ThreadMetadata.from_thread_meta(
            await thread.awaitable_attrs.thread_metadata,
        ),
    )


@util.logfire_span("POST /v1/rooms/{room_id}/agui/{thread_id}")
@router.post("/v1/rooms/{room_id}/agui/{thread_id}")
async def post_room_agui_thread_id(
    room_id: str,
    thread_id: pydantic.UUID4,
    new_run_request: models.AGUI_NewRunRequest,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> models.AGUI_Run:
    """Create a new AGUI run for a thread within the given room"""
    thread_id = str(thread_id)
    the_logger.debug(loggers.AGUI_POST_ROOM_THREAD)

    user_name = the_user_claims.get("preferred_username", "<unknown>")
    _room_config = await _check_user_in_room(
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )

    # Persistence compares run IDs as strings.
    parent_run_id = new_run_request.parent_run_id
    if parent_run_id is not None:
        parent_run_id = str(parent_run_id)

    if new_run_request.metadata is not None:
        r_metadata = new_run_request.metadata.model_dump()
    else:
        r_metadata = None

    try:
        run = await the_threads.new_run(
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
            parent_run_id=parent_run_id,
            run_metadata=r_metadata,
        )

    except agui.AGUI_Exception as exc:
        raise fastapi.HTTPException(
            status_code=exc.status_code,
            detail=exc.args,
        ) from None

    # Wait for these for a new run because the are set only at commit time
    run_id = await run.awaitable_attrs.run_id
    created = await run.awaitable_attrs.created

    rai = await run.awaitable_attrs.run_agent_input

    return models.AGUI_Run(
        room_id=room_id,
        thread_id=thread_id,
        parent_run_id=parent_run_id,
        run_id=run_id,
        created=created,
        run_input=rai.to_agui_model() if rai is not None else None,
        events=[event.to_agui_model() for event in await run.list_events()],
        metadata=models.AGUI_RunMetadata.from_run_meta(
            a_run_meta=await run.awaitable_attrs.run_metadata,
        ),
    )


@util.logfire_span("POST /v1/rooms/{room_id}/agui/{thread_id}/meta")
@router.post("/v1/rooms/{room_id}/agui/{thread_id}/meta")
async def post_room_agui_thread_id_meta(
    room_id: str,
    thread_id: pydantic.UUID4,
    new_metadata: models.AGUI_ThreadMetadata,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> fastapi.Response:
    """Update metadata for a thread within the given room

    If an empty dict is passed, erase any existing metadata.

    Returns an HTTP 205 (Reset Content) on success.
    """
    thread_id = str(thread_id)
    the_logger.debug(loggers.AGUI_POST_ROOM_THREAD_META)

    user_name = the_user_claims.get("preferred_username", "<unknown>")
    _room_config = await _check_user_in_room(
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )

    new_md_dict = {
        key: value
        for key, value in new_metadata.model_dump().items()
        if value is not None
    }

    try:
        await the_threads.update_thread_metadata(
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
            thread_metadata=new_md_dict or None,
        )

    except agui.AGUI_Exception as exc:
        raise fastapi.HTTPException(
            status_code=exc.status_code,
            detail=exc.args,
        ) from None

    return fastapi.Response(status_code=205)


@util.logfire_span("POST /v1/rooms/{room_id}/agui/{thread_id}/labels")
@router.post("/v1/rooms/{room_id}/agui/{thread_id}/labels")
async def post_room_agui_thread_id_labels(
    room_id: str,
    thread_id: pydantic.UUID4,
    new_labels: models.AGUI_SetThreadLabelsRequest,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> models.AGUI_Thread:
    """Replace the labels carried by a thread within the given room

    Assignment is open to any user who can reach the thread; only the
    catalogue itself (see 'views.labels') is administrator-gated. An ID
    naming no label is a 404 -- assigning never coins a label.
    """
    thread_id = str(thread_id)
    the_logger.debug(loggers.AGUI_POST_ROOM_THREAD_LABELS)

    user_name = the_user_claims.get("preferred_username", "<unknown>")
    _room_config = await _check_user_in_room(
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )

    try:
        thread = await the_threads.set_thread_labels(
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
            label_ids=new_labels.label_ids,
        )

    except agui.AGUI_Exception as exc:
        raise fastapi.HTTPException(
            status_code=exc.status_code,
            detail=exc.args,
        ) from None

    # Returning the thread rather than a 205: the caller needs the label
    # objects back to repaint its chips, and it has only sent IDs.
    return models.AGUI_Thread.from_thread(
        a_thread=thread,
        a_thread_meta=models.AGUI_ThreadMetadata.from_thread_meta(
            await thread.awaitable_attrs.thread_metadata,
        ),
        a_thread_runs=None,
        a_thread_labels=await thread.awaitable_attrs.labels,
    )


@util.logfire_span("DELETE /v1/rooms/{room_id}/agui/{thread_id}")
@router.delete("/v1/rooms/{room_id}/agui/{thread_id}")
async def delete_room_agui_thread_id(
    room_id: str,
    thread_id: pydantic.UUID4,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> fastapi.Response:
    """Delete an AGUI thread within the given room"""
    thread_id = str(thread_id)
    the_logger.debug(loggers.AGUI_DELETE_ROOM_THREAD)

    user_name = the_user_claims.get("preferred_username", "<unknown>")
    _room_config = await _check_user_in_room(
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )
    try:
        await the_threads.delete_thread(
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
        )

    except agui.AGUI_Exception as exc:
        raise fastapi.HTTPException(
            status_code=exc.status_code,
            detail=exc.args,
        ) from None

    return fastapi.Response(
        status_code=204,
    )


async def save_thread_run_events(
    sqla_engine,
    event_list,
    user_name: str,
    room_id: str,
    thread_id: str,
    run_id: str,
):
    """Save the run events to the database.

    This function needs to build its own session, because the one bound
    to the request lifetime in the `the_threads` dependency might have
    been closed (e.g., with an early connection reset).
    """
    async with sqla_asyncio.AsyncSession(bind=sqla_engine) as session:
        the_threads = agui_persistence.ThreadStorage(session)

        # This helper owns the session, so it owns the commit: the
        # storage method no longer commits on its own.
        async with session.begin():
            await the_threads.save_run_events(
                events=event_list,
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
            )


async def _save_event(
    sqla_engine,
    event,
    event_index,
    user_name,
    room_id,
    thread_id,
    run_id,
) -> bool:
    """Save one event of a run, returning whether the save succeeded

    A failed save is logged:  the live client still gets the event.
    """
    try:
        await agui_persistence.save_single_event(
            sqla_engine,
            event=event,
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
            run_id=run_id,
        )
    except sqla_exc.SQLAlchemyError as sa_exc:
        logfire.error(
            "Error saving event {event_index}: {error_message}",
            event_index=event_index,
            error_message=str(sa_exc),
        )
        return False

    return True


async def drive_llm_stream(
    llm_stream,
    sqla_engine,
    event_queue: asyncio.Queue,
    user_name: str,
    room_id: str,
    thread_id: str,
    run_id: str,
    *,
    messages: list[agui_core.Message] = (),
    title_agent_config: config_agents.AgentConfig | None = None,
    label_agent_config: config_agents.AgentConfig | None = None,
):
    """Primary consumer of LLM event stream

    Always runs to completion.

    Events are pushed to the queue (for the live SSE client) and
    saved to the database incrementally (for reconnect).

    The run's terminal event reaches the queue only once it is saved,
    which marks the run finished in the same transaction, so that a
    client reacting to that event finds the run finished.  If that save
    fails, the terminal event waits for 'finish_run'.
    """
    with logfire.span(
        "AG-UI event stream: {room_id}/{thread_id}/{run_id}",
        room_id=room_id,
        thread_id=thread_id,
        run_id=run_id,
    ):
        event_list = []
        error_message = None
        status = None
        event_index = 0
        finished = False
        held_terminal = None
        try:
            async for event in llm_stream:
                event_list.append(event)

                if event.type not in agui_sse_delivery.TERMINAL_EVENT_TYPES:
                    await event_queue.put(event)
                    await _save_event(
                        sqla_engine,
                        event,
                        event_index,
                        user_name=user_name,
                        room_id=room_id,
                        thread_id=thread_id,
                        run_id=run_id,
                    )

                elif await _save_event(
                    sqla_engine,
                    event,
                    event_index,
                    user_name=user_name,
                    room_id=room_id,
                    thread_id=thread_id,
                    run_id=run_id,
                ):
                    finished = True
                    await event_queue.put(event)
                    await agui_persistence.index_run_text(
                        sqla_engine,
                        user_name=user_name,
                        room_id=room_id,
                        thread_id=thread_id,
                        run_id=run_id,
                    )

                else:
                    held_terminal = event

                event_index += 1
        finally:
            try:
                if not finished:
                    await agui_persistence.finish_run(
                        sqla_engine,
                        user_name=user_name,
                        room_id=room_id,
                        thread_id=thread_id,
                        run_id=run_id,
                    )
            except sqla_exc.SQLAlchemyError as sa_exc:
                logfire.error(
                    "Error finishing run: {error_message}",
                    error_message=str(sa_exc),
                )
                raise
            finally:
                if held_terminal is not None:
                    await event_queue.put(held_terminal)

                await event_queue.put(None)  # sentinel

            if event_list:
                last = event_list[-1]

                if last.type == agui_core.EventType.RUN_FINISHED:
                    status = "FINISHED"

                elif last.type == agui_core.EventType.RUN_ERROR:
                    status = "ERROR"
                    error_message = last.message

                else:
                    status = "UNKNOWN"
            else:
                status = "EMPTY"

            if error_message:
                logfire.error(
                    "Stream error: {error_message}",
                    error_message=error_message,
                )
            else:
                logfire.info("Stream status: {status}", status=status)

            if status == "FINISHED":
                await _after_finished_run(
                    title_agent_config=title_agent_config,
                    label_agent_config=label_agent_config,
                    threads_engine=sqla_engine,
                    room_id=room_id,
                    thread_id=thread_id,
                    user_name=user_name,
                    messages=messages,
                    event_list=event_list,
                )


async def _after_finished_run(
    *,
    title_agent_config: config_agents.AgentConfig | None,
    label_agent_config: config_agents.AgentConfig | None,
    threads_engine: sqla_asyncio.AsyncEngine,
    room_id: str,
    thread_id: str,
    user_name: str,
    messages: list[agui_core.Message] = (),
    event_list: list[agui_core.Event] = (),
):
    """Name and label the thread, side by side.

    Both run after the stream's sentinel, so neither delays the reply;
    gathering them only finishes the thread sooner. Each helper logs and
    swallows its own failure, so one cannot cancel the other.
    """
    pending = []

    if title_agent_config is not None:
        pending.append(
            titles.maybe_generate_title(
                title_agent_config=title_agent_config,
                threads_engine=threads_engine,
                room_id=room_id,
                thread_id=thread_id,
                user_name=user_name,
                messages=list(messages),
                event_list=list(event_list),
            )
        )

    if label_agent_config is not None:
        pending.append(
            labels.maybe_apply_labels(
                label_agent_config=label_agent_config,
                threads_engine=threads_engine,
                room_id=room_id,
                thread_id=thread_id,
                user_name=user_name,
                messages=list(messages),
                event_list=list(event_list),
            )
        )

    await asyncio.gather(*pending)


async def stream_llm_events(event_queue: asyncio.Queue):
    """Read/yield events from queue

    Stop if client disconnects.
    """
    while True:
        event = await event_queue.get()
        if event is None:
            break
        yield event


async def init_agent_stream(
    *,
    agui_adapter: ai_ag_ui.AGUIAdapter,
    run_stream_kwargs: dict,
    delivery: config_sse_delivery.SSEDeliveryConfig,
    **drive_kwargs,
):
    w_final_state = agui_sse_delivery.with_final_state(
        stream=agui_adapter.run_stream(**run_stream_kwargs),
        deps=run_stream_kwargs.get("deps"),
    )
    delivered = agui_sse_delivery.apply_delivery_strategy(
        w_final_state, delivery
    )
    async with contextlib.aclosing(delivered):
        await drive_llm_stream(llm_stream=delivered, **drive_kwargs)


_DELIVERY_PROP = "agui_sse_delivery"


def _resolve_delivery(
    forwarded_props,
    profiles: config_sse_delivery.SSEDeliveryProfilesConfig | None,
    room_config: config_rooms.RoomConfig,
) -> config_sse_delivery.SSEDeliveryConfig:
    """Delivery for one run: the request-named profile, else the room's.

    The request may carry a profile name in 'forwardedProps': either the
    bare name, or under the 'delivery' key of a mapping.  Non-string,
    unknown, or absent names fall back to the room's effective delivery
    (its named profile, else the installation's default, else 'message');
    they are never an error.
    """
    if isinstance(forwarded_props, dict):
        delivery_name = forwarded_props.get(_DELIVERY_PROP)
    else:
        delivery_name = forwarded_props

    delivery = (
        profiles.get(delivery_name)
        if profiles is not None and isinstance(delivery_name, str)
        else None
    )

    if delivery is None:
        delivery = room_config.effective_agui_sse_delivery

    return delivery


def parse_last_event_id(header_value: str | None):
    """Parse a ``Last-Event-ID`` header value.

    Expected format: ``{run_id}:{event_index}``

    Returns ``(run_id, event_index)`` or ``None`` if the header is
    absent or malformed.
    """
    if header_value is None:
        return None

    parts = header_value.rsplit(":", 1)
    if len(parts) != 2:
        return None

    try:
        return parts[0], int(parts[1])
    except ValueError:
        return None


async def _with_parent_messages(
    run_input: agui_core.RunAgentInput,
    *,
    sqla_engine: sqla_asyncio.AsyncEngine,
    user_name: str,
    room_id: str,
) -> agui_core.RunAgentInput:
    """Return 'run_input', with its parent's messages prepended if missing

    If any message in 'run_input' is among the parent's messages, the
    client sent its history:  return 'run_input' unchanged.  Otherwise,
    return a copy with the parent's messages prepended.

    Raises:

    - 'fastapi.HTTPException' if the parent's messages cannot be rebuilt.
    """
    try:
        async with sqla_asyncio.AsyncSession(bind=sqla_engine) as session:
            parent_messages = await agui_persistence.ThreadStorage(
                session
            ).get_parent_messages(
                user_name=user_name,
                room_id=room_id,
                thread_id=run_input.thread_id,
                run_id=run_input.run_id,
            )

    except agui.AGUI_Exception as exc:
        raise fastapi.HTTPException(
            status_code=exc.status_code,
            detail=exc.args,
        ) from None

    parent_ids = {message.id for message in parent_messages}

    if parent_ids and parent_ids.isdisjoint(
        message.id for message in run_input.messages
    ):
        run_input = run_input.model_copy(
            update={"messages": parent_messages + run_input.messages},
        )

    return run_input


@util.logfire_span("POST /v1/rooms/{room_id}/agui/{thread_id}/{run_id}")
@router.post("/v1/rooms/{room_id}/agui/{thread_id}/{run_id}")
async def post_room_agui_thread_id_run_id(
    request: fastapi.Request,
    room_id: str,
    thread_id: pydantic.UUID4,
    run_id: pydantic.UUID4,
    the_installation: installation.Installation = depend_the_installation,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> responses.StreamingResponse:
    """Execute an AGUI run

    Stream AGUI events in the response.

    The request body may carry only the run's new messages:  if so,
    the handler prepends the parent run's messages, rebuilt from its
    stored input and events.

    If the request includes a ``Last-Event-ID`` header, the handler
    reconnects to an existing (possibly still in-progress) run by
    replaying persisted events from the database.
    """
    thread_id: str = str(thread_id)
    run_id: str = str(run_id)
    the_logger.debug(loggers.AGUI_POST_ROOM_THREAD_RUN)

    user_name = the_user_claims.get("preferred_username", "<unknown>")

    # --- SSE Reconnect path ---
    last_event_id = parse_last_event_id(
        request.headers.get("last-event-id"),
    )

    if last_event_id is not None:
        _, after_index = last_event_id

        await _check_user_in_room(
            room_id=room_id,
            the_installation=the_installation,
            the_room_authz=the_room_authz,
            the_user_claims=the_user_claims,
            the_logger=the_logger,
        )

        # This adapter is only used to encode the stream from the database:
        # it doesn't need an 'agent' or a 'run_input' for that job.
        agui_adapter = ai_ag_ui.AGUIAdapter(
            agent=None,
            run_input=None,
            accept=request.headers.get("accept"),
        )

        db_event_stream = streaming_views.stream_from_db(
            request.state.threads_engine,
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
            run_id=run_id,
            after_index=after_index,
        )

        sse_stream = agui_adapter.encode_stream(db_event_stream)

        w_ids_stream = streaming_views.add_sse_event_ids(
            sse_stream,
            run_id=run_id,
            start_index=after_index + 1,
        )

        w_keepalive_stream = streaming_views.stream_sse_with_keepalive(
            w_ids_stream,
            request=request,
            log_info=logfire.info,
        )

        return responses.StreamingResponse(
            w_keepalive_stream,
            media_type=agui_adapter.accept,
            headers=streaming_views.HEADERS_DO_NOT_BUFFER_SSE,
        )

    # --- Normal (first-connect) path ---
    user, agent = await _check_user_room_agent(
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )

    agui_adapter = await ai_ag_ui.AGUIAdapter.from_request(
        request=request,
        agent=agent,
    )

    # Ensure IDs in request body match the checked URL path IDs.
    # The values must match the ones minted / serialized earlier
    # by us *exactly*: client must return them verbatim.  See #1325.
    run_input = agui_adapter.run_input

    if thread_id != run_input.thread_id or run_id != run_input.run_id:
        raise fastapi.HTTPException(
            status_code=400,
            detail="Invalid run input",
        )

    agui_adapter.run_input = await _with_parent_messages(
        run_input,
        sqla_engine=request.state.threads_engine,
        user_name=user_name,
        room_id=room_id,
    )

    agent_deps = await the_installation.get_agent_deps_for_room(
        room_id=room_id,
        user=user,
        run_agent_input=agui_adapter.run_input,
        thread_persistence_engine=request.state.threads_engine,
        the_logger=the_logger,
    )

    for fixup in config_agui.RUN_INPUT_FIXUPS:
        agui_adapter.run_input = fixup(
            run_input=agui_adapter.run_input,
            request=request,
            agent_deps=agent_deps,
        )

    try:
        async with sqla_asyncio.AsyncSession(
            bind=request.state.threads_engine,
        ) as session:
            async with session.begin():
                await agui_persistence.ThreadStorage(session).add_run_input(
                    user_name=user_name,
                    room_id=room_id,
                    thread_id=thread_id,
                    run_id=run_id,
                    run_input=agui_adapter.run_input,
                )

    except agui.AGUI_Exception as exc:
        raise fastapi.HTTPException(
            status_code=exc.status_code,
            detail=exc.args,
        ) from None

    room_config = await the_installation.get_room_config(
        room_id=room_id,
        user=the_user_claims,
    )

    # The SSE delivery policy: a profile named by the client in
    # 'run_input.forwarded_props', else the room's effective policy.
    delivery = _resolve_delivery(
        agui_adapter.run_input.forwarded_props,
        the_installation._config.sse_delivery,
        room_config,
    )

    # We use an unbounded queue here, so that the 'drive_llm_stream'
    # task completes even when the SSE stream gets cancelled due to a
    # client disconnect, thereby permitting the client to see the
    # completed run after reconnecting.
    event_queue = asyncio.Queue()

    # Drive the LLM stream in a background task, in order to save
    # the thread persistence and usage at the end.
    title_agent_config = the_installation.get_title_agent_config()
    label_agent_config = the_installation.get_label_agent_config()

    bg_tasks = request.app.state.agui_background_tasks
    task = asyncio.create_task(
        init_agent_stream(
            agui_adapter=agui_adapter,
            run_stream_kwargs=dict(
                deps=agent_deps,
                conversation_id=thread_id,
                on_complete=functools.partial(
                    agui_persistence.capture_usage_after_stream,
                    sqla_engine=request.state.threads_engine,
                    user_name=user_name,
                    room_id=room_id,
                    thread_id=thread_id,
                    run_id=run_id,
                ),
            ),
            sqla_engine=request.state.threads_engine,
            event_queue=event_queue,
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
            run_id=run_id,
            title_agent_config=title_agent_config,
            messages=agui_adapter.run_input.messages,
            delivery=delivery,
            label_agent_config=label_agent_config,
        )
    )
    bg_tasks.add(task)
    task.add_done_callback(bg_tasks.discard)

    # Stream events to the client from the queue, as pushed from
    # the driver.
    sse_stream = agui_adapter.encode_stream(
        stream_llm_events(event_queue),
    )

    # Inject SSE event IDs for reconnect support
    w_ids_stream = streaming_views.add_sse_event_ids(
        sse_stream,
        run_id=run_id,
    )

    # Wrap the response stream w/ keepalives, cancellation detection
    w_keepalive_stream = streaming_views.stream_sse_with_keepalive(
        w_ids_stream,
        request=request,
        log_info=logfire.info,
    )

    return responses.StreamingResponse(
        w_keepalive_stream,
        media_type=agui_adapter.accept,
        headers=streaming_views.HEADERS_DO_NOT_BUFFER_SSE,
    )


@util.logfire_span("POST /v1/rooms/{room_id}/agui/{thread_id}/{run_id}/meta")
@router.post("/v1/rooms/{room_id}/agui/{thread_id}/{run_id}/meta")
async def post_room_agui_thread_id_run_id_meta(
    room_id: str,
    thread_id: pydantic.UUID4,
    run_id: pydantic.UUID4,
    new_metadata: models.AGUI_RunMetadata,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> fastapi.Response:
    """Update metadata for a thread within the given room

    If an empty dict is passed, erase any existing metadata.

    Returns an HTTP 205 (Reset Content) on success.
    """
    thread_id = str(thread_id)
    run_id = str(run_id)
    the_logger.debug(loggers.AGUI_POST_ROOM_THREAD_RUN_META)

    user_name = the_user_claims.get("preferred_username", "<unknown>")
    _room_config = await _check_user_in_room(
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )

    new_md_dict = {
        key: value
        for key, value in new_metadata.model_dump().items()
        if value is not None
    }

    try:
        await the_threads.update_run_metadata(
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
            run_id=run_id,
            run_metadata=new_md_dict,
        )

    except agui.AGUI_Exception as exc:
        raise fastapi.HTTPException(
            status_code=exc.status_code,
            detail=exc.args,
        ) from None

    return fastapi.Response(status_code=205)


@util.logfire_span("GET /v1/rooms/{room_id}/agui/{thread_id}/{run_id}/usage")
@router.get("/v1/rooms/{room_id}/agui/{thread_id}/{run_id}/usage")
async def get_room_agui_thread_id_run_id_usage(
    room_id: str,
    thread_id: pydantic.UUID4,
    run_id: pydantic.UUID4,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> models.AGUI_RunUsage | None:
    """Return a run's usage without the rest of the run.

    The same record the run detail carries, for a client that has just
    driven the run and wants its final input size without re-fetching
    every event. Null when the run recorded no usage -- it never
    reached the model -- which a client should fall back across rather
    than treat as an error.
    """
    thread_id = str(thread_id)
    run_id = str(run_id)
    the_logger.debug(loggers.AGUI_GET_ROOM_THREAD_RUN_USAGE)

    user_name = the_user_claims.get("preferred_username", "<unknown>")
    _room_config = await _check_user_in_room(
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )

    try:
        usage = await the_threads.get_run_usage(
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
            run_id=run_id,
        )

    except agui.AGUI_Exception as exc:
        raise fastapi.HTTPException(
            status_code=exc.status_code,
            detail=exc.args,
        ) from None

    return models.AGUI_RunUsage.from_tuple(usage.as_tuple()) if usage else None


@util.logfire_span(
    "GET /v1/rooms/{room_id}/agui/{thread_id}/{run_id}/feedback"
)
@router.get("/v1/rooms/{room_id}/agui/{thread_id}/{run_id}/feedback")
async def get_room_agui_thread_id_run_id_feedback(
    room_id: str,
    thread_id: pydantic.UUID4,
    run_id: pydantic.UUID4,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> models.AGUI_RunFeedback | None:
    """Retrieve feedback for a run"""
    thread_id = str(thread_id)
    run_id = str(run_id)
    the_logger.debug(loggers.AGUI_GET_ROOM_THREAD_RUN_FEEDBACK)

    user_name = the_user_claims.get("preferred_username", "<unknown>")
    _room_config = await _check_user_in_room(
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )

    try:
        run_feedback = await the_threads.get_run_feedback(
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
            run_id=run_id,
        )

    except agui.AGUI_Exception as exc:
        raise fastapi.HTTPException(
            status_code=exc.status_code,
            detail=exc.args,
        ) from None

    if run_feedback is not None:
        return models.AGUI_RunFeedback(
            feedback=run_feedback.feedback,
            reason=run_feedback.reason,
        )
    else:
        return models.AGUI_RunFeedback(
            feedback=None,
            reason=None,
        )


@util.logfire_span(
    "POST /v1/rooms/{room_id}/agui/{thread_id}/{run_id}/feedback"
)
@router.post("/v1/rooms/{room_id}/agui/{thread_id}/{run_id}/feedback")
async def post_room_agui_thread_id_run_id_feedback(
    room_id: str,
    thread_id: pydantic.UUID4,
    run_id: pydantic.UUID4,
    new_feedback: models.AGUI_RunFeedback,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> fastapi.Response:
    """Add / update feedback for a run

    Return an HTTP 205 (Reset Content) on success.
    """
    thread_id = str(thread_id)
    run_id = str(run_id)
    the_logger.debug(loggers.AGUI_POST_ROOM_THREAD_RUN_FEEDBACK)

    user_name = the_user_claims.get("preferred_username", "<unknown>")
    _room_config = await _check_user_in_room(
        room_id=room_id,
        the_installation=the_installation,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )

    try:
        await the_threads.save_run_feedback(
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
            run_id=run_id,
            feedback=new_feedback.feedback,
            reason=new_feedback.reason,
        )

    except agui.AGUI_Exception as exc:
        raise fastapi.HTTPException(
            status_code=exc.status_code,
            detail=exc.args,
        ) from None

    return fastapi.Response(status_code=205)


@util.logfire_span("POST /v1/agui/feedback")
@router.post("/v1/agui/feedback")
async def post_agui_recent_feedback(
    query_terms: models.AGUI_FeedbackQueryTerms,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> list[models.AGUI_RunFeedback]:
    """Retrieve recent feedback for runs"""
    the_logger.debug(loggers.AGUI_POST_RECENT_FEEDBACK)

    recent_feedback = await the_threads.list_recent_run_feedback(
        **query_terms.as_dict,
    )

    return [
        models.AGUI_RunFeedback(
            feedback=run_feedback.feedback,
            reason=run_feedback.reason,
        )
        for run_feedback in recent_feedback
    ]


@util.logfire_span("POST /v1/agui/feedback/rooms/{room_id}")
@router.post("/v1/agui/feedback/rooms/{room_id}")
async def post_agui_recent_room_feedback(
    room_id: str,
    query_terms: models.AGUI_FeedbackQueryTerms,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> list[models.AGUI_RunFeedback]:
    """Retrieve recent feedback for runs in a room"""
    the_logger.debug(loggers.AGUI_POST_RECENT_ROOM_FEEDBACK)

    recent_feedback = await the_threads.list_recent_run_feedback(
        room_id=room_id,
        **query_terms.as_dict,
    )

    return [
        models.AGUI_RunFeedback(
            feedback=run_feedback.feedback,
            reason=run_feedback.reason,
        )
        for run_feedback in recent_feedback
    ]


@util.logfire_span("POST /v1/agui/feedback/user/{user_name}")
@router.post("/v1/agui/feedback/user/{user_name}")
async def post_agui_recent_user_feedback(
    user_name: str,
    query_terms: models.AGUI_FeedbackQueryTerms,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> list[models.AGUI_RunFeedback]:
    """Retrieve recent feedback for runs made by a user"""
    the_logger.debug(loggers.AGUI_POST_RECENT_USER_FEEDBACK)

    recent_feedback = await the_threads.list_recent_run_feedback(
        user_name=user_name,
        **query_terms.as_dict,
    )

    return [
        models.AGUI_RunFeedback(
            feedback=run_feedback.feedback,
            reason=run_feedback.reason,
        )
        for run_feedback in recent_feedback
    ]


@util.logfire_span("POST /v1/agui/feedback/review")
@router.post("/v1/agui/feedback/review")
async def post_agui_review_recent_feedback(
    review: models.AGUI_RunFeedbackReview,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> models.AGUI_RunFeedbackHistoryEntry:
    """Retrieve recent feedback for runs"""
    the_logger.debug(loggers.AGUI_POST_REVIEW_RECENT_FEEDBACK)

    review_entry = await the_threads.review_run_feedback(
        user_name=review.user_name,
        room_id=review.room_id,
        thread_id=str(review.thread_id),
        run_id=str(review.run_id),
        note=review.note,
    )

    return models.AGUI_RunFeedbackHistoryEntry(
        status=review_entry.status,
        note=review_entry.note,
    )


@util.logfire_span("POST /v1/agui/feedback/resolve")
@router.post("/v1/agui/feedback/resolve")
async def post_agui_resolve_recent_feedback(
    resolution: models.AGUI_RunFeedbackReview,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> models.AGUI_RunFeedbackHistoryEntry:
    """Retrieve recent feedback for runs"""
    the_logger.debug(loggers.AGUI_POST_RESOLVE_RECENT_FEEDBACK)

    resolution_entry = await the_threads.resolve_run_feedback(
        user_name=resolution.user_name,
        room_id=resolution.room_id,
        thread_id=str(resolution.thread_id),
        run_id=str(resolution.run_id),
        note=resolution.note,
    )

    return models.AGUI_RunFeedbackHistoryEntry(
        status=resolution_entry.status,
        note=resolution_entry.note,
    )
