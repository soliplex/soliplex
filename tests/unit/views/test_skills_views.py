import io
import zipfile
from unittest import mock

import fastapi
import pytest

from soliplex import authz
from soliplex import installation
from soliplex import loggers
from soliplex import skillkit_store
from soliplex.skillkit import bundle
from soliplex.skillkit import limits
from soliplex.views import skills as skills_views

THE_USER_CLAIMS = {"email": "alice@example.com"}
PUBLISHED = skillkit_store.Published(
    name="demo", version="1.0.0", sha256="ab12"
)


def _request(body=b"zip", content_type="application/zip"):
    chunks = [body] if isinstance(body, bytes) else body

    async def receive():
        body = chunks.pop(0)
        return {
            "type": "http.request",
            "body": body,
            "more_body": bool(chunks),
        }

    headers = []
    if content_type is not None:
        headers.append((b"content-type", content_type.encode()))
    return fastapi.Request(
        scope={"type": "http", "method": "POST", "headers": headers},
        receive=receive,
    )


def _policy(allowed=True):
    policy = mock.create_autospec(authz.SkillAuthorPolicy)
    policy.check_skill_author_access.return_value = allowed
    return policy


def _installation(tmp_path):
    the_installation = mock.create_autospec(installation.Installation)
    the_installation.skillkit_path = tmp_path
    return the_installation


async def _publish(request, tmp_path, policy):
    return await skills_views.publish_skill(
        request,
        the_installation=_installation(tmp_path),
        the_user_claims=THE_USER_CLAIMS,
        the_skill_authors=policy,
    )


@pytest.mark.anyio
@mock.patch("soliplex.views.skills.loggers.SkillAuthorsAuditLog")
@mock.patch("soliplex.views.skills.skillkit_store.add")
async def test_publish_skill(add, audit_klass, tmp_path):
    add.return_value = PUBLISHED
    policy = _policy()

    found = await _publish(
        _request([b"z", b"ip"], "application/zip"), tmp_path, policy
    )

    assert found == {"name": "demo", "version": "1.0.0", "sha256": "ab12"}
    policy.check_skill_author_access.assert_awaited_once_with(
        THE_USER_CLAIMS,
        resource=loggers.AUDIT_RESOURCE_SKILLKIT_SKILL,
        action=loggers.AUDIT_ACTION_CREATE,
    )
    root, body, claim = add.call_args.args
    assert (root, body) == (tmp_path, b"zip")
    await claim("demo", True)
    policy.claim_skill_name.assert_awaited_once_with(
        THE_USER_CLAIMS, "demo", has_versions=True
    )
    audit_klass.assert_called_once_with(claims=THE_USER_CLAIMS)
    audit_klass.return_value.skill_published.assert_called_once_with(
        "demo", "1.0.0", "ab12"
    )


def test_publish_skill_route():
    [route] = [
        route
        for route in skills_views.router.routes
        if isinstance(route, fastapi.routing.APIRoute)
        and route.path == "/v1/skills"
    ]

    assert route.methods == {"POST"}
    assert route.status_code == 201


@pytest.mark.anyio
@pytest.mark.parametrize(
    "content_type", [None, "application/json", "multipart/form-data"]
)
async def test_publish_skill_refuses_content_type(tmp_path, content_type):
    policy = _policy()

    with pytest.raises(fastapi.HTTPException) as exc_info:
        await _publish(_request(content_type=content_type), tmp_path, policy)

    assert exc_info.value.status_code == 415
    policy.check_skill_author_access.assert_not_awaited()


@pytest.mark.anyio
async def test_publish_skill_accepts_content_type_parameters(tmp_path):
    with mock.patch(
        "soliplex.views.skills.skillkit_store.add", return_value=PUBLISHED
    ):
        found = await _publish(
            _request(content_type="Application/Zip; foo=bar"),
            tmp_path,
            _policy(),
        )

    assert found["name"] == "demo"


@pytest.mark.anyio
async def test_publish_skill_refuses_non_author(tmp_path):
    with pytest.raises(fastapi.HTTPException) as exc_info:
        await _publish(_request(), tmp_path, _policy(allowed=False))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == loggers.AUTHZ_SKILL_AUTHOR_REQUIRED


@pytest.mark.anyio
@mock.patch("soliplex.views.skills.skillkit_store.add")
async def test_publish_skill_refuses_large_body(add, tmp_path):
    chunk = b"x" * limits.MiB
    chunks = [chunk] * (limits.MAX_UPLOAD_BYTES // limits.MiB) + [b"x"]

    with pytest.raises(fastapi.HTTPException) as exc_info:
        await _publish(_request(chunks), tmp_path, _policy())

    assert exc_info.value.status_code == 413
    add.assert_not_called()


@pytest.mark.anyio
@mock.patch("soliplex.views.skills.skillkit_store.add")
async def test_publish_skill_accepts_body_at_limit(add, tmp_path):
    add.return_value = PUBLISHED
    chunks = [b"x" * limits.MiB] * (limits.MAX_UPLOAD_BYTES // limits.MiB)

    await _publish(_request(chunks), tmp_path, _policy())

    assert len(add.call_args.args[1]) == limits.MAX_UPLOAD_BYTES


@pytest.mark.anyio
@pytest.mark.parametrize(
    "error, status, detail",
    [
        (
            bundle.BundleError(["SKILL.md: missing"]),
            422,
            ["SKILL.md: missing"],
        ),
        (
            authz.SkillNameNotYours("demo"),
            403,
            "Skill 'demo' belongs to another author",
        ),
        (
            authz.SkillNameTaken("demo"),
            409,
            "Skill 'demo' was published concurrently",
        ),
        (
            skillkit_store.VersionExists("demo", "1.0.0"),
            409,
            "demo 1.0.0 is already published",
        ),
    ],
)
@mock.patch("soliplex.views.skills.loggers.SkillAuthorsAuditLog")
@mock.patch("soliplex.views.skills.skillkit_store.add")
async def test_publish_skill_refused_by_store(
    add, audit_klass, tmp_path, error, status, detail
):
    add.side_effect = error

    with pytest.raises(fastapi.HTTPException) as exc_info:
        await _publish(_request(), tmp_path, _policy())

    assert exc_info.value.status_code == status
    assert exc_info.value.detail == detail
    audit_klass.return_value.skill_published.assert_not_called()


@pytest.mark.anyio
async def test_publish_skill_refuses_type_check_failure(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "SKILL.md",
            "---\nname: demo\ndescription: Demo.\nversion: 1.0.0\n---\n",
        )
        archive.writestr(
            "scripts/tool.py",
            'def main() -> int:\n    """Do."""\n    return "a"\n',
        )
    policy = _policy()

    with pytest.raises(fastapi.HTTPException) as exc_info:
        await _publish(_request(buffer.getvalue()), tmp_path, policy)

    assert exc_info.value.status_code == 422
    [failure] = exc_info.value.detail
    assert failure.startswith("scripts/tool.py:3:")
    assert "error[invalid-return-type]" in failure
    policy.claim_skill_name.assert_not_awaited()
