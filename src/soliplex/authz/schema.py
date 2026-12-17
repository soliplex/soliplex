from __future__ import annotations

import datetime
import logging
import typing

import jsonpath
import sqlalchemy
from sqlalchemy import orm as sqla_orm
from sqlalchemy import schema as sqla_schema
from sqlalchemy.ext import asyncio as sqla_asyncio
from sqlalchemy.sql import sqltypes as sqla_sqltypes

from soliplex import authz
from soliplex import loggers
from soliplex import models
from soliplex import util
from soliplex.config import installation as config_installation

AsyncAttrs = sqla_asyncio.AsyncAttrs
DeclarativeBase = sqla_orm.DeclarativeBase
ForeignKey = sqlalchemy.ForeignKey
Mapped = sqla_orm.Mapped
mapped_column = sqla_orm.mapped_column
relationship = sqla_orm.relationship

_authz_logger = logging.getLogger(loggers.AUTHZ_LOGGER_NAME)


def _timestamp() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


# Recommended naming convention used by Alembic, as various different database
# providers will autogenerate vastly different names making migrations more
# difficult. See: https://alembic.sqlalchemy.org/en/latest/naming.html
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

JSON_Mapped_From = dict[str, typing.Any]

metadata = sqla_schema.MetaData(naming_convention=NAMING_CONVENTION)


class Base(AsyncAttrs, DeclarativeBase):
    metadata = metadata
    type_annotation_map = {
        JSON_Mapped_From: sqla_sqltypes.JSON,
    }


class _TokenMatcher:
    """A row granting a role to the user tokens its 'json_path' matches.

    'json_path': an RFC 9535 JSONPath query matched against the user
        token; the row matches when the query matches at least one node.
        Email-keyed rows are stored as '$[?$.email == "..."]'
        (see 'authz.token_field_json_path'), mirroring how 'ACLEntry'
        stores its 'email' / 'preferred_username' discriminators.
    """

    _stale_entry_message: typing.ClassVar[str]

    id_: Mapped[int] = mapped_column(primary_key=True)

    json_path: Mapped[str] = mapped_column(unique=True)

    created: Mapped[datetime.datetime] = mapped_column(
        sqla_sqltypes.TIMESTAMP(timezone=True),
        default=_timestamp,
    )

    @sqla_orm.validates("json_path")
    def _check_json_path(self, _key, value):
        probe = authz.null_claims_match(value)

        if probe is not None:
            raise authz.JSONPathMatchesNull(value)

        return authz.validate_json_path(value)

    def check_token(
        self,
        user_token: authz.UserToken | None,
    ) -> bool:
        """Does 'user_token' match our JSONPath query?

        A stored 'json_path' which no longer compiles (e.g., it references
        a meta-config filter function which is no longer registered)
        never matches:  log it as a warning and return False.
        """
        token = user_token or {}
        try:
            match = authz.the_jsonpath_environment.match(self.json_path, token)
        except jsonpath.JSONPathError as exc:
            _authz_logger.warning(
                self._stale_entry_message,
                extra={"json_path": self.json_path, "reason": str(exc)},
            )
            return False
        return match is not None


class AdminUser(_TokenMatcher, Base):
    """Users configured as admins."""

    __tablename__ = "admin_users"
    _stale_entry_message = loggers.AUTHZ_STALE_ADMIN_ENTRY


class SkillAuthor(_TokenMatcher, Base):
    """Users allowed to publish skillkit skills."""

    __tablename__ = "skill_authors"
    # A deleted author's id is never reused, so a new author cannot
    # inherit the skills it owned.
    __table_args__ = {"sqlite_autoincrement": True}
    _stale_entry_message = loggers.AUTHZ_STALE_SKILL_AUTHOR_ENTRY


class SkillkitSkill(Base):
    """A published skillkit skill name and the author owning it.

    An unowned name ('owner_id' NULL) is published by admins only.
    """

    __tablename__ = "skillkit_skills"

    id_: Mapped[int] = mapped_column(primary_key=True)

    name: Mapped[str] = mapped_column(unique=True)

    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("skill_authors.id_", ondelete="SET NULL"),
        default=None,
    )

    created: Mapped[datetime.datetime] = mapped_column(
        sqla_sqltypes.TIMESTAMP(timezone=True),
        default=_timestamp,
    )


class RoomPolicy(Base):
    """Describe authorization policy for a room

    'room_id': name of the room (distinct from our actual primary key).

    'default_allow_deny': whether read access to the room is allowed /
    denied if no ACLEntry matches the user's token.

    'acl_entries": stored in the 'RoomACLEntry' table via a
    one-to-many relationship.
    """

    __tablename__ = "room_policies"

    id_: Mapped[int] = mapped_column(primary_key=True)

    room_id: Mapped[str] = mapped_column(unique=True)

    created: Mapped[datetime.datetime] = mapped_column(
        sqla_sqltypes.TIMESTAMP(timezone=True),
        default=_timestamp,
    )

    default_allow_deny: Mapped[authz.AllowDeny] = mapped_column(
        default=authz.AllowDeny.DENY,
    )

    acl_entries: Mapped[list[ACLEntry]] = relationship(
        back_populates="room_policy",
        order_by="ACLEntry.created",
        cascade="all, delete",
        passive_deletes=True,
    )

    @classmethod
    def from_model(cls, model: models.RoomPolicy):
        return cls(
            room_id=model.room_id,
            default_allow_deny=model.default_allow_deny,
            acl_entries=[
                ACLEntry.from_model(model=acl_entry_model)
                for acl_entry_model in model.acl_entries
            ],
        )

    @property
    def as_model(self) -> models.RoomPolicy:
        acl_entries = [acl_entry.as_model for acl_entry in self.acl_entries]
        return models.RoomPolicy(
            room_id=self.room_id,
            default_allow_deny=self.default_allow_deny,
            acl_entries=acl_entries,
        )

    @property
    def as_unchecked_model(self) -> models.RoomPolicyUnchecked:
        # Like 'as_model' but builds the unchecked model, so a stored ACL
        # entry whose 'json_path' no longer compiles does not raise.
        acl_entries = [
            acl_entry.as_unchecked_model for acl_entry in self.acl_entries
        ]
        return models.RoomPolicyUnchecked(
            room_id=self.room_id,
            default_allow_deny=self.default_allow_deny,
            acl_entries=acl_entries,
        )

    def check_token(
        self,
        user_token: authz.UserToken | None,
        *,
        permission: authz.Permission,
    ) -> authz.AllowDeny:
        """Check the supplied token against our ACL entries

        Only consult entries scoped to 'permission': if one of
        them returns non-None, return that value.

        If no ACL entry matches:

        - Return our 'default_allow_deny' for READ.

        - Return DENY for WRITE and ADMIN.
        """
        for entry in self.acl_entries:
            found = entry.check_token(user_token, permission=permission)

            if found is not None:
                return found

        if permission is authz.Permission.READ:
            return self.default_allow_deny

        return authz.AllowDeny.DENY


class ACLEntry(Base):
    """Allow / deny access for a permission based on the user's token"""

    __tablename__ = "room_acl_entries"

    id_: Mapped[int] = mapped_column(primary_key=True)

    room_policy_id_: Mapped[int] = mapped_column(
        ForeignKey("room_policies.id_", ondelete="CASCADE"),
    )
    room_policy: sqla_orm.Mapped[RoomPolicy] = relationship(
        back_populates="acl_entries",
    )

    created: Mapped[datetime.datetime] = mapped_column(
        sqla_sqltypes.TIMESTAMP(timezone=True),
        default=_timestamp,
    )

    allow_deny: Mapped[authz.AllowDeny]

    # Discriminators
    everyone: Mapped[bool] = mapped_column(default=False)
    authenticated: Mapped[bool] = mapped_column(default=False)
    json_path: Mapped[str | None] = mapped_column(default=None)

    permission: Mapped[authz.Permission] = mapped_column(
        default=authz.Permission.READ,
        server_default=authz.Permission.READ.name,
    )

    @sqla_orm.validates("json_path")
    def _check_json_path(self, _key, value):
        if value is not None:
            probe = authz.null_claims_match(value)

            if probe is not None:
                raise authz.JSONPathMatchesNull(value)

        return authz.validate_json_path(value)

    @classmethod
    def from_model(cls, model: models.ACLEntry):
        # 'preferred_username' and 'email' are expressed in the public
        # model but stored as equivalent JSONPath queries (highest
        # priority first, matching the legacy check_token order). The
        # public model's validator guarantees exactly one discriminator,
        # so no shadowing is possible here.
        if model.preferred_username is not None:
            json_path = authz.token_field_json_path(
                "preferred_username", model.preferred_username
            )
        elif model.email is not None:
            json_path = authz.token_field_json_path("email", model.email)
        else:
            json_path = model.json_path
        return cls(
            allow_deny=model.allow_deny,
            permission=model.permission,
            everyone=model.everyone,
            authenticated=model.authenticated,
            json_path=json_path,
        )

    def _model_kwargs(self) -> dict[str, str]:
        # Surface a stored 'preferred_username' / 'email' query back as
        # the matching public model field; leave general-purpose
        # queries as 'json_path'.
        kwargs: dict[str, str] = {}
        if self.json_path is not None:
            parsed = authz.parse_token_field_json_path(self.json_path)
            if parsed is not None and parsed[0] in (
                "preferred_username",
                "email",
            ):
                kwargs[parsed[0]] = parsed[1]
            else:
                kwargs["json_path"] = self.json_path
        return kwargs

    @property
    def as_model(self) -> models.ACLEntry:
        return models.ACLEntry(
            allow_deny=self.allow_deny,
            permission=self.permission,
            everyone=self.everyone,
            authenticated=self.authenticated,
            **self._model_kwargs(),
        )

    @property
    def as_unchecked_model(self) -> models.ACLEntryUnchecked:
        # Like 'as_model' but builds the unchecked model, so a stored
        # 'json_path' that no longer compiles does not raise.
        return models.ACLEntryUnchecked(
            allow_deny=self.allow_deny,
            permission=self.permission,
            everyone=self.everyone,
            authenticated=self.authenticated,
            **self._model_kwargs(),
        )

    def check_token(
        self,
        user_token: authz.UserToken | None,
        *,
        permission: authz.Permission,
    ) -> authz.AllowDeny | None:
        """Check the supplied token for the given permission.

        If 'permission' does not match our field, return None.

        Otherwise, if 'user_token' matches one of our discriminators,
        return our 'allow_deny'.

        Otherwise, return None.

        A stored 'json_path' which no longer compiles (e.g., it references
        a meta-config filter function which is no longer registered) is
        logged as a warning, and then treated as matching if our
        'allow_deny' is DENY, else as not matching:  so a stale entry can
        never grant access.
        """
        # Column defaults (Python 'default' / the migration's
        # 'server_default', which backfills existing rows) are applied
        # at flush, not at construction: a pending, unflushed instance
        # reads 'permission' as None. Let it behave as its default.
        if (self.permission or authz.Permission.READ) != permission:
            return None

        if self.everyone:
            return self.allow_deny

        if self.authenticated:
            if user_token is not None:
                return self.allow_deny

        token = user_token or {}

        if self.json_path is not None:
            try:
                jp_match = authz.the_jsonpath_environment.match(
                    self.json_path, token
                )
            except jsonpath.JSONPathError as exc:
                _authz_logger.warning(
                    loggers.AUTHZ_STALE_ACL_ENTRY,
                    extra={
                        "json_path": self.json_path,
                        "allow_deny": self.allow_deny.name,
                        "reason": str(exc),
                    },
                )
                if self.allow_deny is authz.AllowDeny.DENY:
                    return authz.AllowDeny.DENY
                return None
            if jp_match is not None:
                return self.allow_deny

        return None

    def _check_exactly_one_discriminator(self) -> None:
        active = [
            name
            for name, is_set in (
                ("everyone", self.everyone),
                ("authenticated", self.authenticated),
                ("json_path", self.json_path is not None),
            )
            if is_set
        ]
        if len(active) != 1:
            raise authz.ExactlyOneDiscriminator(active)


@sqlalchemy.event.listens_for(ACLEntry, "before_insert")
@sqlalchemy.event.listens_for(ACLEntry, "before_update")
def _acl_entry_check_discriminator(_mapper, _connection, target) -> None:
    target._check_exactly_one_discriminator()


def get_engine(
    *,
    engine_url=config_installation.SYNC_MEMORY_ENGINE_URL,
    **engine_kwargs,
) -> sqlalchemy.Engine:
    engine = sqlalchemy.create_engine(
        engine_url,
        json_serializer=util.serialize_sqla_json,
        **engine_kwargs,
    )

    @sqlalchemy.event.listens_for(engine, "connect")
    def _set_sqlite_pragma(  # pragma: no cover
        dbapi_connection, connection_record
    ):
        # SQLite ignores foreign-key constraints -- and hence the
        # 'ON DELETE CASCADE' on room_acl_entries -- unless they are
        # enabled per connection. Mirrors
        # 'soliplex.installation._set_sqlite_pragma' (issue #950) for the
        # sync engine the CLI uses; without it, deleting a RoomPolicy
        # orphans its ACL rows instead of cascading.
        if engine.dialect.name != "sqlite":
            return
        cursor_fk = dbapi_connection.cursor()
        cursor_fk.execute("PRAGMA foreign_keys=ON")
        cursor_fk.close()

    return engine


def get_session(
    *,
    engine_url=config_installation.SYNC_MEMORY_ENGINE_URL,
    **engine_kwargs,
) -> sqla_orm.Session:
    engine = get_engine(
        engine_url=engine_url,
        **engine_kwargs,
    )
    return sqla_orm.Session(bind=engine)


async def get_async_engine(
    *,
    engine_url=config_installation.ASYNC_MEMORY_ENGINE_URL,
    **engine_kwargs,
):
    engine = sqla_asyncio.create_async_engine(
        engine_url,
        json_serializer=util.serialize_sqla_json,
        **engine_kwargs,
    )

    return engine


async def get_async_session(
    *,
    engine_url=config_installation.ASYNC_MEMORY_ENGINE_URL,
    **engine_kwargs,
):
    engine = await get_async_engine(
        engine_url=engine_url,
        **engine_kwargs,
    )
    return sqla_asyncio.AsyncSession(bind=engine)
