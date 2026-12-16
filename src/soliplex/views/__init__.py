from __future__ import annotations

import fastapi
from fastapi import responses
from fastapi import security
from sqlalchemy.ext import asyncio as sqla_asyncio

from soliplex import authn as authn_module
from soliplex import installation as installation_module
from soliplex import loggers
from soliplex import util

router = fastapi.APIRouter()

depend_the_installation = installation_module.depend_the_installation
Installation = installation_module.Installation
HTTPAuthorizationCredentials = security.HTTPAuthorizationCredentials


async def get_the_unauth_logger(
    request: fastapi.Request,
    the_installation: Installation = depend_the_installation,
) -> loggers.LogWrapper:
    headers_extras = {}

    ic = the_installation._config
    for extra_id, header_id in ic.logging_headers_map.items():
        header_value = request.headers.get(header_id)
        if header_value is not None:
            headers_extras[extra_id] = header_value

    return loggers.LogWrapper(
        loggers.AUTHN_LOGGER_NAME,
        the_installation=the_installation,
        **headers_extras,
    )


depend_the_unauth_logger = fastapi.Depends(get_the_unauth_logger)


async def get_the_user_claims(
    the_installation: Installation = depend_the_installation,
    the_unauth_logger: loggers.LogWrapper = depend_the_unauth_logger,
    token: HTTPAuthorizationCredentials = authn_module.oauth2_predicate,
) -> authn_module.UserClaims:
    the_unauth_logger.debug(loggers.AUTHN_GET_USER_CLAIMS)

    try:
        return authn_module.authenticate(
            the_installation=the_installation,
            logger=the_unauth_logger,
            token=token,
        )
    except fastapi.HTTPException:
        the_unauth_logger.error(  # noqa: TRY400 `authenticate' logged details
            loggers.AUTHN_GET_USER_CLAIMS_FAILED,
        )
        raise


depend_the_user_claims = fastapi.Depends(get_the_user_claims)


async def get_the_authn_cookie_claims(
    request: fastapi.Request,
    the_installation: Installation = depend_the_installation,
    the_unauth_logger: loggers.LogWrapper = depend_the_unauth_logger,
) -> authn_module.UserClaims:
    """Return the claims held in the authn cookie set at login

    In no-auth mode, return the no-auth user's claims, regardless
    whether the cookie is present.

    Raises:

    - 'fastapi.HTTPException' (401) if the request has no authn cookie.
    - 'fastapi.HTTPException' (401) if the cookie does not verify (see
      'authn.load_authn_cookie').
    """
    if the_installation.auth_disabled:
        return installation_module.NO_AUTH_MODE_USER_TOKEN

    cookie = request.cookies.get(authn_module.AUTHN_COOKIE_NAME)

    if cookie is None:
        the_unauth_logger.info(loggers.AUTHN_COOKIE_NOT_SET)
        raise fastapi.HTTPException(
            status_code=401,
            detail=loggers.AUTHN_COOKIE_NOT_SET,
        )

    claims, reason = authn_module.load_authn_cookie(the_installation, cookie)

    if claims is None:
        the_unauth_logger.info(loggers.AUTHN_COOKIE_INVALID, reason=reason)
        raise fastapi.HTTPException(
            status_code=401,
            detail=loggers.AUTHN_COOKIE_INVALID,
        )

    return claims


depend_the_authn_cookie_claims = fastapi.Depends(get_the_authn_cookie_claims)


async def get_the_logger(
    the_unauth_logger: loggers.LogWrapper = depend_the_unauth_logger,
    the_user_claims: authn_module.UserClaims = depend_the_user_claims,
) -> loggers.LogWrapper:
    claims_extras = {}

    ic = the_unauth_logger.installation._config

    for extra_id, claim_id in ic.logging_claims_map.items():
        claim_value = the_user_claims.get(claim_id)
        if claim_value is not None:
            claims_extras[extra_id] = claim_value

    return the_unauth_logger.bind(
        loggers.SOLIPLEX_LOGGER_NAME,
        **claims_extras,
    )


depend_the_logger = fastapi.Depends(get_the_logger)


async def get_the_admin_user_policy(
    request: fastapi.Request,
    the_user_claims: authn_module.UserClaims = depend_the_user_claims,
):
    # Imported lazily: 'authz.persistence' pulls in 'authz', which imports
    # nothing from 'views', but the lazy form mirrors the engine's other
    # policy construction and keeps module import order robust.
    from soliplex.authz import persistence

    engine = request.state.authorization_engine
    async with sqla_asyncio.AsyncSession(bind=engine) as session:
        # One transaction per request: the policy methods no longer
        # commit, so the request owns the unit of work.
        async with session.begin():
            yield persistence.AdminUserPolicy(session, the_user_claims)


depend_the_admin_user_policy = fastapi.Depends(
    get_the_admin_user_policy,
    scope="function",  # commit before return
)


async def get_the_skill_author_policy(
    request: fastapi.Request,
    the_user_claims: authn_module.UserClaims = depend_the_user_claims,
):
    from soliplex.authz import persistence

    engine = request.state.authorization_engine
    async with sqla_asyncio.AsyncSession(bind=engine) as session:
        async with session.begin():
            yield persistence.SkillAuthorPolicy(session, the_user_claims)


depend_the_skill_author_policy = fastapi.Depends(
    get_the_skill_author_policy,
    scope="function",  # commit before return
)


async def get_the_authn_cookie_admin_user_policy(
    request: fastapi.Request,
    the_user_claims: authn_module.UserClaims = depend_the_authn_cookie_claims,
):
    from soliplex.authz import persistence

    engine = request.state.authorization_engine
    async with sqla_asyncio.AsyncSession(bind=engine) as session:
        async with session.begin():
            yield persistence.AdminUserPolicy(session, the_user_claims)


depend_the_authn_cookie_admin_user_policy = fastapi.Depends(
    get_the_authn_cookie_admin_user_policy,
    scope="function",  # commit before return
)


async def get_the_room_authz_policy(
    request: fastapi.Request,
    the_user_claims: authn_module.UserClaims = depend_the_user_claims,
):
    from soliplex.authz import persistence

    engine = request.state.authorization_engine
    async with sqla_asyncio.AsyncSession(bind=engine) as session:
        # One transaction per request: the policy methods no longer
        # commit, so the request owns the unit of work.
        async with session.begin():
            yield persistence.RoomAuthorizationPolicy(session, the_user_claims)


depend_the_room_authz_policy = fastapi.Depends(
    get_the_room_authz_policy,
    scope="function",  # commit before return
)


#   'process_control' canary
@util.logfire_span("GET /ok")
@router.get(
    "/ok", response_class=responses.PlainTextResponse, tags=["process"]
)
async def health_check() -> str:
    """Check that the server is up and running.

    Primarily for use within a process composer environment.
    """
    return "OK"


# testing and validation

CHECK_HEADERS_VALUE_TYPE = str | None | dict[str, str]


@util.logfire_span("GET /check-headers")
@router.get("/check-headers", tags=["debug"])
async def check_headers(
    request: fastapi.Request,
) -> dict[str, CHECK_HEADERS_VALUE_TYPE]:  # pragma: NO COVER
    """Dump request headers for debugging"""
    return_to = "https://google.com"
    redirect_uri = request.url_for("health_check")
    redirect_uri = redirect_uri.replace_query_params(return_to=return_to)
    # redirect_uri = redirect_uri.replace(netloc=redirect_uri.netloc + '/api')
    return {
        "X-Forwarded-For": request.headers.get("x-forwarded-for"),
        "X-Forwarded-Proto": request.headers.get("x-forwarded-proto"),
        "X-Forwarded-Host": request.headers.get("x-forwarded-host"),
        "X-Forwarded-Port": request.headers.get("x-forwarded-port"),
        "X-Real-IP": request.headers.get("x-real-ip"),
        "Host": request.headers.get("host"),
        "redirect_uri": str(redirect_uri),
        "headers": request.headers,
    }
