import datetime
import logging
from unittest import mock

import pydantic
import pytest
import sqlalchemy
from sqlalchemy import exc as sqla_exc
from sqlalchemy import orm as sqla_orm
from sqlalchemy.ext import asyncio as sqla_asyncio

from soliplex import authz
from soliplex import loggers
from soliplex import models
from soliplex import util
from soliplex.authz import schema as authz_schema
from soliplex.config import installation as config_installation

NOW = datetime.datetime.now(datetime.UTC)

EMAIL = "phreddy@example.com"
JSON_PATH = authz.token_field_json_path("email", EMAIL)
INVALID_JSON_PATH = "$[?@.role"  # unbalanced -- does not compile
PROMISCUOUS_JSON_PATH = "$"

ROOM_ID = "test-room"

ACL_ENTRY_DEFAULTS = {
    "everyone": False,
    "authenticated": False,
    "preferred_username": None,
    "email": None,
    "json_path": None,
    "allow_deny": authz.AllowDeny.DENY,
}

ROOM_POLICY_DEFAULTS = {
    "room_id": ROOM_ID,
    "default_allow_deny": authz.AllowDeny.DENY,
    "acl_entries": [],
}


@mock.patch("datetime.UTC")
@mock.patch("datetime.datetime")
def test__timestamp(dt, utc):
    found = authz_schema._timestamp()

    assert found is dt.now.return_value

    dt.now.assert_called_once_with(utc)


TOKEN_MATCHERS = pytest.mark.parametrize(
    "model, stale_message",
    [
        (authz_schema.AdminUser, loggers.AUTHZ_STALE_ADMIN_ENTRY),
        (authz_schema.SkillAuthor, loggers.AUTHZ_STALE_SKILL_AUTHOR_ENTRY),
    ],
)


@TOKEN_MATCHERS
def test_token_matcher_ctor(the_session, model, stale_message):
    entry = model(json_path=JSON_PATH)

    the_session.add(entry)
    the_session.commit()


@TOKEN_MATCHERS
@pytest.mark.parametrize(
    "bogus_json_path, expectation",
    [
        ("$[?(bogus", pytest.raises(authz.InvalidJSONPath)),
        ("", pytest.raises(authz.InvalidJSONPath)),
        ("   ", pytest.raises(authz.InvalidJSONPath)),
        ("$", pytest.raises(authz.JSONPathMatchesNull)),
        ("$.foo", pytest.raises(authz.JSONPathMatchesNull)),
    ],
)
def test_token_matcher_ctor_invalid_json_path(
    model, stale_message, bogus_json_path, expectation
):
    with expectation:
        model(json_path=bogus_json_path)


@TOKEN_MATCHERS
@pytest.mark.parametrize(
    "w_json_path, w_token, exp",
    [
        # Email-shaped query matches the matching email claim.
        (JSON_PATH, {"email": EMAIL}, True),
        (JSON_PATH, {"email": "other@example.com"}, False),
        # A missing / empty token never matches.
        (JSON_PATH, None, False),
        # An arbitrary (non-email) query matches on its own field.
        ('$[?$.role == "admin"]', {"role": "admin"}, True),
        ('$[?$.role == "admin"]', {"role": "user"}, False),
    ],
)
def test_token_matcher_check_token(
    model, stale_message, w_json_path, w_token, exp
):
    entry = model(json_path=w_json_path)

    assert entry.check_token(w_token) is exp


STALE_JSON_PATH = "$[?stale_filter_func($.email)]"


def _seed_stale_entry(the_session, model):
    """Plant an entry whose stored 'json_path' no longer compiles.

    The ORM's 'json_path' validator rejects a non-compiling query on
    insert, so seed a valid placeholder query, then rewrite it to the
    non-compiling value with a raw UPDATE (which skips '@validates') and
    refresh the instance from the row.
    """
    entry = model(json_path=JSON_PATH)
    the_session.add(entry)
    the_session.commit()
    the_session.execute(
        sqlalchemy.text(
            f"UPDATE {model.__tablename__} SET json_path = :stale "
            "WHERE json_path = :placeholder"
        ),
        {"stale": STALE_JSON_PATH, "placeholder": JSON_PATH},
    )
    the_session.commit()
    the_session.refresh(entry)
    return entry


@TOKEN_MATCHERS
def test_token_matcher_check_token_w_stale_json_path(
    the_session, caplog, model, stale_message
):
    entry = _seed_stale_entry(the_session, model)
    caplog.set_level(logging.WARNING, logger=loggers.AUTHZ_LOGGER_NAME)

    found = entry.check_token({"email": EMAIL})

    assert found is False
    (record,) = caplog.records
    assert record.levelno == logging.WARNING
    assert record.msg == stale_message
    assert record.json_path == STALE_JSON_PATH


def test_skillkitskill_owner_set_null_on_author_delete():
    engine = authz_schema.get_engine()
    authz_schema.Base.metadata.create_all(engine)
    with sqla_orm.Session(bind=engine) as session:
        author = authz_schema.SkillAuthor(json_path=JSON_PATH)
        session.add(author)
        session.flush()
        skill = authz_schema.SkillkitSkill(
            name="aviation-weather", owner_id=author.id_
        )
        session.add(skill)
        session.commit()

        session.delete(author)
        session.commit()
        session.refresh(skill)

        assert skill.owner_id is None
        assert skill.created is not None
    engine.dispose()


def test_skillkitskill_name_unique(the_session):
    the_session.add(authz_schema.SkillkitSkill(name="demo"))
    the_session.commit()
    the_session.add(authz_schema.SkillkitSkill(name="demo"))

    with pytest.raises(sqla_exc.IntegrityError):
        the_session.commit()


def test_roompolicy_ctor(the_session):
    policy = authz_schema.RoomPolicy(
        room_id=ROOM_ID,
    )

    the_session.add(policy)
    the_session.commit()

    assert policy.default_allow_deny == authz.AllowDeny.DENY


@pytest.mark.parametrize(
    "model_kwargs",
    [
        {},
        {"default_allow_deny": authz.AllowDeny.ALLOW},
        {
            "acl_entries_kwargs": [
                {
                    "allow_deny": authz.AllowDeny.ALLOW,
                    "authenticated": True,
                },
            ],
        },
        {
            "acl_entries_kwargs": [
                {
                    "allow_deny": authz.AllowDeny.ALLOW,
                    "email": "phreddy@example.com",
                },
                {
                    "allow_deny": authz.AllowDeny.DENY,
                    "everyone": True,
                },
            ],
        },
        {
            "acl_entries_kwargs": [
                {
                    "allow_deny": authz.AllowDeny.ALLOW,
                    "json_path": "$[?match($.foo, 'b.*z')]",
                },
            ],
        },
    ],
)
def test_roompolicy_from_model(model_kwargs):
    model_kwargs = model_kwargs.copy()
    acl_entries_kwargs = model_kwargs.pop("acl_entries_kwargs", ())
    acl_entries = [
        models.ACLEntry(**(ACL_ENTRY_DEFAULTS | acl_entry_kwargs))
        for acl_entry_kwargs in acl_entries_kwargs
    ]
    if acl_entries:
        model_kwargs["acl_entries"] = acl_entries

    model = models.RoomPolicy(**(ROOM_POLICY_DEFAULTS | model_kwargs))
    found = authz_schema.RoomPolicy.from_model(model)

    assert found.default_allow_deny == model.default_allow_deny

    for f_entry, e_entry in zip(
        found.acl_entries,
        model.acl_entries,
        strict=True,
    ):
        assert f_entry.as_model == e_entry


def test_roompolicy_as_unchecked_model(the_session):
    policy = authz_schema.RoomPolicy(
        room_id=ROOM_ID,
        default_allow_deny=authz.AllowDeny.ALLOW,
    )
    authz_schema.ACLEntry(
        room_policy=policy,
        allow_deny=authz.AllowDeny.DENY,
        everyone=True,
    )
    authz_schema.ACLEntry(
        room_policy=policy,
        allow_deny=authz.AllowDeny.ALLOW,
        json_path=JSON_PATH,
    )
    the_session.add(policy)
    the_session.commit()

    unchecked = policy.as_unchecked_model

    assert unchecked.room_id == ROOM_ID
    assert unchecked.default_allow_deny == authz.AllowDeny.ALLOW
    assert len(unchecked.acl_entries) == 2
    assert (
        models.ACLEntryUnchecked(
            allow_deny=authz.AllowDeny.DENY, everyone=True
        )
        in unchecked.acl_entries
    )
    assert (
        models.ACLEntryUnchecked(allow_deny=authz.AllowDeny.ALLOW, email=EMAIL)
        in unchecked.acl_entries
    )


@pytest.mark.parametrize("token", [None, {}, {"foo": "bar"}])
@pytest.mark.parametrize(
    "default_allow_deny",
    [
        authz.AllowDeny.ALLOW,
        authz.AllowDeny.DENY,
    ],
)
def test_roompolicy_check_token_w_empty(default_allow_deny, token):
    policy = authz_schema.RoomPolicy(
        room_id=ROOM_ID,
        default_allow_deny=default_allow_deny,
    )

    found = policy.check_token(token, permission=authz.Permission.READ)

    assert found == default_allow_deny

    # WRITE / ADMIN are default-denied, whatever 'default_allow_deny'.
    assert (
        policy.check_token(token, permission=authz.Permission.WRITE)
        == authz.AllowDeny.DENY
    )
    assert (
        policy.check_token(token, permission=authz.Permission.ADMIN)
        == authz.AllowDeny.DENY
    )


@pytest.mark.parametrize("token", [None, {}, {"foo": "bar"}])
@pytest.mark.parametrize(
    "default_allow_deny",
    [
        authz.AllowDeny.ALLOW,
        authz.AllowDeny.DENY,
    ],
)
def test_roompolicy_check_token_w_acl_miss(default_allow_deny, token):
    policy = authz_schema.RoomPolicy(
        room_id=ROOM_ID,
        default_allow_deny=default_allow_deny,
    )
    _entry = authz_schema.ACLEntry(
        room_policy=policy,
        allow_deny=authz.AllowDeny.ALLOW,
    )

    found = policy.check_token(token, permission=authz.Permission.READ)

    assert found == default_allow_deny

    # WRITE / ADMIN are default-denied, whatever 'default_allow_deny'.
    assert (
        policy.check_token(token, permission=authz.Permission.WRITE)
        == authz.AllowDeny.DENY
    )
    assert (
        policy.check_token(token, permission=authz.Permission.ADMIN)
        == authz.AllowDeny.DENY
    )


@pytest.mark.parametrize("token", [None, {}, {"foo": "bar"}])
@pytest.mark.parametrize(
    "default_allow_deny",
    [
        authz.AllowDeny.ALLOW,
        authz.AllowDeny.DENY,
    ],
)
def test_roompolicy_check_token_w_acl_hit(default_allow_deny, token):
    policy = authz_schema.RoomPolicy(
        room_id=ROOM_ID,
        default_allow_deny=default_allow_deny,
    )
    _entry = authz_schema.ACLEntry(
        room_policy=policy,
        allow_deny=authz.AllowDeny.ALLOW,
        everyone=True,
    )

    found = policy.check_token(token, permission=authz.Permission.READ)

    assert found == authz.AllowDeny.ALLOW

    # A READ-scoped hit does not grant WRITE / ADMIN.
    assert (
        policy.check_token(token, permission=authz.Permission.WRITE)
        == authz.AllowDeny.DENY
    )
    assert (
        policy.check_token(token, permission=authz.Permission.ADMIN)
        == authz.AllowDeny.DENY
    )


@pytest.mark.parametrize("token", [None, {}, {"foo": "bar"}])
def test_roompolicy_check_token_w_permission_scoping(token):
    # Default falls through only where no entry scoped to the queried
    # permission matches: WRITE is adjudicated by its own entry,
    # ADMIN has none and falls back to 'default_allow_deny'.
    policy = authz_schema.RoomPolicy(
        room_id=ROOM_ID,
        default_allow_deny=authz.AllowDeny.DENY,
    )
    _read_entry = authz_schema.ACLEntry(
        room_policy=policy,
        allow_deny=authz.AllowDeny.ALLOW,
        permission=authz.Permission.READ,
        everyone=True,
    )
    _write_entry = authz_schema.ACLEntry(
        room_policy=policy,
        allow_deny=authz.AllowDeny.DENY,
        permission=authz.Permission.WRITE,
        everyone=True,
    )

    assert (
        policy.check_token(token, permission=authz.Permission.READ)
        == authz.AllowDeny.ALLOW
    )

    assert (
        policy.check_token(token, permission=authz.Permission.WRITE)
        == authz.AllowDeny.DENY
    )

    found = policy.check_token(token, permission=authz.Permission.ADMIN)
    assert found == authz.AllowDeny.DENY


@pytest.mark.parametrize("token", [None, {}, {"foo": "bar"}])
def test_roompolicy_check_token_w_permission_fallback(token):
    # WRITE / ADMIN fall back to DENY even when 'default_allow_deny'
    # would allow them: only entries scoped to them can grant.
    policy = authz_schema.RoomPolicy(
        room_id=ROOM_ID,
        default_allow_deny=authz.AllowDeny.ALLOW,
    )
    _entry = authz_schema.ACLEntry(
        room_policy=policy,
        allow_deny=authz.AllowDeny.ALLOW,
        permission=authz.Permission.READ,
        everyone=True,
    )

    found = policy.check_token(token, permission=authz.Permission.READ)
    assert found == authz.AllowDeny.ALLOW

    assert (
        policy.check_token(token, permission=authz.Permission.WRITE)
        == authz.AllowDeny.DENY
    )
    assert (
        policy.check_token(token, permission=authz.Permission.ADMIN)
        == authz.AllowDeny.DENY
    )


@pytest.fixture
def the_room_policy():
    return authz_schema.RoomPolicy(
        room_id=ROOM_ID,
        default_allow_deny=authz.AllowDeny.DENY,
    )


@pytest.mark.parametrize(
    "w_kwargs",
    [
        {"everyone": True},
        {"authenticated": True},
        {"json_path": JSON_PATH},
    ],
)
def test_aclentry_ctor(
    the_session,
    the_room_policy,
    w_kwargs,
):
    acl_entry = authz_schema.ACLEntry(
        room_policy=the_room_policy,
        allow_deny=authz.AllowDeny.DENY,
        **w_kwargs,
    )

    the_session.add(acl_entry)
    the_session.commit()


@pytest.mark.parametrize(
    "bogus_json_path, expectation",
    [
        ("$[?(bogus", pytest.raises(authz.InvalidJSONPath)),
        ("", pytest.raises(authz.InvalidJSONPath)),
        ("   ", pytest.raises(authz.InvalidJSONPath)),
        ("$", pytest.raises(authz.JSONPathMatchesNull)),
        ("$.foo", pytest.raises(authz.JSONPathMatchesNull)),
    ],
)
def test_aclentry_rejects_invalid_jsonpath(
    the_room_policy,
    bogus_json_path,
    expectation,
):
    with expectation:
        authz_schema.ACLEntry(
            room_policy=the_room_policy,
            allow_deny=authz.AllowDeny.ALLOW,
            json_path=bogus_json_path,
        )


@pytest.mark.parametrize(
    "model_kwargs",
    [
        {"everyone": True, "allow_deny": authz.AllowDeny.DENY},
        {"authenticated": True, "allow_deny": authz.AllowDeny.ALLOW},
        {
            "preferred_username": "phreddy",
            "allow_deny": authz.AllowDeny.ALLOW,
        },
        {
            "email": "phreddy@example.com",
            "allow_deny": authz.AllowDeny.ALLOW,
        },
        {
            "json_path": "$[?match($.foo, 'b.*z')]",
            "allow_deny": authz.AllowDeny.ALLOW,
        },
    ],
)
def test_aclentry_from_model(the_session, the_room_policy, model_kwargs):
    model = models.ACLEntry(**(ACL_ENTRY_DEFAULTS | model_kwargs))
    found = authz_schema.ACLEntry.from_model(model)
    found.room_policy = the_room_policy

    the_session.add(the_room_policy)
    the_session.add(found)
    the_session.commit()

    assert found.as_model == model


def _seed_stale_aclentry(
    the_session,
    the_room_policy,
    allow_deny=authz.AllowDeny.ALLOW,
):
    """Plant an ACL entry whose stored 'json_path' no longer compiles.

    The ORM's 'json_path' validator rejects a non-compiling query on
    insert, so seed a valid placeholder query, then rewrite it to the
    non-compiling value with a raw UPDATE (which skips '@validates') and
    refresh the instance from the row.
    """
    entry = authz_schema.ACLEntry(
        room_policy=the_room_policy,
        allow_deny=allow_deny,
        json_path=JSON_PATH,
    )
    the_session.add(the_room_policy)
    the_session.add(entry)
    the_session.commit()
    the_session.execute(
        sqlalchemy.text(
            "UPDATE room_acl_entries SET json_path = :stale "
            "WHERE json_path = :placeholder"
        ),
        {"stale": STALE_JSON_PATH, "placeholder": JSON_PATH},
    )
    the_session.commit()
    the_session.refresh(entry)
    return entry


def test_aclentry_as_model_rejects_stale_json_path(
    the_session, the_room_policy
):
    entry = _seed_stale_aclentry(the_session, the_room_policy)

    with pytest.raises(pydantic.ValidationError):
        _ = entry.as_model


@pytest.mark.parametrize(
    "model_kwargs",
    [
        {"everyone": True, "allow_deny": authz.AllowDeny.DENY},
        {"authenticated": True, "allow_deny": authz.AllowDeny.ALLOW},
        {
            "preferred_username": "phreddy",
            "allow_deny": authz.AllowDeny.ALLOW,
        },
        {
            "email": "phreddy@example.com",
            "allow_deny": authz.AllowDeny.ALLOW,
        },
        {
            "json_path": "$[?match($.foo, 'b.*z')]",
            "allow_deny": authz.AllowDeny.ALLOW,
        },
    ],
)
def test_aclentry_as_unchecked_model(
    the_session, the_room_policy, model_kwargs
):
    found = authz_schema.ACLEntry.from_model(
        models.ACLEntry(**(ACL_ENTRY_DEFAULTS | model_kwargs))
    )
    found.room_policy = the_room_policy
    the_session.add(the_room_policy)
    the_session.add(found)
    the_session.commit()

    unchecked = found.as_unchecked_model

    assert unchecked == models.ACLEntryUnchecked(
        **(ACL_ENTRY_DEFAULTS | model_kwargs)
    )


def test_aclentry_as_unchecked_model_tolerates_stale_json_path(
    the_session, the_room_policy
):
    entry = _seed_stale_aclentry(the_session, the_room_policy)

    unchecked = entry.as_unchecked_model

    assert unchecked.json_path == STALE_JSON_PATH


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({}, id="zero discriminators"),
        pytest.param(
            {"everyone": True, "json_path": "$[?match($.foo, 'b.*z')]"},
            id="two discriminators",
        ),
    ],
)
def test_aclentry_flush_requires_exactly_one_discriminator(
    the_session, the_room_policy, kwargs
):
    entry = authz_schema.ACLEntry(
        room_policy=the_room_policy,
        allow_deny=authz.AllowDeny.ALLOW,
        **kwargs,
    )
    the_session.add(the_room_policy)
    the_session.add(entry)

    with pytest.raises(authz.ExactlyOneDiscriminator):
        the_session.commit()


@pytest.mark.parametrize("token", [None, {}, {"foo": "bar"}])
@pytest.mark.parametrize(
    "allow_deny",
    [
        authz.AllowDeny.ALLOW,
        authz.AllowDeny.DENY,
    ],
)
def test_aclentry_check_token_wo_discrim(the_room_policy, allow_deny, token):
    entry = authz_schema.ACLEntry(
        room_policy=the_room_policy,
        allow_deny=allow_deny,
    )

    found = entry.check_token(token, permission=authz.Permission.READ)

    assert found is None


@pytest.mark.parametrize("token", [None, {}, {"foo": "bar"}])
@pytest.mark.parametrize(
    "allow_deny",
    [
        authz.AllowDeny.ALLOW,
        authz.AllowDeny.DENY,
    ],
)
def test_aclentry_check_token_w_everyone(the_room_policy, allow_deny, token):
    entry = authz_schema.ACLEntry(
        room_policy=the_room_policy,
        allow_deny=allow_deny,
        everyone=True,
    )

    found = entry.check_token(token, permission=authz.Permission.READ)

    assert found == allow_deny


@pytest.mark.parametrize("token", [None, {}, {"foo": "bar"}])
@pytest.mark.parametrize(
    "allow_deny",
    [
        authz.AllowDeny.ALLOW,
        authz.AllowDeny.DENY,
    ],
)
def test_aclentry_check_token_w_permission(
    the_room_policy,
    allow_deny,
    token,
):
    # The entry is scoped to WRITE: it never matches a READ check, but
    # does match the check made for its own permission.
    entry = authz_schema.ACLEntry(
        room_policy=the_room_policy,
        allow_deny=allow_deny,
        permission=authz.Permission.WRITE,
        everyone=True,
    )

    assert entry.check_token(token, permission=authz.Permission.READ) is None

    found = entry.check_token(token, permission=authz.Permission.WRITE)

    assert found == allow_deny

    # On a pending row, unset columns read as None: an unset
    # 'permission' behaves as its READ column default.
    pending = authz_schema.ACLEntry(
        room_policy=the_room_policy,
        allow_deny=allow_deny,
        everyone=True,
    )

    assert (
        pending.check_token(token, permission=authz.Permission.READ)
        == allow_deny
    )

    pending_allowed = pending.check_token(
        token, permission=authz.Permission.WRITE
    )

    assert pending_allowed is None


@pytest.mark.parametrize(
    "token, matched",
    [
        (None, False),
        ({}, True),
        ({"foo": "bar"}, True),
    ],
)
@pytest.mark.parametrize(
    "allow_deny",
    [
        authz.AllowDeny.ALLOW,
        authz.AllowDeny.DENY,
    ],
)
def test_aclentry_check_token_w_authenticated(
    the_room_policy,
    allow_deny,
    token,
    matched,
):
    entry = authz_schema.ACLEntry(
        room_policy=the_room_policy,
        allow_deny=allow_deny,
        authenticated=True,
    )

    found = entry.check_token(token, permission=authz.Permission.READ)

    if matched:
        assert found == allow_deny
    else:
        assert found is None


@pytest.mark.parametrize(
    "token, matched",
    [
        (None, False),
        ({}, False),
        ({"foo": "bar"}, False),
        ({"foo": "baz"}, True),
        ({"foo": "baloonz"}, True),
    ],
)
@pytest.mark.parametrize(
    "allow_deny",
    [
        authz.AllowDeny.ALLOW,
        authz.AllowDeny.DENY,
    ],
)
def test_aclentry_check_token_w_jsonpath(
    the_room_policy,
    allow_deny,
    token,
    matched,
):
    entry = authz_schema.ACLEntry(
        room_policy=the_room_policy,
        allow_deny=allow_deny,
        json_path="$[?match($.foo, 'b.*z')]",
    )

    found = entry.check_token(token, permission=authz.Permission.READ)

    if matched:
        assert found is allow_deny
    else:
        assert found is None


@pytest.mark.parametrize(
    "allow_deny, exp",
    [
        # A stale DENY entry matches:  skipping it could fall through to
        # a later ALLOW entry, or to the policy's default.
        (authz.AllowDeny.DENY, authz.AllowDeny.DENY),
        # A stale ALLOW entry never grants access.
        (authz.AllowDeny.ALLOW, None),
    ],
)
def test_aclentry_check_token_w_stale_json_path(
    the_session,
    the_room_policy,
    caplog,
    allow_deny,
    exp,
):
    entry = _seed_stale_aclentry(
        the_session, the_room_policy, allow_deny=allow_deny
    )
    caplog.set_level(logging.WARNING, logger=loggers.AUTHZ_LOGGER_NAME)

    found = entry.check_token(
        {"email": EMAIL}, permission=authz.Permission.READ
    )

    assert found is exp
    (record,) = caplog.records
    assert record.levelno == logging.WARNING
    assert record.msg == loggers.AUTHZ_STALE_ACL_ENTRY
    assert record.json_path == STALE_JSON_PATH
    assert record.allow_deny == allow_deny.name


@pytest.mark.parametrize(
    "token, matched",
    [
        (None, False),
        ({}, False),
        ({"preferred_username": "miss"}, False),
        ({"preferred_username": "hit"}, True),
    ],
)
@pytest.mark.parametrize(
    "allow_deny",
    [
        authz.AllowDeny.ALLOW,
        authz.AllowDeny.DENY,
    ],
)
def test_aclentry_check_token_w_preferred_username(
    the_room_policy,
    allow_deny,
    token,
    matched,
):
    entry = authz_schema.ACLEntry.from_model(
        models.ACLEntry(allow_deny=allow_deny, preferred_username="hit")
    )
    entry.room_policy = the_room_policy

    found = entry.check_token(token, permission=authz.Permission.READ)

    if matched:
        assert found == allow_deny
    else:
        assert found is None


@pytest.mark.parametrize(
    "token, matched",
    [
        (None, False),
        ({}, False),
        ({"email": "miss@example.com"}, False),
        ({"email": "hit@example.com"}, True),
    ],
)
@pytest.mark.parametrize(
    "allow_deny",
    [
        authz.AllowDeny.ALLOW,
        authz.AllowDeny.DENY,
    ],
)
def test_aclentry_check_token_w_email(
    the_room_policy,
    allow_deny,
    token,
    matched,
):
    entry = authz_schema.ACLEntry.from_model(
        models.ACLEntry(allow_deny=allow_deny, email="hit@example.com")
    )
    entry.room_policy = the_room_policy

    found = entry.check_token(token, permission=authz.Permission.READ)

    if matched:
        assert found == allow_deny
    else:
        assert found is None


@mock.patch("sqlalchemy.event.listens_for")
@mock.patch("sqlalchemy.create_engine")
@mock.patch("soliplex.authz.schema.metadata.create_all")
def test_get_engine(ca, ce, lf):
    found = authz_schema.get_engine()

    assert found is ce.return_value
    ce.assert_called_once_with(
        config_installation.SYNC_MEMORY_ENGINE_URL,
        json_serializer=util.serialize_sqla_json,
    )
    # A 'connect' listener is registered to enable SQLite foreign keys.
    lf.assert_called_once_with(ce.return_value, "connect")
    # Opening an engine never creates the schema: the revisions do, when
    # 'alembic_migrations.ensure_current_engine' runs them.
    ca.assert_not_called()


@mock.patch("soliplex.authz.schema.get_engine")
def test_get_session(ge):
    with authz_schema.get_session() as session:
        assert isinstance(session, sqla_orm.Session)
        assert session.bind is ge.return_value

        ge.assert_called_once_with(
            engine_url=config_installation.SYNC_MEMORY_ENGINE_URL,
        )


@pytest.mark.asyncio
@mock.patch("sqlalchemy.ext.asyncio.create_async_engine")
@mock.patch("soliplex.authz.schema.metadata.create_all")
async def test_get_async_engine(ca, cae):
    found = await authz_schema.get_async_engine()

    assert found is cae.return_value
    cae.assert_called_once_with(
        config_installation.ASYNC_MEMORY_ENGINE_URL,
        json_serializer=util.serialize_sqla_json,
    )
    # As above: no schema creation on the way in.
    found.begin.assert_not_called()
    ca.assert_not_called()


@pytest.mark.asyncio
@mock.patch("soliplex.authz.schema.get_async_engine")
async def test_get_async_session(gae):
    session_maker = await authz_schema.get_async_session()

    async with session_maker as session:
        assert isinstance(session, sqla_asyncio.AsyncSession)
        assert session.bind is gae.return_value

        gae.assert_called_once_with(
            engine_url=config_installation.ASYNC_MEMORY_ENGINE_URL,
        )
