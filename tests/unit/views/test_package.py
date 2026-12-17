import contextlib
from unittest import mock

import fastapi
import pytest

from soliplex import authn
from soliplex import installation
from soliplex import loggers
from soliplex import views
from soliplex.config import installation as config_installation

EMAIL = "phreddy@example.com"
THE_USER_CLAIMS = {
    "email": EMAIL,
}
ROOM_ID = "test-room"


@pytest.fixture
def the_installation():
    result = mock.create_autospec(installation.Installation)
    result._config = mock.create_autospec(
        config_installation.InstallationConfig
    )
    return result


@pytest.mark.anyio
@pytest.mark.parametrize("w_header_map", [{}, {"frob": "X-Foo"}])
@pytest.mark.parametrize("w_headers", [{}, {"X-Foo": "bar", "X-Spam": "qux"}])
@mock.patch("soliplex.loggers.LogWrapper")
async def test_get_the_unauth_logger(
    lw_klass,
    the_installation,
    w_headers,
    w_header_map,
):
    request = mock.create_autospec(fastapi.Request)
    request.headers = w_headers

    the_installation._config.logging_headers_map = w_header_map

    lw = lw_klass.return_value = mock.AsyncMock()

    found = await views.get_the_unauth_logger(
        request=request,
        the_installation=the_installation,
    )

    assert found is lw

    if w_headers and w_header_map:
        exp_extras = {"frob": "bar"}
    else:
        exp_extras = {}

    lw_klass.assert_called_once_with(
        loggers.AUTHN_LOGGER_NAME,
        the_installation=the_installation,
        **exp_extras,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "code, msg",
    [
        (None, None),
        (401, authn.JWT_VALIDATION_NO_TOKEN),
        (401, authn.JWT_VALIDATION_INVALID_TOKEN),
    ],
)
@mock.patch("soliplex.authn.authenticate", autospec=True)
async def test_get_the_user_claims(auth_fn, the_installation, code, msg):
    token = object()
    the_unauth_logger = mock.create_autospec(loggers.LogWrapper)

    if code is not None:
        auth_fn.side_effect = fastapi.HTTPException(
            status_code=code,
            detail=msg,
        )
        expectation = pytest.raises(fastapi.HTTPException)
    else:
        expectation = contextlib.nullcontext(None)

    with expectation as expected:
        found = await views.get_the_user_claims(
            the_installation=the_installation,
            the_unauth_logger=the_unauth_logger,
            token=token,
        )

    the_unauth_logger.debug.assert_called_once_with(
        loggers.AUTHN_GET_USER_CLAIMS,
    )

    if expected is None:
        assert found is auth_fn.return_value
        the_unauth_logger.error.assert_not_called()
    else:
        assert expected.value.status_code == code
        assert expected.value.detail == msg
        the_unauth_logger.error.assert_called_once_with(
            loggers.AUTHN_GET_USER_CLAIMS_FAILED,
        )

    auth_fn.assert_called_once_with(
        the_installation=the_installation,
        logger=the_unauth_logger,
        token=token,
    )


COOKIE_VALUE = "cookie-value"


def _make_cookie_request(cookie):
    headers = []
    if cookie is not None:
        headers.append(
            (b"cookie", f"{authn.AUTHN_COOKIE_NAME}={cookie}".encode())
        )
    return fastapi.Request(scope={"type": "http", "headers": headers})


@pytest.mark.anyio
@mock.patch("soliplex.authn.load_authn_cookie", autospec=True)
async def test_get_the_authn_cookie_claims_w_auth_disabled(
    load_authn_cookie,
    the_installation,
):
    the_installation.auth_disabled = True
    the_unauth_logger = mock.create_autospec(loggers.LogWrapper)
    request = _make_cookie_request(COOKIE_VALUE)

    found = await views.get_the_authn_cookie_claims(
        request=request,
        the_installation=the_installation,
        the_unauth_logger=the_unauth_logger,
    )

    assert found is installation.NO_AUTH_MODE_USER_TOKEN
    load_authn_cookie.assert_not_called()
    the_unauth_logger.error.assert_not_called()


@pytest.mark.anyio
@mock.patch("soliplex.authn.load_authn_cookie", autospec=True)
async def test_get_the_authn_cookie_claims_wo_cookie(
    load_authn_cookie,
    the_installation,
):
    the_installation.auth_disabled = False
    the_unauth_logger = mock.create_autospec(loggers.LogWrapper)
    request = _make_cookie_request(None)

    with pytest.raises(fastapi.HTTPException) as exc:
        await views.get_the_authn_cookie_claims(
            request=request,
            the_installation=the_installation,
            the_unauth_logger=the_unauth_logger,
        )

    assert exc.value.status_code == 401
    assert exc.value.detail == loggers.AUTHN_COOKIE_NOT_SET
    the_unauth_logger.info.assert_called_once_with(
        loggers.AUTHN_COOKIE_NOT_SET,
    )
    load_authn_cookie.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("w_valid", [False, True])
@mock.patch("soliplex.authn.load_authn_cookie", autospec=True)
async def test_get_the_authn_cookie_claims_w_cookie(
    load_authn_cookie,
    the_installation,
    w_valid,
):
    the_installation.auth_disabled = False
    the_unauth_logger = mock.create_autospec(loggers.LogWrapper)
    load_authn_cookie.return_value = (
        (THE_USER_CLAIMS, None) if w_valid else (None, "testing")
    )
    request = _make_cookie_request(COOKIE_VALUE)

    if w_valid:
        expectation = contextlib.nullcontext(None)
    else:
        expectation = pytest.raises(fastapi.HTTPException)

    with expectation as expected:
        found = await views.get_the_authn_cookie_claims(
            request=request,
            the_installation=the_installation,
            the_unauth_logger=the_unauth_logger,
        )

    if expected is None:
        assert found is THE_USER_CLAIMS
        the_unauth_logger.error.assert_not_called()
    else:
        assert expected.value.status_code == 401
        assert expected.value.detail == loggers.AUTHN_COOKIE_INVALID
        the_unauth_logger.info.assert_called_once_with(
            loggers.AUTHN_COOKIE_INVALID,
            reason="testing",
        )

    load_authn_cookie.assert_called_once_with(the_installation, COOKIE_VALUE)


@pytest.mark.anyio
@pytest.mark.parametrize("w_claims_map", [{}, {"user_id": "email"}])
@pytest.mark.parametrize("w_claims", [{}, THE_USER_CLAIMS])
async def test_get_the_logger(the_installation, w_claims, w_claims_map):
    the_installation._config.logging_claims_map = w_claims_map

    the_unauth_logger = mock.create_autospec(loggers.LogWrapper)
    the_unauth_logger.installation = the_installation

    found = await views.get_the_logger(
        the_unauth_logger=the_unauth_logger,
        the_user_claims=w_claims,
    )

    assert found is the_unauth_logger.bind.return_value

    if w_claims_map and w_claims:
        the_unauth_logger.bind.assert_called_once_with(
            loggers.SOLIPLEX_LOGGER_NAME,
            user_id=EMAIL,
        )
    else:
        the_unauth_logger.bind.assert_called_once_with(
            loggers.SOLIPLEX_LOGGER_NAME,
        )


@pytest.mark.anyio
@mock.patch("soliplex.authz.persistence.SkillAuthorPolicy")
async def test_get_the_skill_author_policy(sap_klass, fake_async_session):
    engine = object()
    request = fastapi.Request(scope={"type": "http"})
    request.state.authorization_engine = engine

    with mock.patch(
        "sqlalchemy.ext.asyncio.AsyncSession",
        new=fake_async_session.cls,
    ):
        policies = [
            policy
            async for policy in views.get_the_skill_author_policy(
                request, THE_USER_CLAIMS
            )
        ]

    assert policies == [sap_klass.return_value]
    sap_klass.assert_called_once_with(
        fake_async_session.session,
        THE_USER_CLAIMS,
    )
    fake_async_session.cls.assert_called_once_with(bind=engine)


@pytest.mark.anyio
@mock.patch("soliplex.authz.persistence.AdminUserPolicy")
async def test_get_the_admin_user_policy(ap_klass, fake_async_session):
    engine = object()
    request = fastapi.Request(scope={"type": "http"})
    request.state.authorization_engine = engine

    counter = 0

    with mock.patch(
        "sqlalchemy.ext.asyncio.AsyncSession",
        new=fake_async_session.cls,
    ):
        async for policy in views.get_the_admin_user_policy(
            request, THE_USER_CLAIMS
        ):
            assert policy is ap_klass.return_value
            counter += 1

    assert counter == 1

    ap_klass.assert_called_once_with(
        fake_async_session.session,
        THE_USER_CLAIMS,
    )
    fake_async_session.cls.assert_called_once_with(bind=engine)


@pytest.mark.anyio
@mock.patch("soliplex.authz.persistence.AdminUserPolicy")
async def test_get_the_authn_cookie_admin_user_policy(
    ap_klass, fake_async_session
):
    engine = object()
    request = fastapi.Request(scope={"type": "http"})
    request.state.authorization_engine = engine

    counter = 0

    with mock.patch(
        "sqlalchemy.ext.asyncio.AsyncSession",
        new=fake_async_session.cls,
    ):
        async for policy in views.get_the_authn_cookie_admin_user_policy(
            request, THE_USER_CLAIMS
        ):
            assert policy is ap_klass.return_value
            counter += 1

    assert counter == 1

    ap_klass.assert_called_once_with(
        fake_async_session.session,
        THE_USER_CLAIMS,
    )
    fake_async_session.cls.assert_called_once_with(bind=engine)


@pytest.mark.anyio
@mock.patch("soliplex.authz.persistence.RoomAuthorizationPolicy")
async def test_get_the_room_authz_policy(rap_klass, fake_async_session):
    engine = object()
    request = fastapi.Request(scope={"type": "http"})
    request.state.authorization_engine = engine

    counter = 0

    with mock.patch(
        "sqlalchemy.ext.asyncio.AsyncSession",
        new=fake_async_session.cls,
    ):
        async for policy in views.get_the_room_authz_policy(
            request, THE_USER_CLAIMS
        ):
            assert policy is rap_klass.return_value
            counter += 1

    assert counter == 1

    rap_klass.assert_called_once_with(
        fake_async_session.session,
        THE_USER_CLAIMS,
    )
    fake_async_session.cls.assert_called_once_with(bind=engine)


@pytest.mark.anyio
async def test_health_check():
    response = await views.health_check()

    assert response == "OK"
