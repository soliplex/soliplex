"""Upload endpoint for skillkit skill versions."""

from __future__ import annotations

import fastapi

from soliplex import authn
from soliplex import authz
from soliplex import installation
from soliplex import loggers
from soliplex import skillkit_store
from soliplex import views
from soliplex.skillkit import bundle
from soliplex.skillkit import limits

router = fastapi.APIRouter(tags=["skills"])

depend_the_installation = installation.depend_the_installation
depend_the_user_claims = views.depend_the_user_claims
depend_the_skill_author_policy = views.depend_the_skill_author_policy

ZIP_MEDIA_TYPE = "application/zip"


async def _read_body(request: fastapi.Request) -> bytes:
    """Return the request body, refusing one over the upload limit."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limits.MAX_UPLOAD_BYTES:
            raise fastapi.HTTPException(
                status_code=413,
                detail=f"body over {limits.MAX_UPLOAD_BYTES} bytes",
            )
    return bytes(body)


# FastAPI parses an 'UploadFile' or form parameter in full before the
# endpoint runs, so the body is read here, under the size limit.
@router.post("/v1/skills", status_code=201)
async def publish_skill(
    request: fastapi.Request,
    the_installation: installation.Installation = depend_the_installation,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_skill_authors: authz.SkillAuthorPolicy = (
        depend_the_skill_author_policy
    ),
) -> dict:
    """Publish a skill version, sent as a zip archive request body."""
    content_type = request.headers.get("content-type", "")
    if content_type.split(";")[0].strip().lower() != ZIP_MEDIA_TYPE:
        raise fastapi.HTTPException(
            status_code=415, detail=f"body must be {ZIP_MEDIA_TYPE}"
        )

    if not await the_skill_authors.check_skill_author_access(
        the_user_claims,
        resource=loggers.AUDIT_RESOURCE_SKILLKIT_SKILL,
        action=loggers.AUDIT_ACTION_CREATE,
    ):
        raise fastapi.HTTPException(
            status_code=403, detail=loggers.AUTHZ_SKILL_AUTHOR_REQUIRED
        )

    body = await _read_body(request)

    async def claim(name: str, has_versions: bool) -> None:
        await the_skill_authors.claim_skill_name(
            the_user_claims, name, has_versions=has_versions
        )

    try:
        published = await skillkit_store.add(
            the_installation.skillkit_path, body, claim
        )
    except bundle.BundleError as exc:
        raise fastapi.HTTPException(
            status_code=422, detail=exc.failures
        ) from None
    except authz.SkillNameNotYours as exc:
        raise fastapi.HTTPException(status_code=403, detail=str(exc)) from None
    except (authz.SkillNameTaken, skillkit_store.VersionExists) as exc:
        raise fastapi.HTTPException(status_code=409, detail=str(exc)) from None

    loggers.SkillAuthorsAuditLog(claims=the_user_claims).skill_published(
        published.name, published.version, published.sha256
    )
    return {
        "name": published.name,
        "version": published.version,
        "sha256": published.sha256,
    }
