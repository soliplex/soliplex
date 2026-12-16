import datetime
from unittest import mock

import pytest
from sqlalchemy import event as sqla_event
from sqlalchemy import sql as sqla_sql
from sqlalchemy.ext import asyncio as sqla_asyncio

from soliplex import authz
from soliplex import loggers
from soliplex import models
from soliplex.authz import persistence as authz_persistence
from soliplex.authz import schema as authz_schema

EMAIL = "phreddy@example.com"
JSON_PATH = authz.token_field_json_path("email", EMAIL)
ROLE_JSON_PATH = '$[?$.role == "admin"]'
INVALID_JSON_PATH = "$[?@.role"  # unbalanced -- does not compile
USER_TOKEN = {
    "email": EMAIL,
}
ROOM_ID = "test-room"
CLAIMS = {"source": "test", "actor": EMAIL}

ALLOW = authz.AllowDeny.ALLOW
DENY = authz.AllowDeny.DENY
READ = authz.Permission.READ
WRITE = authz.Permission.WRITE
ADMIN = authz.Permission.ADMIN
STALE_JSON_PATH = "$[?stale_filter_func($.email)]"


@pytest.fixture
def faux_sqlaa_session():
    return mock.create_autospec(
        sqla_asyncio.AsyncSession,
    )


def _admin_user_policy(session):
    """An 'AdminUserPolicy' whose '_audit' is a mock, for emit assertions."""
    policy = authz_persistence.AdminUserPolicy(session, CLAIMS)
    policy._audit = mock.create_autospec(loggers.AdminUsersAuditLog)
    return policy


def _room_authz_policy(session):
    """A 'RoomAuthorizationPolicy' whose audit logs are mocks."""
    policy = authz_persistence.RoomAuthorizationPolicy(session, CLAIMS)
    policy._audit = mock.create_autospec(loggers.RoomAuthzAuditLog)
    policy._access_audit = mock.create_autospec(loggers.RoomAccessAuditLog)
    return policy


@pytest.mark.anyio
async def test_admin_user_session(faux_sqlaa_session):
    aup = authz_persistence.AdminUserPolicy(faux_sqlaa_session, CLAIMS)

    async with aup.session as session:
        entered = session

    # The session property is a passthrough: it yields the caller-owned
    # session unchanged and never opens its own transaction. The session
    # owner owns the commit boundary.
    assert entered is faux_sqlaa_session
    faux_sqlaa_session.begin.assert_not_called()


def test_admin_user_policy_builds_audit_log():
    policy = authz_persistence.AdminUserPolicy(object(), CLAIMS)

    assert isinstance(policy._audit, loggers.AdminUsersAuditLog)
    assert policy._audit.extra["claims"] == CLAIMS


@pytest.mark.asyncio
async def test_list_admin_user_discriminators(the_async_session):
    aup = _admin_user_policy(the_async_session)
    the_async_session.add(authz_schema.AdminUser(json_path=JSON_PATH))
    the_async_session.add(authz_schema.AdminUser(json_path=ROLE_JSON_PATH))

    found = await aup.list_admin_user_discriminators()

    assert found == [JSON_PATH, ROLE_JSON_PATH]
    aup._audit.admin_users_listed.assert_called_once_with()


@pytest.mark.asyncio
async def test_add_admin_user_discriminator(the_async_session):
    aup = _admin_user_policy(the_async_session)

    await aup.add_admin_user_discriminator(ROLE_JSON_PATH)

    aup._audit.admin_user_added.assert_called_once_with(ROLE_JSON_PATH)
    found = await aup.list_admin_user_discriminators()
    assert found == [ROLE_JSON_PATH]


@pytest.mark.asyncio
async def test_add_admin_user_discriminator_already_exists(the_async_session):
    aup = _admin_user_policy(the_async_session)
    the_async_session.add(authz_schema.AdminUser(json_path=ROLE_JSON_PATH))

    with pytest.raises(authz.AdminUserExists):
        await aup.add_admin_user_discriminator(ROLE_JSON_PATH)

    ((args, kwargs),) = aup._audit.admin_user_add_failed.call_args_list
    (arg,) = args
    assert arg == ROLE_JSON_PATH
    assert list(kwargs) == ["reason"]
    msg = kwargs["reason"]
    assert msg.startswith("Admin user already exists with json_path")


@pytest.mark.asyncio
async def test_remove_admin_user_discriminator(the_async_session):
    aup = _admin_user_policy(the_async_session)
    the_async_session.add(authz_schema.AdminUser(json_path=ROLE_JSON_PATH))

    await aup.remove_admin_user_discriminator(ROLE_JSON_PATH)

    aup._audit.admin_user_removed.assert_called_once_with(ROLE_JSON_PATH)
    found = await aup.list_admin_user_discriminators()
    assert found == []


@pytest.mark.asyncio
async def test_remove_admin_user_discriminator_absent(the_async_session):
    aup = _admin_user_policy(the_async_session)

    with pytest.raises(authz.NoSuchAdminUser):
        await aup.remove_admin_user_discriminator(ROLE_JSON_PATH)

    ((args, kwargs),) = aup._audit.admin_user_remove_failed.call_args_list
    (arg,) = args
    assert arg == ROLE_JSON_PATH
    assert list(kwargs) == ["reason"]
    msg = kwargs["reason"]
    assert msg.startswith("No admin user exists with json_path")


@pytest.mark.asyncio
async def test_remove_admin_user_discriminator_invalid_json_path(
    the_async_session,
):
    aup = _admin_user_policy(the_async_session)
    # Seed via a core INSERT so the stored value bypasses the ORM
    # '@validates' hook -- mimicking an entry whose 'json_path' no
    # longer compiles (e.g. a removed meta-config filter function).
    await the_async_session.execute(
        sqla_sql.insert(authz_schema.AdminUser.__table__).values(
            json_path=INVALID_JSON_PATH,
            created=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        )
    )

    await aup.remove_admin_user_discriminator(INVALID_JSON_PATH)

    aup._audit.admin_user_removed.assert_called_once_with(INVALID_JSON_PATH)
    found = await aup.list_admin_user_discriminators()
    assert found == []


@pytest.mark.asyncio
async def test_clear_admin_user_discriminators(the_async_session):
    aup = _admin_user_policy(the_async_session)
    the_async_session.add(authz_schema.AdminUser(json_path=JSON_PATH))
    the_async_session.add(authz_schema.AdminUser(json_path=ROLE_JSON_PATH))

    await aup.clear_admin_user_discriminators()

    aup._audit.admin_users_cleared.assert_called_once_with()
    found = await aup.list_admin_user_discriminators()
    assert found == []


@pytest.mark.asyncio
async def test_clear_admin_user_discriminators_empty(the_async_session):
    aup = _admin_user_policy(the_async_session)

    await aup.clear_admin_user_discriminators()

    aup._audit.admin_users_cleared.assert_called_once_with()
    found = await aup.list_admin_user_discriminators()
    assert found == []


@pytest.mark.asyncio
async def test_admin_user_crud(the_async_session):
    aup = _admin_user_policy(the_async_session)

    found = await aup.list_admin_user_discriminators()

    aup._audit.admin_users_listed.assert_called_once_with()
    aup._audit.admin_users_listed.reset_mock()

    assert found == []

    email_discriminator = authz.token_field_json_path("email", EMAIL)

    await aup.add_admin_user_discriminator(email_discriminator)
    user = await authz_persistence._find_by_json_path(
        authz_schema.AdminUser,
        json_path=JSON_PATH,
        session=the_async_session,
    )
    assert user is not None

    aup._audit.admin_user_added.assert_called_once_with(JSON_PATH)
    aup._audit.admin_user_added.reset_mock()

    found = await aup.list_admin_user_discriminators()
    assert found == [JSON_PATH]

    aup._audit.admin_users_listed.assert_called_once_with()
    aup._audit.admin_users_listed.reset_mock()

    with pytest.raises(authz.AdminUserExists):
        await aup.add_admin_user_discriminator(email_discriminator)

    no_dupe = await authz_persistence._find_by_json_path(
        authz_schema.AdminUser,
        json_path=JSON_PATH,
        session=the_async_session,
    )
    assert no_dupe is user

    ((args, kwargs),) = aup._audit.admin_user_add_failed.call_args_list
    (arg,) = args
    assert arg == JSON_PATH
    assert list(kwargs) == ["reason"]
    msg = kwargs["reason"]
    assert msg.startswith("Admin user already exists with json_path")
    aup._audit.admin_user_add_failed.reset_mock()

    found = await aup.list_admin_user_discriminators()
    assert found == [JSON_PATH]

    aup._audit.admin_users_listed.assert_called_once_with()
    aup._audit.admin_users_listed.reset_mock()

    await aup.remove_admin_user_discriminator(email_discriminator)
    gone = await authz_persistence._find_by_json_path(
        authz_schema.AdminUser,
        json_path=JSON_PATH,
        session=the_async_session,
    )
    assert gone is None

    aup._audit.admin_user_removed.assert_called_once_with(JSON_PATH)
    aup._audit.admin_user_removed.reset_mock()

    found = await aup.list_admin_user_discriminators()
    assert found == []

    aup._audit.admin_users_listed.assert_called_once_with()
    aup._audit.admin_users_listed.reset_mock()

    with pytest.raises(authz.NoSuchAdminUser):
        await aup.remove_admin_user_discriminator(email_discriminator)

    ((args, kwargs),) = aup._audit.admin_user_remove_failed.call_args_list
    (arg,) = args
    assert arg == JSON_PATH
    assert list(kwargs) == ["reason"]
    msg = kwargs["reason"]
    assert msg.startswith("No admin user exists with json_path")
    aup._audit.admin_user_remove_failed.reset_mock()


# A representative gated operation; 'check_admin_access' forwards these to
# the audit record verbatim, so the exact values are arbitrary here.
ADMIN_RESOURCE = loggers.AUDIT_RESOURCE_ROOM_POLICY
ADMIN_ACTION = loggers.AUDIT_ACTION_READ


@pytest.mark.asyncio
async def test_admin_user_is_admin(the_async_session):
    aup = _admin_user_policy(the_async_session)

    assert not await aup.is_admin(USER_TOKEN)

    email_discriminator = authz.token_field_json_path("email", EMAIL)
    await aup.add_admin_user_discriminator(email_discriminator)

    assert await aup.is_admin(USER_TOKEN)

    await aup.remove_admin_user_discriminator(email_discriminator)

    assert not await aup.is_admin(USER_TOKEN)

    aup._audit.admin_access_denied.assert_not_called()
    aup._audit.admin_access_denied.assert_not_called()


async def _seed_stale_admin_user(session):
    session.add(authz_schema.AdminUser(json_path=ROLE_JSON_PATH))
    # Flush so the entry is a persistent row before the raw UPDATE
    # corrupts its 'json_path' out from under the ORM '@validates' hook.
    await session.flush()
    await session.execute(
        sqla_sql.text(
            "UPDATE admin_users SET json_path = :stale "
            "WHERE json_path = :placeholder"
        ),
        {"stale": STALE_JSON_PATH, "placeholder": ROLE_JSON_PATH},
    )
    session.expire_all()


@pytest.mark.asyncio
async def test_admin_user_is_admin_w_stale_entry(the_async_session):
    await _seed_stale_admin_user(the_async_session)
    the_async_session.add(authz_schema.AdminUser(json_path=JSON_PATH))
    aup = _admin_user_policy(the_async_session)

    found = await aup.is_admin(USER_TOKEN)

    assert found is True


@pytest.mark.asyncio
async def test_admin_user_check_admin_access(the_async_session):
    aup = _admin_user_policy(the_async_session)

    assert not await aup.check_admin_access(
        USER_TOKEN, resource=ADMIN_RESOURCE, action=ADMIN_ACTION
    )

    aup._audit.admin_access_denied.assert_called_once_with(
        resource=ADMIN_RESOURCE, action=ADMIN_ACTION
    )
    aup._audit.admin_access_denied.reset_mock()

    email_discriminator = authz.token_field_json_path("email", EMAIL)

    await aup.add_admin_user_discriminator(email_discriminator)

    aup._audit.admin_user_added.assert_called_once_with(JSON_PATH)
    aup._audit.admin_user_added.reset_mock()

    assert await aup.check_admin_access(
        USER_TOKEN, resource=ADMIN_RESOURCE, action=ADMIN_ACTION
    )

    aup._audit.admin_access_allowed.assert_called_once_with(
        resource=ADMIN_RESOURCE, action=ADMIN_ACTION
    )
    aup._audit.admin_access_allowed.reset_mock()

    await aup.remove_admin_user_discriminator(email_discriminator)

    aup._audit.admin_user_removed.assert_called_once_with(JSON_PATH)
    aup._audit.admin_user_removed.reset_mock()

    assert not await aup.check_admin_access(
        USER_TOKEN, resource=ADMIN_RESOURCE, action=ADMIN_ACTION
    )

    aup._audit.admin_access_denied.assert_called_once_with(
        resource=ADMIN_RESOURCE, action=ADMIN_ACTION
    )
    aup._audit.admin_access_denied.reset_mock()


@pytest.mark.asyncio
async def test_admin_user_check_admin_access_json_path(
    the_async_session,
):
    aup = _admin_user_policy(the_async_session)

    # An admin keyed by a non-email JSONPath query (e.g. a role claim),
    # as produced by 'admin-users add --json-path'.
    the_async_session.add(
        authz_schema.AdminUser(json_path='$[?$.role == "admin"]'),
    )

    assert await aup.check_admin_access(
        {"role": "admin"}, resource=ADMIN_RESOURCE, action=ADMIN_ACTION
    )

    aup._audit.admin_access_allowed.assert_called_once_with(
        resource=ADMIN_RESOURCE, action=ADMIN_ACTION
    )
    aup._audit.admin_access_allowed.reset_mock()

    assert not await aup.check_admin_access(
        {"role": "user"}, resource=ADMIN_RESOURCE, action=ADMIN_ACTION
    )

    aup._audit.admin_access_denied.assert_called_once_with(
        resource=ADMIN_RESOURCE, action=ADMIN_ACTION
    )
    aup._audit.admin_access_denied.reset_mock()

    # A role-keyed admin is not matched by an unrelated email token.
    assert not await aup.check_admin_access(
        USER_TOKEN, resource=ADMIN_RESOURCE, action=ADMIN_ACTION
    )

    aup._audit.admin_access_denied.assert_called_once_with(
        resource=ADMIN_RESOURCE, action=ADMIN_ACTION
    )
    aup._audit.admin_access_denied.reset_mock()

    # A non-email admin surfaces as its raw JSONPath query, not an email.
    listed = await aup.list_admin_user_discriminators()
    assert listed == ['$[?$.role == "admin"]']

    aup._audit.admin_users_listed.assert_called_once_with()
    aup._audit.admin_users_listed.reset_mock()


# Canonical discriminator-key helpers: comparing a candidate
# 'models.ACLEntryUnchecked' against stored 'authz_schema.ACLEntry' rows.
EVERYONE_KW = {"everyone": True}
EVERYONE_KEY = ("everyone",)

AUTHENTICATED_KW = {"authenticated": True}
AUTHENTICATED_KEY = ("authenticated",)

PUN_CLAIM = "phreddy"
PUN_CLAIM_KW = {"preferred_username": PUN_CLAIM}
PUN_CLAIM_PATH = authz.token_field_json_path("preferred_username", PUN_CLAIM)
PUN_CLAIM_KEY = ("json_path", PUN_CLAIM_PATH)

EMAIL_CLAIM_KW = {"email": EMAIL}
EMAIL_CLAIM_PATH = JSON_PATH
EMAIL_CLAIM_KEY = ("json_path", EMAIL_CLAIM_PATH)

ROLE_JSON_PATH_KW = {"json_path": ROLE_JSON_PATH}
ROLE_JSON_PATH_KEY = ("json_path", ROLE_JSON_PATH)

INVALID_JSON_PATH_KW = {"json_path": INVALID_JSON_PATH}
INVALID_JSON_PATH_KEY = ("json_path", INVALID_JSON_PATH)


def _skill_author_policy(session):
    """A 'SkillAuthorPolicy' whose '_audit' is a mock."""
    policy = authz_persistence.SkillAuthorPolicy(session, CLAIMS)
    policy._audit = mock.create_autospec(loggers.SkillAuthorsAuditLog)
    return policy


def test_skill_author_policy_builds_audit_log(faux_sqlaa_session):
    policy = authz_persistence.SkillAuthorPolicy(faux_sqlaa_session, CLAIMS)

    assert isinstance(policy._audit, loggers.SkillAuthorsAuditLog)
    assert policy._audit.extra == {
        loggers.SOLIPLEX_AUDIT_LOGGER_SCOPE_EXTRA: (
            loggers.AuditLogScopes.SKILL_AUTHORS
        ),
        "claims": CLAIMS,
    }


@pytest.mark.asyncio
async def test_skill_author_discriminators(the_async_session):
    sap = _skill_author_policy(the_async_session)

    await sap.add_skill_author_discriminator(JSON_PATH)
    await sap.add_skill_author_discriminator(ROLE_JSON_PATH)
    await sap.remove_skill_author_discriminator(JSON_PATH)
    found = await sap.list_skill_author_discriminators()

    assert found == [ROLE_JSON_PATH]
    sap._audit.skill_author_added.assert_has_calls(
        [mock.call(JSON_PATH), mock.call(ROLE_JSON_PATH)]
    )
    sap._audit.skill_author_removed.assert_called_once_with(JSON_PATH)
    sap._audit.skill_authors_listed.assert_called_once_with()


@pytest.mark.asyncio
async def test_add_skill_author_discriminator_already_exists(
    the_async_session,
):
    sap = _skill_author_policy(the_async_session)
    the_async_session.add(authz_schema.SkillAuthor(json_path=JSON_PATH))

    with pytest.raises(authz.SkillAuthorExists):
        await sap.add_skill_author_discriminator(JSON_PATH)

    sap._audit.skill_author_add_failed.assert_called_once_with(
        JSON_PATH,
        reason=f"Skill author already exists with json_path: {JSON_PATH}",
    )


@pytest.mark.asyncio
async def test_remove_skill_author_discriminator_absent(the_async_session):
    sap = _skill_author_policy(the_async_session)

    with pytest.raises(authz.NoSuchSkillAuthor):
        await sap.remove_skill_author_discriminator(JSON_PATH)

    sap._audit.skill_author_remove_failed.assert_called_once_with(
        JSON_PATH,
        reason=f"No skill author exists with json_path: {JSON_PATH}",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "model, expected",
    [
        (None, False),
        (authz_schema.SkillAuthor, True),
        (authz_schema.AdminUser, True),
    ],
)
async def test_is_skill_author(the_async_session, model, expected):
    if model is not None:
        the_async_session.add(model(json_path=JSON_PATH))
    the_async_session.add(authz_schema.SkillAuthor(json_path=ROLE_JSON_PATH))
    sap = _skill_author_policy(the_async_session)

    assert await sap.is_skill_author(USER_TOKEN) is expected
    sap._audit.skill_author_access_allowed.assert_not_called()
    sap._audit.skill_author_access_denied.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("is_author", [False, True])
async def test_check_skill_author_access(the_async_session, is_author):
    if is_author:
        the_async_session.add(authz_schema.SkillAuthor(json_path=JSON_PATH))
    sap = _skill_author_policy(the_async_session)

    found = await sap.check_skill_author_access(
        USER_TOKEN, resource="skill", action=loggers.AUDIT_ACTION_CREATE
    )

    assert found is is_author
    allowed = sap._audit.skill_author_access_allowed
    denied = sap._audit.skill_author_access_denied
    called, not_called = (allowed, denied) if is_author else (denied, allowed)
    called.assert_called_once_with(
        resource="skill", action=loggers.AUDIT_ACTION_CREATE
    )
    not_called.assert_not_called()


BOB_JSON_PATH = authz.token_field_json_path("email", "bob@example.com")


async def _skill(session, name):
    query = sqla_sql.select(authz_schema.SkillkitSkill).where(
        authz_schema.SkillkitSkill.name == name
    )
    return (await session.scalars(query)).first()


@pytest.mark.asyncio
async def test_claim_skill_name_new_owned_by_lowest_matching_author(
    the_async_session,
):
    the_async_session.add(authz_schema.SkillAuthor(json_path=BOB_JSON_PATH))
    the_async_session.add(authz_schema.SkillAuthor(json_path=JSON_PATH))
    the_async_session.add(authz_schema.SkillAuthor(json_path=ROLE_JSON_PATH))
    await the_async_session.flush()
    sap = _skill_author_policy(the_async_session)

    await sap.claim_skill_name(
        {"email": EMAIL, "role": "admin"}, "demo", has_versions=False
    )

    skill = await _skill(the_async_session, "demo")
    owner = await the_async_session.get(
        authz_schema.SkillAuthor, skill.owner_id
    )
    assert owner.json_path == JSON_PATH


@pytest.mark.asyncio
async def test_claim_skill_name_new_by_admin_is_unowned(the_async_session):
    the_async_session.add(authz_schema.AdminUser(json_path=JSON_PATH))
    sap = _skill_author_policy(the_async_session)

    await sap.claim_skill_name(USER_TOKEN, "demo", has_versions=False)

    skill = await _skill(the_async_session, "demo")
    assert skill.owner_id is None


@pytest.mark.asyncio
async def test_claim_skill_name_new_refuses_revoked_author(the_async_session):
    the_async_session.add(authz_schema.SkillAuthor(json_path=BOB_JSON_PATH))
    sap = _skill_author_policy(the_async_session)

    with pytest.raises(authz.SkillNameNotYours):
        await sap.claim_skill_name(USER_TOKEN, "demo", has_versions=False)

    assert await _skill(the_async_session, "demo") is None
    sap._audit.skill_publish_denied.assert_called_once_with("demo")


@pytest.mark.asyncio
async def test_claim_skill_name_by_owner(the_async_session):
    author = authz_schema.SkillAuthor(json_path=JSON_PATH)
    the_async_session.add(author)
    await the_async_session.flush()
    the_async_session.add(
        authz_schema.SkillkitSkill(name="demo", owner_id=author.id_)
    )
    sap = _skill_author_policy(the_async_session)

    await sap.claim_skill_name(USER_TOKEN, "demo", has_versions=True)

    sap._audit.skill_publish_denied.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "owned_by_bob, has_row, is_admin, allowed",
    [
        (True, True, False, False),
        (True, True, True, True),
        (False, True, False, False),
        (False, True, True, True),
        (False, False, False, False),
        (False, False, True, True),
    ],
)
async def test_claim_skill_name_not_owned_by_user(
    the_async_session, owned_by_bob, has_row, is_admin, allowed
):
    the_async_session.add(authz_schema.SkillAuthor(json_path=JSON_PATH))
    bob = authz_schema.SkillAuthor(json_path=BOB_JSON_PATH)
    the_async_session.add(bob)
    if is_admin:
        the_async_session.add(authz_schema.AdminUser(json_path=JSON_PATH))
    await the_async_session.flush()
    if has_row:
        owner_id = bob.id_ if owned_by_bob else None
        the_async_session.add(
            authz_schema.SkillkitSkill(name="demo", owner_id=owner_id)
        )
    sap = _skill_author_policy(the_async_session)

    if allowed:
        await sap.claim_skill_name(USER_TOKEN, "demo", has_versions=True)
        sap._audit.skill_publish_denied.assert_not_called()
    else:
        with pytest.raises(authz.SkillNameNotYours):
            await sap.claim_skill_name(USER_TOKEN, "demo", has_versions=True)
        sap._audit.skill_publish_denied.assert_called_once_with("demo")


@pytest.mark.asyncio
async def test_claim_skill_name_loses_race(the_async_session):
    the_async_session.add(authz_schema.SkillAuthor(json_path=JSON_PATH))
    await the_async_session.flush()

    def insert_first(session, flush_context, instances):
        session.execute(
            sqla_sql.text(
                "INSERT INTO skillkit_skills (name, created) "
                "VALUES ('demo', CURRENT_TIMESTAMP)"
            )
        )

    sync_session = the_async_session.sync_session
    sqla_event.listen(sync_session, "before_flush", insert_first)
    sap = _skill_author_policy(the_async_session)

    with pytest.raises(authz.SkillNameTaken):
        await sap.claim_skill_name(USER_TOKEN, "demo", has_versions=False)


@pytest.mark.parametrize(
    "from_cli_kw, expected",
    [
        ({}, None),
        (PUN_CLAIM_KW, PUN_CLAIM_PATH),
        (EMAIL_CLAIM_KW, EMAIL_CLAIM_PATH),
        (ROLE_JSON_PATH_KW, ROLE_JSON_PATH),
        (INVALID_JSON_PATH_KW, INVALID_JSON_PATH),
        # Claim shortcuts take precedence over a raw 'json_path'.
        (PUN_CLAIM_KW | EMAIL_CLAIM_KW, PUN_CLAIM_PATH),
        (EMAIL_CLAIM_KW | ROLE_JSON_PATH_KW, EMAIL_CLAIM_PATH),
        (PUN_CLAIM_KW | ROLE_JSON_PATH_KW, PUN_CLAIM_PATH),
        (PUN_CLAIM_KW | EMAIL_CLAIM_KW | ROLE_JSON_PATH_KW, PUN_CLAIM_PATH),
    ],
)
def test__effective_json_path(from_cli_kw, expected):
    from_cli = models.ACLEntryUnchecked(**from_cli_kw)

    found = authz_persistence._effective_json_path(from_cli)

    assert found == expected


@pytest.mark.parametrize(
    "from_cli_kw, expected",
    [
        (EVERYONE_KW, EVERYONE_KEY),
        (AUTHENTICATED_KW, AUTHENTICATED_KEY),
        (PUN_CLAIM_KW, PUN_CLAIM_KEY),
        (EMAIL_CLAIM_KW, EMAIL_CLAIM_KEY),
        (ROLE_JSON_PATH_KW, ROLE_JSON_PATH_KEY),
        (INVALID_JSON_PATH_KW, INVALID_JSON_PATH_KEY),
        # Where several discriminators are set on an unchecked model,
        # the first active one in 'check_token' evaluation order wins.
        (EVERYONE_KW | AUTHENTICATED_KW, EVERYONE_KEY),
        (EVERYONE_KW | ROLE_JSON_PATH_KW, EVERYONE_KEY),
        (EVERYONE_KW | INVALID_JSON_PATH_KW, EVERYONE_KEY),
        (AUTHENTICATED_KW | PUN_CLAIM_KW, AUTHENTICATED_KEY),
        (AUTHENTICATED_KW | ROLE_JSON_PATH_KW, AUTHENTICATED_KEY),
        (AUTHENTICATED_KW | INVALID_JSON_PATH_KW, AUTHENTICATED_KEY),
        (EVERYONE_KW | AUTHENTICATED_KW | ROLE_JSON_PATH_KW, EVERYONE_KEY),
        (
            AUTHENTICATED_KW | PUN_CLAIM_KW | ROLE_JSON_PATH_KW,
            AUTHENTICATED_KEY,
        ),
        (PUN_CLAIM_KW | EMAIL_CLAIM_KW | ROLE_JSON_PATH_KW, PUN_CLAIM_KEY),
    ],
)
def test__discriminator_key_unchecked(from_cli_kw, expected):
    from_cli = models.ACLEntryUnchecked(**from_cli_kw)

    found = authz_persistence._discriminator_key_unchecked(from_cli)

    assert found == expected


@pytest.mark.parametrize(
    "entry_kw, expected",
    [
        (EVERYONE_KW, EVERYONE_KEY),
        (AUTHENTICATED_KW, AUTHENTICATED_KEY),
        (ROLE_JSON_PATH_KW, ROLE_JSON_PATH_KEY),
        # Stored rows honor 'exactly one discriminator' by the ORM
        # validator, but the key resolves flags-first regardless.
        (EVERYONE_KW | ROLE_JSON_PATH_KW, EVERYONE_KEY),
        (AUTHENTICATED_KW | ROLE_JSON_PATH_KW, AUTHENTICATED_KEY),
        (EVERYONE_KW | AUTHENTICATED_KW | ROLE_JSON_PATH_KW, EVERYONE_KEY),
    ],
)
def test__discriminator_key(entry_kw, expected):
    entry = authz_schema.ACLEntry(**entry_kw)

    found = authz_persistence._discriminator_key(entry)

    assert found == expected


@pytest.mark.parametrize(
    "from_cli_kw, existing_kw, expected",
    [
        # Same discriminator, however it is spelled.
        (EVERYONE_KW, EVERYONE_KW, True),
        (AUTHENTICATED_KW, AUTHENTICATED_KW, True),
        (ROLE_JSON_PATH_KW, ROLE_JSON_PATH_KW, True),
        (PUN_CLAIM_KW, {"json_path": PUN_CLAIM_PATH}, True),
        (EMAIL_CLAIM_KW, {"json_path": EMAIL_CLAIM_PATH}, True),
        # Different discriminator kinds never match.
        (EVERYONE_KW, AUTHENTICATED_KW, False),
        (EVERYONE_KW, ROLE_JSON_PATH_KW, False),
        (AUTHENTICATED_KW, ROLE_JSON_PATH_KW, False),
        (ROLE_JSON_PATH_KW, {"json_path": PUN_CLAIM_PATH}, False),
        # A multi-discriminator candidate targets only its first active
        # discriminator (highest precedence wins).
        (EVERYONE_KW | ROLE_JSON_PATH_KW, EVERYONE_KW, True),
        (EVERYONE_KW | ROLE_JSON_PATH_KW, ROLE_JSON_PATH_KW, False),
        (
            AUTHENTICATED_KW | PUN_CLAIM_KW,
            {"json_path": PUN_CLAIM_PATH},
            False,
        ),
        # A candidate with no discriminator matches nothing.
        ({}, ROLE_JSON_PATH_KW, False),
    ],
)
def test__compare_discriminator(from_cli_kw, existing_kw, expected):
    from_cli = models.ACLEntryUnchecked(**from_cli_kw)
    existing = authz_schema.ACLEntry(**existing_kw)

    found = authz_persistence._compare_discriminator(from_cli, existing)

    assert found is expected


def test_room_authz_policy_builds_audit_log():
    policy = authz_persistence.RoomAuthorizationPolicy(object(), CLAIMS)

    assert isinstance(policy._audit, loggers.RoomAuthzAuditLog)
    assert policy._audit.extra["claims"] == CLAIMS
    assert isinstance(policy._access_audit, loggers.RoomAccessAuditLog)
    assert policy._access_audit.extra["claims"] == CLAIMS


@pytest.mark.asyncio
async def test_room_authz_has_room_permission_public(the_async_session):
    rap = _room_authz_policy(the_async_session)

    assert await rap.has_room_permission(ROOM_ID, None, permission=READ)

    # No policy: WRITE and ADMIN remain default-denied.
    assert not await rap.has_room_permission(ROOM_ID, None, permission=WRITE)

    assert not await rap.has_room_permission(ROOM_ID, None, permission=ADMIN)

    rap._access_audit.room_access_allowed.assert_not_called()
    rap._access_audit.room_access_denied.assert_not_called()
    assert rap._audit.method_calls == []


@pytest.mark.asyncio
async def test_room_authz_has_room_permission_denied(the_async_session):
    rap = _room_authz_policy(the_async_session)
    # Policy w/ deny as default, no ACL entries.
    the_async_session.add(authz_schema.RoomPolicy(room_id=ROOM_ID))

    assert not await rap.has_room_permission(ROOM_ID, None, permission=READ)

    rap._access_audit.room_access_denied.assert_not_called()
    rap._access_audit.room_access_allowed.assert_not_called()
    assert rap._audit.method_calls == []


@pytest.mark.asyncio
async def test_room_authz_has_room_permission_allowed(the_async_session):
    rap = _room_authz_policy(the_async_session)
    denier = authz_schema.RoomPolicy(room_id=ROOM_ID)
    the_async_session.add(denier)
    the_async_session.add(
        authz_schema.ACLEntry(
            room_policy=denier,
            allow_deny=authz.AllowDeny.ALLOW,
            everyone=True,
        )
    )

    assert await rap.has_room_permission(ROOM_ID, None, permission=READ)

    rap._access_audit.room_access_allowed.assert_not_called()
    rap._access_audit.room_access_denied.assert_not_called()
    assert rap._audit.method_calls == []


@pytest.mark.asyncio
async def test_room_authz_check_room_access_public(the_async_session):
    rap = _room_authz_policy(the_async_session)

    granted = await rap.check_room_access(ROOM_ID, None, permission=READ)

    assert granted
    rap._access_audit.room_access_allowed.assert_called_once_with(
        ROOM_ID,
        permission=READ,
    )
    rap._access_audit.room_access_denied.assert_not_called()

    # No policy: WRITE and ADMIN remain default-denied.
    assert not await rap.check_room_access(ROOM_ID, None, permission=WRITE)
    rap._access_audit.room_access_denied.assert_called_once_with(
        ROOM_ID,
        permission=WRITE,
    )

    rap._access_audit.room_access_denied.reset_mock()
    assert not await rap.check_room_access(ROOM_ID, None, permission=ADMIN)
    rap._access_audit.room_access_denied.assert_called_once_with(
        ROOM_ID,
        permission=ADMIN,
    )

    # The room-policy CRUD audit log is not touched by an access check.
    assert rap._audit.method_calls == []


@pytest.mark.asyncio
async def test_room_authz_check_room_access_denied(the_async_session):
    rap = _room_authz_policy(the_async_session)
    # Policy w/ deny as default, no ACL entries.
    the_async_session.add(authz_schema.RoomPolicy(room_id=ROOM_ID))

    granted = await rap.check_room_access(ROOM_ID, None, permission=READ)

    assert not granted
    rap._access_audit.room_access_denied.assert_called_once_with(
        ROOM_ID,
        permission=READ,
    )
    rap._access_audit.room_access_allowed.assert_not_called()
    assert rap._audit.method_calls == []


@pytest.mark.asyncio
async def test_room_authz_check_room_access_allowed(the_async_session):
    rap = _room_authz_policy(the_async_session)
    denier = authz_schema.RoomPolicy(room_id=ROOM_ID)
    the_async_session.add(denier)
    the_async_session.add(
        authz_schema.ACLEntry(
            room_policy=denier,
            allow_deny=authz.AllowDeny.ALLOW,
            everyone=True,
        )
    )

    granted = await rap.check_room_access(ROOM_ID, None, permission=READ)

    assert granted
    rap._access_audit.room_access_allowed.assert_called_once_with(
        ROOM_ID,
        permission=READ,
    )
    rap._access_audit.room_access_denied.assert_not_called()
    assert rap._audit.method_calls == []


@pytest.mark.asyncio
async def test_room_authz_filter_room_ids(the_async_session):
    rap = _room_authz_policy(the_async_session)

    room_ids = [ROOM_ID]

    # No policy -> public room (READ); WRITE / ADMIN default-denied.
    assert (
        await rap.filter_room_ids(room_ids, None, permission=READ) == room_ids
    )
    assert await rap.filter_room_ids(room_ids, None, permission=WRITE) == []
    assert await rap.filter_room_ids(room_ids, None, permission=ADMIN) == []

    # Policy w/ deny as default, no ACL entries
    denier = authz_schema.RoomPolicy(room_id=ROOM_ID)
    the_async_session.add(denier)

    assert await rap.filter_room_ids(room_ids, None, permission=READ) == []

    allower = authz_schema.ACLEntry(
        room_policy=denier,
        allow_deny=authz.AllowDeny.ALLOW,
        everyone=True,
    )
    the_async_session.add(allower)

    assert (
        await rap.filter_room_ids(room_ids, None, permission=READ) == room_ids
    )

    # The hot end-user access path is deliberately not audited.
    assert rap._audit.method_calls == []


@pytest.mark.asyncio
async def test_room_authz_check_room_access_w_permission(the_async_session):
    # Policy defaulting to ALLOW (public reads), with a WRITE-scoped
    # entry denying everyone: reads fall through to the default, while
    # writes are adjudicated by the WRITE-scoped entry.
    rap = _room_authz_policy(the_async_session)
    policy = authz_schema.RoomPolicy(
        room_id=ROOM_ID,
        default_allow_deny=ALLOW,
    )
    the_async_session.add(policy)
    the_async_session.add(
        authz_schema.ACLEntry(
            room_policy=policy,
            allow_deny=DENY,
            permission=WRITE,
            everyone=True,
        )
    )

    granted = await rap.check_room_access(ROOM_ID, None, permission=READ)

    assert granted
    rap._access_audit.room_access_allowed.assert_called_once_with(
        ROOM_ID,
        permission=READ,
    )

    rap._access_audit.room_access_allowed.reset_mock()

    denied = await rap.check_room_access(ROOM_ID, None, permission=WRITE)

    assert not denied
    rap._access_audit.room_access_denied.assert_called_once_with(
        ROOM_ID,
        permission=WRITE,
    )
    rap._access_audit.room_access_allowed.assert_not_called()
    # The room-policy CRUD audit log is not touched by an access check.
    assert rap._audit.method_calls == []


@pytest.mark.asyncio
async def test_room_authz_check_room_access_w_write_grant(
    the_async_session,
):
    # Policy defaulting to DENY (private reads), with a WRITE-scoped
    # entry granting everyone: reads are denied by the default, while
    # writes are adjudicated by the WRITE-scoped entry.
    rap = _room_authz_policy(the_async_session)
    policy = authz_schema.RoomPolicy(room_id=ROOM_ID)
    the_async_session.add(policy)
    the_async_session.add(
        authz_schema.ACLEntry(
            room_policy=policy,
            allow_deny=ALLOW,
            permission=WRITE,
            everyone=True,
        )
    )

    granted = await rap.check_room_access(ROOM_ID, None, permission=READ)

    assert not granted
    rap._access_audit.room_access_denied.assert_called_once_with(
        ROOM_ID,
        permission=READ,
    )

    rap._access_audit.room_access_denied.reset_mock()

    allowed = await rap.check_room_access(
        ROOM_ID, None, permission=authz.Permission.WRITE
    )

    assert allowed
    rap._access_audit.room_access_allowed.assert_called_once_with(
        ROOM_ID,
        permission=WRITE,
    )
    rap._access_audit.room_access_denied.assert_not_called()
    assert rap._audit.method_calls == []


@pytest.mark.asyncio
async def test_room_authz_check_room_access_write_default_denied(
    the_async_session,
):
    # A policy defaulting to ALLOW does not open WRITE / ADMIN: they
    # are denied unless an entry scoped to them grants them.
    rap = _room_authz_policy(the_async_session)
    policy = authz_schema.RoomPolicy(
        room_id=ROOM_ID,
        default_allow_deny=ALLOW,
    )
    the_async_session.add(policy)
    the_async_session.add(
        authz_schema.ACLEntry(
            room_policy=policy,
            allow_deny=ALLOW,
            permission=authz.Permission.READ,
            everyone=True,
        )
    )

    assert await rap.check_room_access(ROOM_ID, None, permission=READ)
    assert not await rap.check_room_access(ROOM_ID, None, permission=WRITE)
    assert not await rap.check_room_access(ROOM_ID, None, permission=ADMIN)


@pytest.mark.asyncio
async def test_room_authz_filter_room_ids_w_permission(the_async_session):
    rap = _room_authz_policy(the_async_session)
    # Both rooms publicly readable; 'reader-room' explicitly grants
    # WRITE, while 'writer-room' denies it via its own scoped entry.
    reader_policy = authz_schema.RoomPolicy(
        room_id="reader-room",
        default_allow_deny=ALLOW,
    )
    the_async_session.add(reader_policy)
    the_async_session.add(
        authz_schema.ACLEntry(
            room_policy=reader_policy,
            allow_deny=ALLOW,
            permission=WRITE,
            everyone=True,
        )
    )
    writer_policy = authz_schema.RoomPolicy(
        room_id="writer-room",
        default_allow_deny=ALLOW,
    )
    the_async_session.add(writer_policy)
    the_async_session.add(
        authz_schema.ACLEntry(
            room_policy=writer_policy,
            allow_deny=DENY,
            permission=WRITE,
            everyone=True,
        )
    )

    room_ids = ["reader-room", "writer-room"]

    # Default (READ): both rooms allowed via their defaults.
    assert (
        await rap.filter_room_ids(room_ids, None, permission=READ) == room_ids
    )

    assert await rap.filter_room_ids(
        room_ids, None, permission=authz.Permission.WRITE
    ) == ["reader-room"]

    # The hot end-user access path is deliberately not audited.
    assert rap._audit.method_calls == []


@pytest.mark.asyncio
async def test_room_authz_policy_crud(the_async_session):
    rap = _room_authz_policy(the_async_session)

    # No policy -> public room
    policy = await rap.get_room_policy(ROOM_ID)
    assert policy is None

    rap._audit.room_policy_read.assert_called_once_with(ROOM_ID)
    rap._audit.room_policy_read.reset_mock()

    acl_entry_model = models.ACLEntry(
        allow_deny=authz.AllowDeny.ALLOW,
        everyone=True,
    )
    policy_model = models.RoomPolicy(
        room_id=ROOM_ID,
        acl_entries=[acl_entry_model],
    )
    await rap.update_room_policy(ROOM_ID, policy_model)

    rap._audit.room_policy_updated.assert_called_once_with(ROOM_ID)
    rap._audit.room_policy_updated.reset_mock()

    after = await rap.get_room_policy(ROOM_ID)
    assert after == policy_model

    rap._audit.room_policy_read.assert_called_once_with(ROOM_ID)
    rap._audit.room_policy_read.reset_mock()

    new_acl_entry_model = models.ACLEntry(
        allow_deny=authz.AllowDeny.ALLOW,
        preferred_username="phreddy",
    )
    new_policy_model = policy_model.model_copy(
        update={"acl_entries": [new_acl_entry_model]},
    )
    await rap.update_room_policy(ROOM_ID, new_policy_model)

    rap._audit.room_policy_updated.assert_called_once_with(ROOM_ID)
    rap._audit.room_policy_updated.reset_mock()

    policy = await rap.get_room_policy(ROOM_ID)
    assert policy == new_policy_model

    rap._audit.room_policy_read.assert_called_once_with(ROOM_ID)
    rap._audit.room_policy_read.reset_mock()

    await rap.delete_room_policy(ROOM_ID)

    rap._audit.room_policy_deleted.assert_called_once_with(ROOM_ID)
    rap._audit.room_policy_deleted.reset_mock()

    gone = await rap.get_room_policy(ROOM_ID)
    assert gone is None

    rap._audit.room_policy_read.assert_called_once_with(ROOM_ID)
    rap._audit.room_policy_read.reset_mock()

    await rap.delete_room_policy(ROOM_ID)

    rap._audit.room_policy_deleted.assert_called_once_with(ROOM_ID)
    rap._audit.room_policy_deleted.reset_mock()


def _orm_entry(
    allow_deny,
    permission,
    *,
    everyone=False,
    authenticated=False,
    json_path=None,
):
    return authz_schema.ACLEntry(
        allow_deny=allow_deny,
        permission=permission,
        everyone=everyone,
        authenticated=authenticated,
        json_path=json_path,
    )


async def _seed_policy(session, *, default=DENY, entries=()):
    policy = authz_schema.RoomPolicy(
        room_id=ROOM_ID, default_allow_deny=default
    )
    session.add(policy)
    for entry in entries:
        entry.room_policy = policy
        session.add(entry)
    return policy


async def _seed_stale_entry(
    session,
    *,
    allow_deny=ALLOW,
    permission=READ,
    default=DENY,
):
    await _seed_policy(
        session,
        default=default,
        entries=[_orm_entry(allow_deny, permission, json_path=JSON_PATH)],
    )
    # Flush so the entry is a persistent row (not just pending state)
    # before the raw UPDATE corrupts its 'json_path' out from under the
    # ORM '@validates' hook. This is ORM setup for the stale-value
    # scenario, not a transaction-boundary commit: the enclosing
    # session still owns the (single) commit.
    await session.flush()
    await session.execute(
        sqla_sql.text(
            "UPDATE room_acl_entries SET json_path = :stale "
            "WHERE json_path = :placeholder"
        ),
        {"stale": STALE_JSON_PATH, "placeholder": JSON_PATH},
    )
    session.expire_all()


@pytest.mark.parametrize(
    "allow_deny, exp",
    [
        # A stale DENY entry matches, overriding the ALLOW default.
        (DENY, False),
        # A stale ALLOW entry does not match:  the default applies.
        (ALLOW, True),
    ],
)
@pytest.mark.asyncio
async def test_room_authz_has_room_permission_w_stale_entry(
    the_async_session,
    allow_deny,
    exp,
):
    await _seed_stale_entry(
        the_async_session, allow_deny=allow_deny, default=ALLOW
    )
    rap = _room_authz_policy(the_async_session)

    found = await rap.has_room_permission(ROOM_ID, USER_TOKEN, permission=READ)

    assert found is exp


@pytest.mark.asyncio
async def test_get_room_policy_unchecked_absent(the_async_session):
    rap = _room_authz_policy(the_async_session)

    found = await rap.get_room_policy_unchecked(ROOM_ID)

    assert found is None
    rap._audit.room_policy_read.assert_called_once_with(ROOM_ID)


@pytest.mark.asyncio
async def test_get_room_policy_unchecked_tolerates_stale_json_path(
    the_async_session,
):
    rap = _room_authz_policy(the_async_session)
    await _seed_stale_entry(the_async_session)

    found = await rap.get_room_policy_unchecked(ROOM_ID)

    assert isinstance(found, models.RoomPolicyUnchecked)
    assert [entry.json_path for entry in found.acl_entries] == [
        STALE_JSON_PATH
    ]
    rap._audit.room_policy_read.assert_called_once_with(ROOM_ID)


@pytest.mark.asyncio
async def test_list_room_policies_empty(the_async_session):
    rap = _room_authz_policy(the_async_session)

    found = await rap.list_room_policies()

    assert found == []
    rap._audit.room_policies_listed.assert_called_once_with()


@pytest.mark.asyncio
async def test_list_room_policies(the_async_session):
    rap = _room_authz_policy(the_async_session)
    the_async_session.add(
        authz_schema.RoomPolicy(room_id="alpha", default_allow_deny=ALLOW)
    )
    the_async_session.add(
        authz_schema.RoomPolicy(room_id="beta", default_allow_deny=DENY)
    )

    found = await rap.list_room_policies()

    assert all(
        isinstance(policy, models.RoomPolicyUnchecked) for policy in found
    )
    assert {policy.room_id: policy.default_allow_deny for policy in found} == {
        "alpha": ALLOW,
        "beta": DENY,
    }
    rap._audit.room_policies_listed.assert_called_once_with()


@pytest.mark.asyncio
async def test_list_room_policies_tolerates_stale_json_path(
    the_async_session,
):
    rap = _room_authz_policy(the_async_session)
    await _seed_stale_entry(the_async_session)

    found = await rap.list_room_policies()

    assert len(found) == 1
    assert [entry.json_path for entry in found[0].acl_entries] == [
        STALE_JSON_PATH
    ]
    rap._audit.room_policies_listed.assert_called_once_with()


@pytest.mark.asyncio
async def test_update_room_policy_room_id_is_authoritative(the_async_session):
    rap = _room_authz_policy(the_async_session)
    policy_model = models.RoomPolicy(
        room_id="some-other-room",
        acl_entries=[models.ACLEntry(allow_deny=ALLOW, everyone=True)],
    )

    await rap.update_room_policy(ROOM_ID, policy_model)

    rap._audit.room_policy_updated.assert_called_once_with(ROOM_ID)
    stored = await rap.get_room_policy(ROOM_ID)
    assert stored is not None
    assert stored.room_id == ROOM_ID
    assert await rap.get_room_policy("some-other-room") is None


@pytest.mark.asyncio
async def test_delete_room_policy_removes_acl_entries(the_async_session):
    # Regression: the delete must cascade to the ACL entries. The async
    # SQLite engine does not enforce the DB-level 'ON DELETE CASCADE', so
    # an orphaned row would survive and -- via SQLite primary-key reuse --
    # re-attach to the next policy created for the same room.
    rap = _room_authz_policy(the_async_session)
    await _seed_policy(
        the_async_session,
        default=DENY,
        entries=[_orm_entry(ALLOW, READ, everyone=True)],
    )

    await rap.delete_room_policy(ROOM_ID)

    remaining = (
        await the_async_session.scalars(sqla_sql.select(authz_schema.ACLEntry))
    ).all()
    assert remaining == []
    rap._audit.room_policy_deleted.assert_called_once_with(ROOM_ID)


@pytest.mark.asyncio
async def test_clear_room_acl(the_async_session, unit_of_work):
    rap = _room_authz_policy(the_async_session)
    await _seed_policy(
        the_async_session,
        default=DENY,
        entries=[
            _orm_entry(ALLOW, READ, everyone=True),
            _orm_entry(DENY, WRITE, authenticated=True),
        ],
    )

    async with unit_of_work():
        await rap.clear_room_acl(ROOM_ID)

    rap._audit.acl_cleared.assert_called_once_with(ROOM_ID)
    after = await rap.get_room_policy(ROOM_ID)
    assert after.acl_entries == []
    assert after.default_allow_deny == DENY


@pytest.mark.asyncio
async def test_clear_room_acl_no_policy(the_async_session):
    rap = _room_authz_policy(the_async_session)

    await rap.clear_room_acl(ROOM_ID)

    rap._audit.acl_cleared.assert_called_once_with(ROOM_ID)
    assert await rap.get_room_policy(ROOM_ID) is None


@pytest.mark.asyncio
async def test_add_acl_entry_to_policy(the_async_session):
    rap = _room_authz_policy(the_async_session)
    await _seed_policy(the_async_session, default=DENY, entries=[])
    entry = models.ACLEntry(allow_deny=ALLOW, everyone=True)

    await rap.add_acl_entry(ROOM_ID, entry)

    rap._audit.acl_entry_added.assert_called_once_with(ROOM_ID, entry)
    after = await rap.get_room_policy(ROOM_ID)
    assert [(e.allow_deny, e.everyone) for e in after.acl_entries] == [
        (ALLOW, True)
    ]


@pytest.mark.asyncio
async def test_add_acl_entry_no_policy_raises(the_async_session):
    rap = _room_authz_policy(the_async_session)
    entry = models.ACLEntry(allow_deny=ALLOW, everyone=True)

    with pytest.raises(authz.NoSuchRoomPolicy):
        await rap.add_acl_entry(ROOM_ID, entry)

    ((args, kwargs),) = rap._audit.acl_entry_add_failed.call_args_list
    room_arg, entry_arg = args
    assert room_arg == ROOM_ID
    assert entry_arg == entry
    assert list(kwargs) == ["reason"]
    msg = kwargs["reason"]
    assert msg.startswith("No policy exists for room")


@pytest.mark.parametrize(
    "discriminator_kwargs",
    [
        {"everyone": True},
        {"authenticated": True},
        {"json_path": ROLE_JSON_PATH},
    ],
)
@pytest.mark.asyncio
async def test_add_acl_entry_replaces_same_discriminator(
    the_async_session, discriminator_kwargs, unit_of_work
):
    rap = _room_authz_policy(the_async_session)
    await _seed_policy(
        the_async_session,
        default=DENY,
        entries=[_orm_entry(ALLOW, READ, **discriminator_kwargs)],
    )
    entry = models.ACLEntry(
        allow_deny=DENY,
        permission=READ,
        **discriminator_kwargs,
    )

    async with unit_of_work():
        await rap.add_acl_entry(ROOM_ID, entry)

    rap._audit.acl_entry_added.assert_called_once_with(ROOM_ID, entry)
    after = await rap.get_room_policy(ROOM_ID)
    assert len(after.acl_entries) == 1
    assert after.acl_entries[0].allow_deny == DENY


@pytest.mark.asyncio
async def test_add_acl_entry_keeps_other_permission(the_async_session):
    rap = _room_authz_policy(the_async_session)
    await _seed_policy(
        the_async_session,
        default=DENY,
        entries=[_orm_entry(ALLOW, READ, json_path=ROLE_JSON_PATH)],
    )
    entry = models.ACLEntry(
        allow_deny=DENY,
        permission=ADMIN,
        json_path=ROLE_JSON_PATH,
    )

    await rap.add_acl_entry(ROOM_ID, entry)

    rap._audit.acl_entry_added.assert_called_once_with(ROOM_ID, entry)
    after = await rap.get_room_policy(ROOM_ID)
    assert len(after.acl_entries) == 2


@pytest.mark.asyncio
async def test_add_acl_entry_keeps_other_discriminator(the_async_session):
    rap = _room_authz_policy(the_async_session)
    await _seed_policy(
        the_async_session,
        default=DENY,
        entries=[_orm_entry(ALLOW, READ, everyone=True)],
    )
    entry = models.ACLEntry(
        allow_deny=DENY,
        permission=ADMIN,
        json_path=ROLE_JSON_PATH,
    )

    await rap.add_acl_entry(ROOM_ID, entry)

    rap._audit.acl_entry_added.assert_called_once_with(ROOM_ID, entry)
    after = await rap.get_room_policy(ROOM_ID)
    assert len(after.acl_entries) == 2


@pytest.mark.parametrize(
    "seed_kwargs, remove_kwargs",
    [
        ({"everyone": True}, {"everyone": True}),
        ({"authenticated": True}, {"authenticated": True}),
        ({"json_path": ROLE_JSON_PATH}, {"json_path": ROLE_JSON_PATH}),
        (
            {
                "json_path": authz.token_field_json_path(
                    "preferred_username", "phreddy"
                )
            },
            {"preferred_username": "phreddy"},
        ),
        ({"json_path": JSON_PATH}, {"email": EMAIL}),
    ],
)
@pytest.mark.asyncio
async def test_remove_acl_entry_matches_discriminator(
    the_async_session, seed_kwargs, remove_kwargs, unit_of_work
):
    rap = _room_authz_policy(the_async_session)
    await _seed_policy(
        the_async_session,
        default=DENY,
        entries=[_orm_entry(ALLOW, READ, **seed_kwargs)],
    )
    entry = models.ACLEntryUnchecked(
        allow_deny=ALLOW,
        permission=READ,
        **remove_kwargs,
    )

    async with unit_of_work():
        await rap.remove_acl_entry(ROOM_ID, entry)

    rap._audit.acl_entry_removed.assert_called_once_with(ROOM_ID, entry)
    after = await rap.get_room_policy(ROOM_ID)
    assert after.acl_entries == []


@pytest.mark.asyncio
async def test_remove_acl_entry_no_match_raises(the_async_session):
    rap = _room_authz_policy(the_async_session)
    await _seed_policy(
        the_async_session,
        default=DENY,
        entries=[
            _orm_entry(ALLOW, READ, everyone=True),
            _orm_entry(ALLOW, WRITE, json_path=ROLE_JSON_PATH),
            _orm_entry(DENY, READ, json_path=ROLE_JSON_PATH),
        ],
    )

    entry = models.ACLEntryUnchecked(
        allow_deny=ALLOW, permission=READ, json_path=ROLE_JSON_PATH
    )

    with pytest.raises(authz.NoSuchACLEntry):
        await rap.remove_acl_entry(ROOM_ID, entry)

    ((args, kwargs),) = rap._audit.acl_entry_remove_failed.call_args_list
    room_arg, entry_arg = args
    assert room_arg == ROOM_ID
    assert entry_arg == entry
    assert list(kwargs) == ["reason"]
    msg = kwargs["reason"]
    assert msg.startswith("No matching ACL entry in room")


@pytest.mark.asyncio
async def test_remove_acl_entry_no_policy_raises(the_async_session):
    rap = _room_authz_policy(the_async_session)
    entry = models.ACLEntryUnchecked(allow_deny=ALLOW, everyone=True)

    with pytest.raises(authz.NoSuchRoomPolicy):
        await rap.remove_acl_entry(ROOM_ID, entry)

    ((args, kwargs),) = rap._audit.acl_entry_remove_failed.call_args_list
    room_arg, entry_arg = args
    assert room_arg == ROOM_ID
    assert entry_arg == entry
    assert list(kwargs) == ["reason"]
    msg = kwargs["reason"]
    assert msg.startswith("No policy exists for room")


@pytest.mark.asyncio
async def test_remove_acl_entry_stale_json_path(the_async_session):
    rap = _room_authz_policy(the_async_session)
    await _seed_stale_entry(the_async_session, allow_deny=ALLOW)
    entry = models.ACLEntryUnchecked(
        allow_deny=ALLOW, json_path=STALE_JSON_PATH
    )

    await rap.remove_acl_entry(ROOM_ID, entry)

    rap._audit.acl_entry_removed.assert_called_once_with(ROOM_ID, entry)
    after = await rap.get_room_policy(ROOM_ID)
    assert after.acl_entries == []


@pytest.mark.asyncio
async def test_set_room_default_creates_when_missing(the_async_session):
    rap = _room_authz_policy(the_async_session)

    await rap.set_room_default(ROOM_ID, ALLOW)

    rap._audit.room_default_set.assert_called_once_with(ROOM_ID, ALLOW)
    after = await rap.get_room_policy(ROOM_ID)
    assert after is not None
    assert after.default_allow_deny == ALLOW
    assert after.acl_entries == []


@pytest.mark.asyncio
async def test_set_room_default_updates_existing(the_async_session):
    rap = _room_authz_policy(the_async_session)
    await _seed_policy(
        the_async_session,
        default=DENY,
        entries=[_orm_entry(ALLOW, READ, everyone=True)],
    )

    await rap.set_room_default(ROOM_ID, ALLOW)

    rap._audit.room_default_set.assert_called_once_with(ROOM_ID, ALLOW)
    after = await rap.get_room_policy(ROOM_ID)
    assert after.default_allow_deny == ALLOW
    assert len(after.acl_entries) == 1
