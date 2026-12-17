import json
import sys
import time
import urllib.parse

import httpx
import pytest

from soliplex.skillkit import auth

URL = "https://soliplex.example.com"
ISSUER = "https://idp.example.com/realms/corp"
DEVICE = "https://idp.example.com/device"
TOKEN = "https://idp.example.com/token"
ACTIVATE = "https://idp.example.com/activate"


def _provider(provider_id="corp", scope="openid profile"):
    return {
        "id": provider_id,
        "title": provider_id.title(),
        "server_url": ISSUER,
        "token_validation_pem": "",
        "client_id": "skillkit",
        "scope": scope,
    }


DISCOVERY = {"device_authorization_endpoint": DEVICE, "token_endpoint": TOKEN}
DEVICE_GRANT = {
    "device_code": "device-code",
    "user_code": "ABCD-EFGH",
    "verification_uri": ACTIVATE,
    "expires_in": 600,
    "interval": 2,
}
PENDING = (400, {"error": "authorization_pending"})
SLOW_DOWN = (400, {"error": "slow_down"})
ISSUED = (
    200,
    {"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 300},
)


class IdP:
    """The soliplex server's '/api/login' and one identity provider."""

    def __init__(
        self, tokens=(), providers=None, discovery=DISCOVERY, grant=None
    ):
        self.grant = DEVICE_GRANT | (grant or {})
        self.on_poll = lambda: None
        self.providers = (
            {"corp": _provider()} if providers is None else providers
        )
        self.discovery = discovery
        self.tokens = list(tokens)
        self.forms: dict[str, list[dict[str, str]]] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "POST":
            form = dict(urllib.parse.parse_qsl(request.content.decode()))
            self.forms.setdefault(url, []).append(form)
        if url == f"{URL}/api/login":
            return httpx.Response(200, json=self.providers)
        if url == f"{ISSUER}/.well-known/openid-configuration":
            return httpx.Response(200, json=self.discovery)
        if url == DEVICE:
            return httpx.Response(200, json=self.grant)
        assert url == TOKEN
        self.on_poll()
        status, body = self.tokens.pop(0)
        return httpx.Response(status, json=body)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))


@pytest.fixture(autouse=True)
def credentials_file(tmp_path, monkeypatch):
    path = tmp_path / "soliplex-skillkit" / "credentials.json"
    monkeypatch.setattr(auth, "credentials_path", lambda: path)
    return path


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        self.now += seconds


class Sleeps(list):
    async def __call__(self, seconds):
        self.append(seconds)


def _saved(expires_at=None, refresh_token="rt-0", provider="corp"):
    auth.save(
        URL,
        auth.Credentials(
            provider=provider,
            access_token="at-0",
            refresh_token=refresh_token,
            expires_at=expires_at,
        ),
    )


@pytest.mark.parametrize(
    "platform, env, exp_parts",
    [
        ("linux", {"XDG_CONFIG_HOME": "xdg"}, ("xdg",)),
        ("linux", {}, ("home", ".config")),
        ("win32", {"APPDATA": "appdata"}, ("appdata",)),
    ],
)
def test_credentials_path(monkeypatch, tmp_path, platform, env, exp_parts):
    monkeypatch.undo()
    for name in ("XDG_CONFIG_HOME", "APPDATA"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, str(tmp_path / value))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setattr(sys, "platform", platform)

    found = auth.credentials_path()

    assert found == tmp_path.joinpath(
        *exp_parts, "soliplex-skillkit", "credentials.json"
    )


def test_load_wo_file():
    assert auth.load(URL) is None


def test_save_keeps_other_servers(credentials_file):
    other = auth.Credentials("corp", "other", None, None)
    auth.save("https://other.example.com", other)
    _saved(expires_at=12.5)

    assert auth.load(URL) == auth.Credentials("corp", "at-0", "rt-0", 12.5)
    assert auth.load("https://other.example.com") == other
    assert auth.load("https://missing.example.com") is None
    assert set(json.loads(credentials_file.read_text())) == {
        URL,
        "https://other.example.com",
    }


@pytest.mark.asyncio
async def test_login(credentials_file):
    idp = IdP(tokens=[PENDING, SLOW_DOWN, PENDING, ISSUED])
    shown = []
    sleeps = Sleeps()
    before = time.time()

    async with idp.client() as client:
        found = await auth.login(client, URL, show=shown.append, sleep=sleeps)

    assert found == auth.load(URL)
    assert (found.provider, found.access_token, found.refresh_token) == (
        "corp",
        "at-1",
        "rt-1",
    )
    assert found.expires_at is not None
    assert before + 300 <= found.expires_at <= time.time() + 300
    assert idp.forms[DEVICE] == [
        {"client_id": "skillkit", "scope": "openid profile"}
    ]
    assert (
        idp.forms[TOKEN]
        == [
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "device_code": "device-code",
                "client_id": "skillkit",
            }
        ]
        * 4
    )
    assert sleeps == [2, 2, 7, 7]
    assert shown == [f"Open {ACTIVATE} and enter the code ABCD-EFGH"]


@pytest.mark.asyncio
async def test_login_wo_scope_expiry_or_refresh_token():
    idp = IdP(
        tokens=[(200, {"access_token": "at-1"})],
        providers={"corp": _provider(scope=None)},
    )

    async with idp.client() as client:
        found = await auth.login(
            client, URL, show=lambda _: None, sleep=Sleeps()
        )

    assert found == auth.Credentials("corp", "at-1", None, None)
    assert idp.forms[DEVICE] == [{"client_id": "skillkit"}]


@pytest.mark.asyncio
async def test_login_asks_for_provider():
    idp = IdP(
        tokens=[ISSUED],
        providers={"corp": _provider(), "lab": _provider("lab")},
    )
    shown = []
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return "lab"

    async with idp.client() as client:
        found = await auth.login(
            client, URL, ask=ask, show=shown.append, sleep=Sleeps()
        )

    assert found.provider == "lab"
    assert shown[:2] == ["corp: Corp", "lab: Lab"]
    assert asked == ["provider: "]


@pytest.mark.parametrize(
    "providers, discovery, tokens, answer, exp_message",
    [
        ({}, DISCOVERY, [], None, f"{URL}: no identity providers"),
        (
            {"corp": _provider(), "lab": _provider("lab")},
            DISCOVERY,
            [],
            "other",
            "other: no such provider",
        ),
        (
            None,
            {"token_endpoint": TOKEN},
            [],
            None,
            "corp: the identity provider offers no device authorization",
        ),
        (
            None,
            DISCOVERY,
            [PENDING, (400, {"error": "expired_token"})],
            None,
            f"the code expired, run: skillkit login --url {URL}",
        ),
        (
            None,
            DISCOVERY,
            [(400, {"error": "access_denied"})],
            None,
            "corp: login refused (access_denied)",
        ),
    ],
)
@pytest.mark.asyncio
async def test_login_fails(providers, discovery, tokens, answer, exp_message):
    idp = IdP(tokens=tokens, providers=providers, discovery=discovery)

    async with idp.client() as client:
        with pytest.raises(auth.Failure) as exc_info:
            await auth.login(
                client,
                URL,
                ask=lambda _: answer,
                show=lambda _: None,
                sleep=Sleeps(),
            )

    assert str(exc_info.value) == exp_message
    assert auth.load(URL) is None


@pytest.mark.asyncio
async def test_login_stops_when_code_expires():
    idp = IdP(
        tokens=[PENDING, PENDING], grant={"expires_in": 3, "interval": 0}
    )
    clock = Clock()

    def slow_poll():
        clock.now += 2

    idp.on_poll = slow_poll

    async with idp.client() as client:
        with pytest.raises(auth.Failure) as exc_info:
            await auth.login(
                client,
                URL,
                show=lambda _: None,
                sleep=clock.sleep,
                clock=clock,
            )

    assert str(exc_info.value) == (
        f"the code expired, run: skillkit login --url {URL}"
    )
    assert len(idp.forms[TOKEN]) == 2


@pytest.mark.parametrize(
    "response, exp_message",
    [
        (httpx.Response(503), f"{URL}/api/login: HTTP 503"),
        (httpx.Response(200, text="<html>"), f"{URL}/api/login: not JSON"),
    ],
)
@pytest.mark.asyncio
async def test_login_w_bad_server_response(response, exp_message):
    transport = httpx.MockTransport(lambda request: response)

    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(auth.Failure) as exc_info:
            await auth.login(client, URL, show=lambda _: None, sleep=Sleeps())

    assert str(exc_info.value) == exp_message


@pytest.mark.asyncio
async def test_access_token_wo_login():
    async with IdP().client() as client:
        with pytest.raises(auth.Failure) as exc_info:
            await auth.access_token(client, URL)

    assert str(exc_info.value) == (
        f"not logged in, run: skillkit login --url {URL}"
    )


@pytest.mark.parametrize("expires_in", [None, 31])
@pytest.mark.asyncio
async def test_access_token_unexpired(expires_in):
    expires_at = None if expires_in is None else time.time() + expires_in
    _saved(expires_at=expires_at)
    idp = IdP()

    async with idp.client() as client:
        found = await auth.access_token(client, URL)

    assert found == "at-0"
    assert idp.forms == {}


@pytest.mark.parametrize(
    "response, exp_refresh_token",
    [
        (ISSUED, "rt-1"),
        ((200, {"access_token": "at-1", "expires_in": 300}), "rt-0"),
    ],
)
@pytest.mark.asyncio
async def test_access_token_refreshes(response, exp_refresh_token):
    _saved(expires_at=time.time() + 29)
    idp = IdP(tokens=[response])

    async with idp.client() as client:
        found = await auth.access_token(client, URL)

    assert found == "at-1"
    assert idp.forms[TOKEN] == [
        {
            "grant_type": "refresh_token",
            "refresh_token": "rt-0",
            "client_id": "skillkit",
        }
    ]
    saved = auth.load(URL)
    assert saved is not None
    assert (saved.access_token, saved.refresh_token) == (
        "at-1",
        exp_refresh_token,
    )


@pytest.mark.parametrize(
    "refresh_token, provider, tokens",
    [
        (None, "corp", []),
        ("rt-0", "gone", []),
        ("rt-0", "corp", [(400, {"error": "invalid_grant"})]),
    ],
)
@pytest.mark.asyncio
async def test_access_token_session_expired(refresh_token, provider, tokens):
    _saved(
        expires_at=time.time(), refresh_token=refresh_token, provider=provider
    )

    async with IdP(tokens=tokens).client() as client:
        with pytest.raises(auth.Failure) as exc_info:
            await auth.access_token(client, URL)

    assert str(exc_info.value) == (
        f"session expired, run: skillkit login --url {URL}"
    )
