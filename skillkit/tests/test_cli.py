import pathlib
import zipfile

import httpx
import pytest

from soliplex.skillkit import auth
from soliplex.skillkit import cli
from soliplex.skillkit import limits

EXAMPLE = pathlib.Path(__file__).parents[1] / "examples" / "aviation-weather"


def test_check_passes(capsys):
    assert cli.main(["check", str(EXAMPLE)]) == 0

    out, err = capsys.readouterr()
    assert out == "aviation-weather 1.2.0: ok\n"
    assert err == ""


def test_check_fails(tmp_path, capsys):
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")

    assert cli.main(["check", str(tmp_path)]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert err.splitlines() == [
        "notes.txt: not allowed (allowed: SKILL.md, resources/**, "
        "scripts/*.py, as regular files)",
        "SKILL.md: missing",
    ]


def _skill(root, script):
    (root / "scripts").mkdir(parents=True)
    (root / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Demo.\nversion: 1.0.0\n---\n",
        encoding="utf-8",
    )
    (root / "scripts" / "tool.py").write_text(script, encoding="utf-8")
    return root


TOOL = (
    "def main(x: int = 1) -> dict:\n"
    '    """Do."""\n'
    '    print("x is", x)\n'
    "    if x < 0:\n"
    '        raise ValueError("negative")\n'
    '    return {"double": 2 * x}\n'
)


def test_check_type_checks_scripts(tmp_path, capsys):
    _skill(tmp_path, 'def main() -> int:\n    """Do."""\n    return "a"\n')

    assert cli.main(["check", str(tmp_path)]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    [failure] = err.splitlines()
    assert failure.startswith("scripts/tool.py:3:")
    assert "error[invalid-return-type]" in failure


def test_command_required(capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli.main([])

    assert exc_info.value.code == 2
    assert "usage: skillkit" in capsys.readouterr().err


def test_run_prints_stdout_and_value(tmp_path, capsys):
    _skill(tmp_path, TOOL)

    assert cli.main(["run", str(tmp_path), "tool", '{"x": 2}']) == 0

    assert capsys.readouterr() == ('x is 2\n{\n  "double": 4\n}\n', "")


def test_run_without_arguments(tmp_path, capsys):
    _skill(tmp_path, TOOL)

    assert cli.main(["run", str(tmp_path), "tool"]) == 0

    assert capsys.readouterr().out.startswith("x is 1\n")


def test_run_prints_stdout_and_error(tmp_path, capsys):
    _skill(tmp_path, TOOL)

    assert cli.main(["run", str(tmp_path), "tool", '{"x": -1}']) == 1

    assert capsys.readouterr() == ("x is -1\n", "ValueError: negative\n")


@pytest.mark.parametrize("arguments", ["{", "[1]"])
def test_run_refuses_arguments_not_an_object(tmp_path, capsys, arguments):
    _skill(tmp_path, TOOL)

    assert cli.main(["run", str(tmp_path), "tool", arguments]) == 1

    assert capsys.readouterr() == ("", "arguments: not a JSON object\n")


def test_run_checks_the_skill(tmp_path, capsys):
    _skill(tmp_path, 'def main() -> int:\n    """Do."""\n    return "a"\n')

    assert cli.main(["run", str(tmp_path), "tool"]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert "error[invalid-return-type]" in err


def test_build_writes_archive(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    assert cli.main(["build", str(EXAMPLE)]) == 0

    assert capsys.readouterr() == ("aviation-weather-1.2.0.zip\n", "")
    with zipfile.ZipFile(tmp_path / "aviation-weather-1.2.0.zip") as archive:
        names = archive.namelist()
        skill_md = archive.read("SKILL.md")
    assert names == sorted(
        path.relative_to(EXAMPLE).as_posix()
        for path in EXAMPLE.rglob("*")
        if path.is_file()
    )
    assert skill_md == (EXAMPLE / "SKILL.md").read_bytes()


def test_build_refuses_target_in_skill_directory(
    tmp_path, monkeypatch, capsys
):
    _skill(tmp_path, TOOL)
    monkeypatch.chdir(tmp_path / "scripts")

    assert cli.main(["build", ".."]) == 1

    assert capsys.readouterr() == (
        "",
        "demo-1.0.0.zip: inside the skill directory, run build from "
        "elsewhere\n",
    )
    assert not (tmp_path / "scripts" / "demo-1.0.0.zip").exists()


def test_build_refuses_failing_skill(tmp_path, monkeypatch, capsys):
    _skill(tmp_path / "skill", "def main() -> int:\n    return 1\n")
    monkeypatch.chdir(tmp_path)

    assert cli.main(["build", "skill"]) == 1

    assert capsys.readouterr().err == (
        "scripts/tool.py: main() needs a docstring\n"
    )
    assert not (tmp_path / "demo-1.0.0.zip").exists()


URL = "https://soliplex.example.com"
ISSUER = "https://idp.example.com"
TOKEN_ENDPOINT = f"{ISSUER}/token"
SKILLS = f"{URL}/api/v1/skills"


@pytest.mark.asyncio
async def test_client_timeout():
    async with cli._client() as client:
        assert client.timeout == httpx.Timeout(
            30, read=2 * limits.RUN_DEADLINE_SECS
        )


@pytest.fixture
def credentials(tmp_path, monkeypatch):
    path = tmp_path / "credentials.json"
    monkeypatch.setattr(auth, "credentials_path", lambda: path)
    return path


@pytest.fixture
def server(monkeypatch):
    """Route the CLI's requests to 'responses', keyed by URL."""
    responses: dict[str, httpx.Response] = {}
    requests: list[httpx.Request] = []

    def handle(request):
        requests.append(request)
        return responses[str(request.url)]

    monkeypatch.setattr(
        cli,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    return responses, requests


def _identity_provider(responses):
    responses[f"{URL}/api/login"] = httpx.Response(
        200,
        json={
            "corp": {
                "id": "corp",
                "title": "Corp",
                "server_url": ISSUER,
                "client_id": "skillkit",
            }
        },
    )
    responses[f"{ISSUER}/.well-known/openid-configuration"] = httpx.Response(
        200,
        json={
            "device_authorization_endpoint": f"{ISSUER}/device",
            "token_endpoint": TOKEN_ENDPOINT,
        },
    )
    responses[f"{ISSUER}/device"] = httpx.Response(
        200,
        json={
            "device_code": "dc",
            "user_code": "CODE",
            "verification_uri": f"{ISSUER}/activate",
            "expires_in": 600,
            "interval": 0,
        },
    )
    responses[TOKEN_ENDPOINT] = httpx.Response(
        200, json={"access_token": "at"}
    )


def test_login(credentials, server, capsys):
    responses, _ = server
    _identity_provider(responses)

    assert cli.main(["login", "--url", f"{URL}/"]) == 0

    out, err = capsys.readouterr()
    assert out.splitlines() == [
        f"Open {ISSUER}/activate and enter the code CODE",
        f"logged in to {URL}",
    ]
    assert err == ""
    assert auth.load(URL) == auth.Credentials("corp", "at", None, None)


def test_login_fails(credentials, server, capsys):
    responses, _ = server
    responses[f"{URL}/api/login"] = httpx.Response(200, json={})

    assert cli.main(["login", "--url", URL]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert err == f"{URL}: no identity providers\n"


def test_login_w_unwritable_credentials(tmp_path, monkeypatch, server, capsys):
    blocker = tmp_path / "blocker"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        auth, "credentials_path", lambda: blocker / "credentials.json"
    )
    _identity_provider(server[0])

    assert cli.main(["login", "--url", URL]) == 1

    _, err = capsys.readouterr()
    assert repr(str(blocker)) in err


def _archive(tmp_path):
    archive = tmp_path / "demo-1.0.0.zip"
    archive.write_bytes(b"zip bytes")
    return archive


def test_publish(tmp_path, credentials, server, capsys):
    responses, requests = server
    auth.save(URL, auth.Credentials("corp", "at", None, None))
    responses[SKILLS] = httpx.Response(
        201, json={"name": "demo", "version": "1.0.0", "sha256": "abc"}
    )

    assert cli.main(["publish", str(_archive(tmp_path)), "--url", URL]) == 0

    out, err = capsys.readouterr()
    assert out == "demo 1.0.0: published\n"
    assert err == ""
    [request] = requests
    assert request.method == "POST"
    assert request.headers["authorization"] == "Bearer at"
    assert request.headers["content-type"] == "application/zip"
    assert request.content == b"zip bytes"


@pytest.mark.parametrize(
    "response, exp_err",
    [
        (
            httpx.Response(401),
            f"session expired, run: skillkit login --url {URL}\n",
        ),
        (
            httpx.Response(422, json={"detail": ["SKILL.md: missing", "x"]}),
            "SKILL.md: missing\nx\n",
        ),
        (
            httpx.Response(409, json={"detail": "demo 1.0.0 is published"}),
            "demo 1.0.0 is published\n",
        ),
        (httpx.Response(502, text="<html>"), f"{SKILLS}: HTTP 502\n"),
    ],
)
def test_publish_refused(
    tmp_path, credentials, server, capsys, response, exp_err
):
    responses, _ = server
    auth.save(URL, auth.Credentials("corp", "at", None, None))
    responses[SKILLS] = response

    assert cli.main(["publish", str(_archive(tmp_path)), "--url", URL]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert err == exp_err


def test_publish_wo_login(tmp_path, credentials, server, capsys):
    assert cli.main(["publish", str(_archive(tmp_path)), "--url", URL]) == 1

    _, err = capsys.readouterr()
    assert err == f"not logged in, run: skillkit login --url {URL}\n"


def test_publish_wo_archive(tmp_path, credentials, server, capsys):
    missing = tmp_path / "missing.zip"

    assert cli.main(["publish", str(missing), "--url", URL]) == 1

    _, err = capsys.readouterr()
    assert repr(str(missing)) in err


def test_publish_unreachable(tmp_path, credentials, monkeypatch, capsys):
    refused = "connection refused"

    def refuse(request):
        raise httpx.ConnectError(refused, request=request)

    monkeypatch.setattr(
        cli,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(refuse)),
    )
    auth.save(URL, auth.Credentials("corp", "at", None, None))

    assert cli.main(["publish", str(_archive(tmp_path)), "--url", URL]) == 1

    _, err = capsys.readouterr()
    assert err == f"{refused}\n"
