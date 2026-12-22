from __future__ import annotations

import collections.abc
import contextlib
import datetime
import typing

import logfire
from ag_ui import core as agui_core
from sqlalchemy import exc as sqla_exc
from sqlalchemy import sql as sqla_sql
from sqlalchemy.ext import asyncio as sqla_asyncio

from soliplex import agui
from soliplex.agui import parser as agui_parser
from soliplex.agui import persistence as agui_persistence
from soliplex.agui import schema as agui_schema
from soliplex.agui import sse_delivery as agui_sse_delivery
from soliplex.agui import text_search as agui_text_search
from soliplex.agui import util as agui_util

FeedbackReviewStatus = agui.FeedbackReviewStatus


class NoFeedbackFound(ValueError):
    def __init__(self, run_id: str):
        self.run_id = run_id
        super().__init__(f"No feed back found for run: {run_id}")


def _as_utc(value: datetime.datetime) -> datetime.datetime:
    """Re-tag a naive SQLite-read timestamp as UTC.

    The backend writes UTC, but SQLite stores no timezone and SQLAlchemy
    returns naive datetimes on read. Without re-tagging, FastAPI would
    serialize the value with no offset and clients would parse it as
    local time.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.UTC)
    return value


# A run's activity time is its finish, or -- while unfinished -- its
# start; the latest such time across the selected runs.
_LAST_ACTIVITY = sqla_sql.func.max(
    sqla_sql.func.coalesce(
        agui_schema.Run.finished,
        agui_schema.Run.created,
    )
)

_LIKE_ESCAPE = "\\"


def _like_escape(value: str) -> str:
    """Neutralise LIKE's wildcards in a user-supplied search term.

    Without this, searching for '100%' matches every thread, '_' matches
    any single character, and a trailing backslash makes the pattern
    unparseable. The backslash pass has to come first, or it would
    escape the escapes added after it.
    """
    for char in (_LIKE_ESCAPE, "%", "_"):
        value = value.replace(char, _LIKE_ESCAPE + char)
    return value


def _name_key(name: str) -> str:
    """Fold a label name to its case-insensitive key.

    'str.lower' rather than 'str.casefold': the clients fold with
    JavaScript/Dart 'toLowerCase', and casefold disagrees with those on
    characters such as 'ss', which would let a name look free in the
    autocomplete and then collide on save.
    """
    return name.lower()


# SQLite's built-in 'lower()' folds only ASCII, so on SQLite the name
# search calls this Python fold instead, registered on the connection.
_SQLITE_LOWER = "soliplex_lower"


def _sqlite_lower(value: str | None) -> str | None:
    return None if value is None else value.lower()


async def _name_fold(session):
    """Return the SQL function that folds a name as 'str.lower' does.

    On PostgreSQL that is 'lower()', which folds by the database's
    'LC_CTYPE': under the 'C' or 'POSIX' locale it folds only ASCII, as
    SQLite's built-in does, so a non-ASCII search is then case-sensitive.
    """
    connection = await session.connection()

    if connection.dialect.name != "sqlite":
        return sqla_sql.func.lower

    raw = await connection.get_raw_connection()
    await raw.driver_connection.create_function(
        _SQLITE_LOWER, 1, _sqlite_lower, deterministic=True
    )
    return getattr(sqla_sql.func, _SQLITE_LOWER)


class ThreadStorage(agui.ThreadStorage):
    def __init__(self, session: sqla_asyncio.AsyncSession):
        self._session = session

    @property
    @contextlib.asynccontextmanager
    async def session(self):
        # Yield the caller-owned session as-is: the session owner (a
        # FastAPI dependency, CLI context manager, or streaming helper)
        # owns the transaction boundary and commits the unit of work
        # exactly once. Methods here never open their own transaction or
        # commit, so callers -- and tests -- need no interleaved commits.
        yield self._session

    async def _find_user_thread(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        session,
    ):
        query = (
            sqla_sql.select(agui_schema.Thread)
            .where(agui_schema.Thread.user_name == user_name)
            .where(agui_schema.Thread.thread_id == thread_id)
        )
        thread = (await session.scalars(query)).first()

        if thread is None:
            raise agui.UnknownThread(user_name, thread_id)

        t_room_id = await thread.awaitable_attrs.room_id

        if t_room_id != room_id:
            raise agui.ThreadRoomMismatch(room_id, t_room_id)

        return thread

    async def _find_thread_run(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
        session,
        exc_type=agui.UnknownRun,
    ):
        thread = await self._find_user_thread(
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
            session=session,
        )
        for run in await thread.awaitable_attrs.runs:
            if run.run_id == run_id:
                return run

        raise exc_type(run_id)

    async def list_user_threads(
        self,
        *,
        user_name: str,
        room_id: str = None,
    ) -> list[agui_schema.Thread]:
        async with self.session as session:
            query = sqla_sql.select(agui_schema.Thread).where(
                agui_schema.Thread.user_name == user_name
            )
            if room_id is not None:
                query = query.where(agui_schema.Thread.room_id == room_id)
            result = await session.scalars(query)
        return result

    async def list_user_threads_page(
        self,
        *,
        user_name: str,
        room_ids: list[str],
        limit: int,
        after: agui.ThreadPagePosition | None = None,
        label_ids: list[int] = None,
        unlabeled: bool = False,
        text_query: str = None,
    ) -> tuple[
        list[tuple[agui_schema.Thread, datetime.datetime]],
        agui.ThreadPagePosition | None,
    ]:
        room_ids = list(room_ids)

        if not room_ids:
            # No accessible rooms: short-circuit rather than emitting an
            # 'IN ()', which SQLAlchemy warns about and which reads as
            # "unfiltered" to anyone skimming the SQL.
            return [], None

        async with self.session as session:
            # One row per thread: a grouped subquery rather than joining
            # runs directly, which would multiply each thread by its run
            # count and corrupt LIMIT.
            thread_activity = (
                sqla_sql.select(
                    agui_schema.Run.thread_id_.label("thread_id_"),
                    _LAST_ACTIVITY.label("last_activity"),
                )
                .join(agui_schema.Run.thread)
                .where(agui_schema.Thread.user_name == user_name)
                .group_by(agui_schema.Run.thread_id_)
                .subquery()
            )

            # A thread with no runs yet is as recent as its creation.
            activity = sqla_sql.func.coalesce(
                thread_activity.c.last_activity,
                agui_schema.Thread.created,
            )

            query = (
                sqla_sql.select(agui_schema.Thread, activity)
                .outerjoin(
                    thread_activity,
                    thread_activity.c.thread_id_ == agui_schema.Thread.id_,
                )
                .where(agui_schema.Thread.user_name == user_name)
                .where(agui_schema.Thread.room_id.in_(room_ids))
            )

            def carries(*conditions):
                # A semi-join, not 'JOIN ... DISTINCT': joining the
                # association multiplies a thread by however many of the
                # requested labels it carries, which corrupts LIMIT. The
                # usual 'DISTINCT' repair does not fit either --
                # PostgreSQL requires every ORDER BY expression in the
                # select list, and the ordering below is a computed one.
                # EXISTS multiplies nothing.
                return (
                    sqla_sql.select(sqla_sql.literal(1))
                    .select_from(agui_schema.ThreadLabel)
                    .where(
                        agui_schema.ThreadLabel.thread_id_
                        == agui_schema.Thread.id_,
                        *conditions,
                    )
                    # Correlate explicitly: left to itself SQLAlchemy
                    # correlates away every table the outer query also
                    # selects from, which can leave the subquery with no
                    # FROM clause at all.
                    .correlate(agui_schema.Thread)
                    .exists()
                )

            # Both read as alternatives, so passing both widens rather
            # than narrows: carrying one of the labels, *or* none at all.
            label_filters = []
            if label_ids:
                label_filters.append(
                    carries(
                        agui_schema.ThreadLabel.label_id_.in_(label_ids),
                    )
                )
            if unlabeled:
                label_filters.append(~carries())
            if label_filters:
                query = query.where(sqla_sql.or_(*label_filters))

            if text_query:
                # Correlated rather than joined to 'thread_metadata',
                # which is optional: a never-titled thread has no row,
                # and must still appear in an unfiltered listing.
                fold = await _name_fold(session)
                pattern = f"%{_like_escape(text_query).lower()}%"
                text_matches = [
                    sqla_sql.select(sqla_sql.literal(1))
                    .select_from(agui_schema.ThreadMetadata)
                    .where(
                        agui_schema.ThreadMetadata.thread_id_
                        == agui_schema.Thread.id_,
                        fold(agui_schema.ThreadMetadata.name).like(
                            pattern, escape=_LIKE_ESCAPE
                        ),
                    )
                    .correlate(agui_schema.Thread)
                    .exists()
                ]

                connection = await session.connection()
                if agui_text_search.supports_text_search(
                    connection.dialect.name
                ):
                    text_matches.append(
                        agui_text_search.matches_clause(text_query)
                    )

                query = query.where(sqla_sql.or_(*text_matches))

            if after is not None:
                # Strictly past the previous page's last thread in the
                # same order the page is sorted in; spelled out rather
                # than as a row-value comparison, which not every
                # backend supports.
                query = query.where(
                    sqla_sql.or_(
                        activity < after.last_activity,
                        sqla_sql.and_(
                            activity == after.last_activity,
                            agui_schema.Thread.thread_id < after.thread_id,
                        ),
                    )
                )

            # One row past the page says whether another page follows,
            # without a separate count.
            query = query.order_by(
                activity.desc(),
                agui_schema.Thread.thread_id.desc(),
            ).limit(limit + 1)

            rows = [
                (a_thread, _as_utc(last_activity))
                for a_thread, last_activity in (
                    await session.execute(query)
                ).all()
            ]

        if len(rows) <= limit:
            return rows, None

        rows = rows[:limit]
        last_thread, last_activity = rows[-1]
        return rows, agui.ThreadPagePosition(
            last_activity=last_activity,
            thread_id=last_thread.thread_id,
        )

    async def get_thread(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
    ) -> agui_schema.Thread:
        async with self.session as session:
            result = await self._find_user_thread(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                session=session,
            )

        return result

    async def get_room_last_activity(
        self,
        *,
        user_name: str,
        room_id: str,
    ) -> datetime.datetime | None:
        async with self.session as session:
            query = (
                sqla_sql.select(_LAST_ACTIVITY)
                .join(agui_schema.Run.thread)
                .where(agui_schema.Thread.user_name == user_name)
                .where(agui_schema.Thread.room_id == room_id)
            )
            result = await session.scalar(query)
        return _as_utc(result) if result is not None else None

    async def get_rooms_last_activity(
        self,
        *,
        user_name: str,
    ) -> dict[str, datetime.datetime]:
        async with self.session as session:
            query = (
                sqla_sql.select(agui_schema.Thread.room_id, _LAST_ACTIVITY)
                .join(agui_schema.Run.thread)
                .where(agui_schema.Thread.user_name == user_name)
                .group_by(agui_schema.Thread.room_id)
            )
            rows = (await session.execute(query)).all()
        return {room_id: _as_utc(activity) for room_id, activity in rows}

    async def get_threads_last_activity(
        self,
        *,
        user_name: str,
        room_id: str,
    ) -> dict[str, datetime.datetime]:
        async with self.session as session:
            query = (
                sqla_sql.select(agui_schema.Thread.thread_id, _LAST_ACTIVITY)
                .join(agui_schema.Run.thread)
                .where(agui_schema.Thread.user_name == user_name)
                .where(agui_schema.Thread.room_id == room_id)
                .group_by(agui_schema.Thread.thread_id)
            )
            rows = (await session.execute(query)).all()
        return {thread_id: _as_utc(activity) for thread_id, activity in rows}

    async def _find_label(self, *, label_id: int, session):
        label = await session.get(agui_schema.Label, label_id)

        if label is None:
            raise agui.UnknownLabel(label_id)

        return label

    async def _flush_label(self, *, name: str, session):
        """Flush a label write, raising 'DuplicateLabel' on a name clash.

        The unique constraint on 'name_key' is the only check, so two
        concurrent writes of one name cannot both pass it.
        """
        try:
            await session.flush()
        except sqla_exc.IntegrityError:
            raise agui.DuplicateLabel(name) from None

    async def list_labels(self) -> list[agui_schema.Label]:
        async with self.session as session:
            query = sqla_sql.select(agui_schema.Label).order_by(
                agui_schema.Label.name_key
            )
            labels = list(await session.scalars(query))

        return labels

    async def get_label_usage_counts(self) -> dict[int, int]:
        async with self.session as session:
            query = sqla_sql.select(
                agui_schema.ThreadLabel.label_id_,
                sqla_sql.func.count(),
            ).group_by(agui_schema.ThreadLabel.label_id_)
            rows = (await session.execute(query)).all()

        return {label_id: count for label_id, count in rows}

    async def create_label(
        self,
        *,
        name: str,
        color: str = None,
    ) -> agui_schema.Label:
        async with self.session as session:
            label = agui_schema.Label(
                name=name,
                name_key=_name_key(name),
                color=(
                    color
                    if color is not None
                    else agui_util.DEFAULT_LABEL_COLOR
                ),
            )
            session.add(label)
            await self._flush_label(name=name, session=session)

        return label

    async def update_label(
        self,
        *,
        label_id: int,
        name: str = None,
        color: str = None,
    ) -> agui_schema.Label:
        async with self.session as session:
            label = await self._find_label(
                label_id=label_id,
                session=session,
            )

            if name is not None:
                label.name = name
                label.name_key = _name_key(name)

            if color is not None:
                label.color = color

            await self._flush_label(name=label.name, session=session)

        return label

    async def delete_label(self, *, label_id: int) -> None:
        async with self.session as session:
            label = await self._find_label(
                label_id=label_id,
                session=session,
            )
            await session.delete(label)

    async def set_thread_labels(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        label_ids: list[int],
    ) -> agui_schema.Thread:
        async with self.session as session:
            thread = await self._find_user_thread(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                session=session,
            )

            labels = [
                await self._find_label(label_id=label_id, session=session)
                for label_id in dict.fromkeys(label_ids)
            ]

            # Load before assigning: under 'AsyncSession' the collection
            # is lazy, and replacing it without awaiting it first raises
            # 'MissingGreenlet' as SQLAlchemy tries to fetch the old
            # contents from inside the assignment.
            await thread.awaitable_attrs.labels
            thread.labels = labels

            # Reload so the caller sees the relationship's order, as a
            # later read would, rather than the order of 'label_ids'.
            await session.flush()
            await session.refresh(thread, attribute_names=["labels"])

        return thread

    async def get_threads_labels(
        self,
        *,
        thread_ids: list[str],
    ) -> dict[str, list[agui_schema.Label]]:
        thread_ids = list(thread_ids)

        if not thread_ids:
            return {}

        async with self.session as session:
            query = (
                sqla_sql.select(
                    agui_schema.Thread.thread_id,
                    agui_schema.Label,
                )
                .join(
                    agui_schema.ThreadLabel,
                    agui_schema.ThreadLabel.thread_id_
                    == agui_schema.Thread.id_,
                )
                .join(
                    agui_schema.Label,
                    agui_schema.Label.id_ == agui_schema.ThreadLabel.label_id_,
                )
                .where(agui_schema.Thread.thread_id.in_(thread_ids))
                .order_by(agui_schema.Label.name_key)
            )
            rows = (await session.execute(query)).all()

        found: dict[str, list[agui_schema.Label]] = {}

        for thread_id, label in rows:
            found.setdefault(thread_id, []).append(label)

        return found

    async def new_thread(
        self,
        *,
        user_name: str,
        email: str,
        room_id: str,
        thread_metadata: agui_schema.ThreadMetadata | dict = None,
        initial_run: bool = True,
    ) -> agui_schema.Thread:
        async with self.session as session:
            async with session.begin_nested():
                thread = agui_schema.Thread(
                    user_name=user_name,
                    email=email,
                    room_id=room_id,
                )
                session.add(thread)

            async with session.begin_nested():
                run = agui_schema.Run(thread=thread)
                session.add(run)

            async with session.begin_nested():
                if thread_metadata is not None:
                    if isinstance(thread_metadata, dict):
                        thread_metadata = agui_schema.ThreadMetadata(
                            thread=thread,
                            **thread_metadata,
                        )
                    else:
                        thread_metadata.thread = thread

                    session.add(thread_metadata)

        return thread

    async def update_thread_metadata(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        thread_metadata: agui_schema.ThreadMetadata | dict = None,
    ) -> agui_schema.Thread:
        async with self.session as session:
            thread = await self._find_user_thread(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                session=session,
            )

            existing = await thread.awaitable_attrs.thread_metadata
            if existing is not None:
                await session.delete(existing)

            if thread_metadata is not None:
                if isinstance(thread_metadata, dict):
                    thread_metadata = agui_schema.ThreadMetadata(
                        thread=thread,
                        **thread_metadata,
                    )
                else:
                    thread_metadata.thread = thread

                session.add(thread_metadata)

        return thread

    async def delete_thread(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
    ) -> None:
        async with self.session as session:
            thread = await self._find_user_thread(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                session=session,
            )
            await session.delete(thread)

    async def new_run(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_metadata: agui_schema.RunMetadata | dict = None,
        parent_run_id: str = None,
    ) -> agui_schema.Run:
        async with self.session as session:
            thread = await self._find_user_thread(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                session=session,
            )

            if parent_run_id is not None:
                parent = await self._find_thread_run(
                    user_name=user_name,
                    room_id=room_id,
                    thread_id=thread_id,
                    run_id=parent_run_id,
                    session=session,
                    exc_type=agui.MissingParentRun,
                )
            else:
                parent = None

            async with session.begin_nested():
                run = agui_schema.Run(
                    thread=thread,
                    parent=parent,
                )
                session.add(run)

            async with session.begin_nested():
                if run_metadata is not None:
                    if isinstance(run_metadata, dict):
                        run_metadata = agui_schema.RunMetadata(
                            run=run, **run_metadata
                        )
                    else:
                        run_metadata.run = run
                    session.add(run_metadata)

        return run

    async def get_run(
        self,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
    ) -> agui_schema.Run:
        async with self.session as session:
            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )

            await run.awaitable_attrs.events
            await run.awaitable_attrs.run_agent_input
            await run.awaitable_attrs.run_metadata
            await run.awaitable_attrs.parent

        return run

    async def get_parent_messages(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
    ) -> list[agui_core.Message]:
        """Return the messages of the given run's parent run

        The returned messages consist of the parent's own input messages,
        plus messages synthesized from its events.  If parent run has not
        finished, returns only its input messages.

        Returns an empty list when the run has no parent, or when the
        parent was never started.

        Raises:

        - 'agui.UnknownThread' / 'agui.ThreadRoomMismatch' /
          'agui.UnknownRun' if the run cannot be found.
        """
        async with self.session as session:
            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )

            parent = await run.awaitable_attrs.parent

            if parent is None:
                return []

            rai = await parent.awaitable_attrs.run_agent_input

            if await parent.awaitable_attrs.finished is None:
                # Incomplete run: return actual saved message history,
                # without synthesizing new messages from events.
                return rai.messages if rai is not None else []
            else:
                esp = agui_parser.EventStreamParser(rai.to_agui_model())

                for event in await parent.list_events():
                    esp(event)

                return esp.as_run_agent_input.messages

    async def add_run_input(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
        run_input: agui_core.RunAgentInput,
    ) -> agui_schema.Run:
        """Update a run with the given 'run_agent_input'"""
        async with self.session as session:
            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )

            already = await run.awaitable_attrs.run_agent_input

            if already is not None:
                raise agui.RunAlreadyStarted(
                    user_name,
                    thread_id,
                    run_id,
                )
            session.add(
                agui_schema.RunAgentInput.from_agui_model(
                    run=run, model=run_input
                )
            )

        return run

    async def update_run_metadata(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
        run_metadata: agui_schema.RunMetadata | dict = None,
    ) -> agui_schema.Run:
        async with self.session as session:
            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )

            existing = await run.awaitable_attrs.run_metadata
            if existing is not None:
                await session.delete(existing)

            if run_metadata:
                if isinstance(run_metadata, dict):
                    run_metadata = agui_schema.RunMetadata(
                        run=run,
                        **run_metadata,
                    )
                else:
                    run_metadata.run = run

                session.add(run_metadata)

        return run

    async def save_single_event(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
        event: agui_core.Event,
    ) -> None:
        """Save a single event for a run (incremental persistence)

        Saving a terminal event ('RUN_FINISHED' / 'RUN_ERROR') also
        marks the run as finished, in the same transaction.
        """
        async with self.session as session:
            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )

            data = event.model_dump(mode="json")
            session.add(
                agui_schema.RunEvent(
                    run=run,
                    data=data,
                )
            )

            if event.type in agui_sse_delivery.TERMINAL_EVENT_TYPES:
                run.finished = agui_util._timestamp()
                session.add(run)

    async def finish_run(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
    ) -> None:
        """Mark a run as finished"""
        async with self.session as session:
            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )

            run.finished = agui_util._timestamp()
            session.add(run)

    async def index_run_text(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
    ) -> None:
        """Add a finished run's text to its thread's full-text search

        The text is the run's new user prompts and its agent responses.
        A no-op unless the database is PostgreSQL.
        """
        async with self.session as session:
            connection = await session.connection()
            if not agui_text_search.supports_text_search(
                connection.dialect.name
            ):
                return

            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )

            run_input = await run.awaitable_attrs.run_agent_input
            messages = [] if run_input is None else run_input.messages
            events = await run.list_events()

            text = agui_text_search.run_search_text(messages, events)

            if text:
                await session.execute(
                    agui_text_search.append_text_statement(
                        run.thread_id_, text
                    )
                )

    async def list_run_events_after(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
        after_index: int,
    ) -> list[tuple[int, agui_core.Event]]:
        """Return events[after_index + 1:]

        Each element is a (event_index, event) tuple.
        """
        async with self.session as session:
            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )

            events = await run.awaitable_attrs.events
            first_unseen = after_index + 1
            unseen_events = events[first_unseen:]

            return [
                (first_unseen + i_unseen, unseen_event.to_agui_model())
                for i_unseen, unseen_event in enumerate(unseen_events)
            ]

    async def is_run_finished(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
    ) -> bool:
        """Return True if the run has a 'finished' timestamp"""
        async with self.session as session:
            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )

            return run.finished is not None

    async def save_run_events(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
        events: agui.AGUI_Events,
    ) -> agui.AGUI_Events:
        """Save the events for a gven run"""
        async with self.session as session:
            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )

            run.finished = agui_util._timestamp()
            session.add(run)

            for event in events:
                data = event.model_dump(mode="json")
                session.add(agui_schema.RunEvent(run=run, data=data))

        return events

    async def save_run_usage(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
        input_tokens: int,
        output_tokens: int,
        requests: int,
        tool_calls: int,
        final_input_tokens: int | None = None,
        resolved_model_name: str | None = None,
        final_output_tokens: int | None = None,
    ):
        """Save the run usage statistics"""
        async with self.session as session:
            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )
            session.add(
                agui_schema.RunUsage(
                    run=run,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    requests=requests,
                    tool_calls=tool_calls,
                    final_input_tokens=final_input_tokens,
                    resolved_model_name=resolved_model_name,
                    final_output_tokens=final_output_tokens,
                )
            )

    async def get_run_usage(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
    ) -> agui_schema.RunUsage | None:
        """Get the run usage, if stored"""
        async with self.session as session:
            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )

            return await run.awaitable_attrs.run_usage

    async def save_run_feedback(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
        feedback: str,
        reason: str,
    ):
        """Save the run feedback"""
        async with self.session as session:
            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )

            existing = await run.awaitable_attrs.run_feedback

            if existing is not None:
                await session.delete(existing)

            session.add(
                agui_schema.RunFeedback(
                    run=run,
                    feedback=feedback,
                    reason=reason,
                )
            )

        return run

    async def get_run_feedback(
        self,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
    ) -> agui.RunFeedbackType | None:
        """Get the run feedback"""
        async with self.session as session:
            run = await self._find_thread_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                session=session,
            )

            return await run.awaitable_attrs.run_feedback

    async def list_recent_run_feedback(
        self,
        *,
        user_name: str | None = None,
        email: str | None = None,
        room_id: str | None = None,
        thread_id: str | None = None,
        limit: int | None = None,
        since: datetime.datetime | None = None,
        status: FeedbackReviewStatus | None = None,
    ) -> typing.Sequence[agui_schema.RunFeedback]:
        """Query run feedback matching given criteria

        Selected values are returned in most-recent first order,
        based on the run's timestamp.
        """
        if limit is None and since is None:
            limit = 20

        async with self.session as session:
            query = (
                sqla_sql.Select(
                    agui_schema.Run,
                )
                .join(
                    agui_schema.Run.run_feedback,
                )
                .join(
                    agui_schema.Run.thread,
                )
                .order_by(agui_schema.RunFeedback.created.desc())
            )

            if status is not None:
                query = (
                    query.join(agui_schema.RunFeedback.review_history)
                    .where(
                        agui_schema.RunFeedbackReviewEntry.status == status,
                    )
                    .order_by(
                        agui_schema.RunFeedbackReviewEntry.created,
                    )
                    .distinct()
                )

            if room_id is not None:
                query = query.where(agui_schema.Thread.room_id == room_id)

            if user_name is not None:
                query = query.where(agui_schema.Thread.user_name == user_name)

            if email is not None:
                query = query.where(agui_schema.Thread.email == email)

            if thread_id is not None:
                query = query.where(agui_schema.Thread.thread_id == thread_id)

            if since is not None:
                query = query.where(agui_schema.Run.created >= since)

            if limit is not None:
                query = query.limit(limit)

            return (await session.scalars(query)).all()

    async def _find_run_feedback(
        self,
        session,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
    ) -> agui_schema.RunFeedback:
        run = await self._find_thread_run(
            user_name=user_name,
            room_id=room_id,
            thread_id=thread_id,
            run_id=run_id,
            session=session,
        )
        run_feedback = await run.awaitable_attrs.run_feedback

        if run_feedback is None:
            raise NoFeedbackFound(run.run_id)

        return run_feedback

    async def _record_run_feedback_history(
        self,
        session,
        run_feedback: agui_schema.RunFeedback,
        status: FeedbackReviewStatus,
        user_name: str,
        email: str,
        note: str | None,
    ):
        history_entry = agui_schema.RunFeedbackReviewEntry(
            run_feedback=run_feedback,
            status=status,
            user_name=user_name,
            email=email,
            note=note,
        )
        session.add(history_entry)

        return history_entry

    @typing.overload
    async def review_run_feedback(
        self,
        reviewer_user_name: str,
        reviewer_email: str,
        note: str | None = None,
        *,
        run_feedback: agui_schema.RunFeedback,
    ) -> agui_schema.RunFeedbackReviewEntry: ...

    @typing.overload
    async def review_run_feedback(
        self,
        reviewer_user_name: str,
        reviewer_email: str,
        note: str | None = None,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
    ) -> agui_schema.RunFeedbackReviewEntry: ...

    async def review_run_feedback(
        self,
        reviewer_user_name: str,
        reviewer_email: str,
        note: str | None = None,
        *,
        run_feedback: agui_schema.RunFeedback | None = None,
        user_name: str | None = None,
        room_id: str | None = None,
        thread_id: str | None = None,
        run_id: str | None = None,
    ) -> agui_schema.RunFeedbackReviewEntry:
        """Note that a run's feedback has been reviewed.

        Find the feedback from its run.
        """

        async with self.session as session:
            if run_feedback is None:
                run_feedback = await self._find_run_feedback(
                    user_name=user_name,
                    room_id=room_id,
                    thread_id=thread_id,
                    run_id=run_id,
                    session=session,
                )

            history_entry = await self._record_run_feedback_history(
                session,
                run_feedback,
                FeedbackReviewStatus.REVIEWED,
                reviewer_user_name,
                reviewer_email,
                note,
            )

            return history_entry

    @typing.overload
    async def resolve_run_feedback(
        self,
        resolver_user_name: str,
        resolver_email: str,
        note: str | None = None,
        *,
        run_feedback: agui_persistence.RunFeedback,
    ) -> agui_schema.RunFeedbackReviewEntry: ...

    @typing.overload
    async def resolve_run_feedback(
        self,
        resolver_user_name: str,
        resolver_email: str,
        note: str | None = None,
        *,
        user_name: str,
        room_id: str,
        thread_id: str,
        run_id: str,
    ) -> agui_schema.RunFeedbackReviewEntry: ...

    async def resolve_run_feedback(
        self,
        resolver_user_name: str,
        resolver_email: str,
        note: str | None = None,
        *,
        run_feedback: agui_persistence.RunFeedback | None = None,
        user_name: str | None = None,
        room_id: str | None = None,
        thread_id: str | None = None,
        run_id: str | None = None,
    ) -> agui_schema.RunFeedbackReviewEntry:
        """Note that a run's feedback has been resolveed.

        Find the feedback from its run.
        """

        async with self.session as session:
            if run_feedback is None:
                run_feedback = await self._find_run_feedback(
                    user_name=user_name,
                    room_id=room_id,
                    thread_id=thread_id,
                    run_id=run_id,
                    session=session,
                )

            history_entry = await self._record_run_feedback_history(
                session,
                run_feedback,
                FeedbackReviewStatus.RESOLVED,
                resolver_user_name,
                resolver_email,
                note,
            )

            return history_entry


# --------------------------------------------------------------------------
# Engine-owning run-persistence helpers
#
# Each builds its own short-lived session (the one bound to a request's
# lifetime may already be closed, e.g. after an early connection reset) and
# owns its commit: 'ThreadStorage' methods no longer commit on their own.
# Committing per event is what lets a reconnecting client's poll observe
# events incrementally.
# --------------------------------------------------------------------------


def _final_request_usage(result):
    """Input and output tokens, and model name, of the run's last response.

    'RunUsage.input_tokens' accumulates across every request a run makes, so
    it answers "what did this run cost", not "how full was the window". The
    last response's own 'RequestUsage' answers the second question: its
    input is what the window held when the request went out, and its output
    is the reply that joins that input in the *next* request. The response's
    'model_name' is what the provider actually served -- a better tokenizer
    key than the configured name, which may be an alias.

    Returns '(None, None, None)' for a run that never reached the model.
    """
    all_messages = getattr(result, "all_messages", None)

    if all_messages is None:  # pragma: NO COVER - defensive
        return None, None, None

    for message in reversed(all_messages()):
        message_usage = getattr(message, "usage", None)

        if message_usage is None:
            continue

        return (
            getattr(message_usage, "input_tokens", None),
            getattr(message_usage, "output_tokens", None),
            getattr(message, "model_name", None),
        )

    return None, None, None


async def capture_usage_after_stream(
    result,
    *,
    sqla_engine,
    user_name: str,
    room_id: str,
    thread_id: str,
    run_id: str,
):
    """Save the run usage to the database."""
    usage = getattr(result, "usage", None)

    if usage is not None:
        final_input_tokens, final_output_tokens, resolved_model_name = (
            _final_request_usage(result)
        )
        async with sqla_asyncio.AsyncSession(bind=sqla_engine) as session:
            the_threads = ThreadStorage(session)

            async with session.begin():
                await the_threads.save_run_usage(
                    user_name=user_name,
                    room_id=room_id,
                    thread_id=thread_id,
                    run_id=run_id,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    requests=usage.requests,
                    tool_calls=usage.tool_calls,
                    final_input_tokens=final_input_tokens,
                    resolved_model_name=resolved_model_name,
                    final_output_tokens=final_output_tokens,
                )


async def save_single_event(
    sqla_engine,
    user_name: str,
    room_id: str,
    thread_id: str,
    run_id: str,
    event,
):
    """Save a single run event to the database (incremental persistence).

    Saving a terminal event also marks the run as finished.
    """
    async with sqla_asyncio.AsyncSession(bind=sqla_engine) as session:
        the_threads = ThreadStorage(session)

        async with session.begin():
            await the_threads.save_single_event(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                event=event,
            )


async def finish_run(
    sqla_engine,
    user_name: str,
    room_id: str,
    thread_id: str,
    run_id: str,
):
    """Mark a run as finished in the database.

    Then, in a separate transaction, add the run's text to its thread's
    full-text search (see 'index_run_text').
    """
    async with sqla_asyncio.AsyncSession(bind=sqla_engine) as session:
        the_threads = ThreadStorage(session)

        async with session.begin():
            await the_threads.finish_run(
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
            )

    await index_run_text(
        sqla_engine,
        user_name=user_name,
        room_id=room_id,
        thread_id=thread_id,
        run_id=run_id,
    )


async def index_run_text(
    sqla_engine,
    user_name: str,
    room_id: str,
    thread_id: str,
    run_id: str,
):
    """Add a finished run's text to its thread's full-text search.

    A failure is logged, and leaves the run finished.
    """
    try:
        async with sqla_asyncio.AsyncSession(bind=sqla_engine) as session:
            async with session.begin():
                await ThreadStorage(session).index_run_text(
                    user_name=user_name,
                    room_id=room_id,
                    thread_id=thread_id,
                    run_id=run_id,
                )
    except Exception:
        logfire.exception(
            "Error indexing run text: {thread_id}/{run_id}",
            thread_id=thread_id,
            run_id=run_id,
        )


async def drive_agui_turn(
    *,
    adapter,
    engine,
    user_name: str,
    room_id: str,
    thread_id: str,
    run_id: str,
    run_stream_kwargs: dict | None = None,
) -> collections.abc.AsyncIterator:
    """Drive one room-agent turn as an AG-UI event stream.

    An async generator: for each event it persists the event (via
    :func:`save_single_event`), then yields it. Callers own
    presentation (an SSE queue, or collecting the assistant text) and any
    post-run work such as :func:`finish_run`, usage capture, or title
    generation.

    ``run_stream_kwargs`` is forwarded verbatim to the Pydantic AI adapter.
    """
    stream_kwargs = run_stream_kwargs or {}
    event_stream = agui_sse_delivery.with_final_state(
        stream=adapter.run_stream(**stream_kwargs),
        deps=stream_kwargs.get("deps"),
    )
    compacted = agui_sse_delivery.compact_event_stream(event_stream)
    async for event in compacted:
        try:
            await save_single_event(
                engine,
                user_name=user_name,
                room_id=room_id,
                thread_id=thread_id,
                run_id=run_id,
                event=event,
            )
        except sqla_exc.SQLAlchemyError as sa_exc:
            logfire.error(
                "Error saving event: {error_message}",
                error_message=str(sa_exc),
            )

        yield event
