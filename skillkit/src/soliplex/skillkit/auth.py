"""Sign in to a soliplex server with the OAuth device authorization grant.

The tokens are kept per server in the credentials file, for 'publish'.
"""

import asyncio
import collections.abc
import dataclasses
import json
import os
import pathlib
import sys
import tempfile
import time

import httpx

DEVICE_CODE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
REFRESH_MARGIN = 30
SLOW_DOWN_SECONDS = 5
DEFAULT_INTERVAL = 5


class Failure(Exception):
    pass


class Refused(Failure):
    def __init__(self, subject: str, reason: str):
        super().__init__(f"{subject}: {reason}")


class LoginRequired(Failure):
    def __init__(self, url: str, reason: str):
        super().__init__(f"{reason}, run: skillkit login --url {url}")


@dataclasses.dataclass(frozen=True)
class Credentials:
    provider: str
    access_token: str
    refresh_token: str | None
    expires_at: float | None


def credentials_path() -> pathlib.Path:
    if sys.platform == "win32":
        base = pathlib.Path(os.environ["APPDATA"])
    elif "XDG_CONFIG_HOME" in os.environ:
        base = pathlib.Path(os.environ["XDG_CONFIG_HOME"])
    else:
        base = pathlib.Path.home() / ".config"
    return base / "soliplex-skillkit" / "credentials.json"


def _read_all(path: pathlib.Path) -> dict[str, dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def load(url: str) -> Credentials | None:
    entry = _read_all(credentials_path()).get(url)
    return None if entry is None else Credentials(**entry)


def save(url: str, credentials: Credentials) -> None:
    """Store 'credentials' for 'url' in a file only its owner reads."""
    path = credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    entries = _read_all(path)
    entries[url] = dataclasses.asdict(credentials)
    # 'mkstemp' creates the file with mode '0600'.
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(entries, stream, indent=2)
    os.replace(temporary, path)


def _json(response: httpx.Response) -> dict:
    if not response.is_success:
        raise Refused(str(response.url), f"HTTP {response.status_code}")
    try:
        return response.json()
    except json.JSONDecodeError:
        raise Refused(str(response.url), "not JSON") from None


async def providers(client: httpx.AsyncClient, url: str) -> dict[str, dict]:
    return _json(await client.get(f"{url}/api/login"))


async def discover(client: httpx.AsyncClient, provider: dict) -> dict:
    issuer = provider["server_url"].rstrip("/")
    return _json(
        await client.get(f"{issuer}/.well-known/openid-configuration")
    )


def _issued(provider: dict, body: dict, refresh_token: str | None = None):
    expires_in = body.get("expires_in")
    return Credentials(
        provider=provider["id"],
        access_token=body["access_token"],
        refresh_token=body.get("refresh_token", refresh_token),
        expires_at=None if expires_in is None else time.time() + expires_in,
    )


def _pick(
    url: str,
    found: dict[str, dict],
    ask: collections.abc.Callable[[str], str],
    show: collections.abc.Callable[[str], object],
) -> dict:
    if not found:
        raise Refused(url, "no identity providers")
    if len(found) == 1:
        return next(iter(found.values()))
    for provider in found.values():
        show(f"{provider['id']}: {provider['title']}")
    answer = ask("provider: ")
    if answer not in found:
        raise Refused(answer, "no such provider")
    return found[answer]


async def login(
    client: httpx.AsyncClient,
    url: str,
    *,
    ask: collections.abc.Callable[[str], str] = input,
    show: collections.abc.Callable[[str], object] = print,
    sleep: collections.abc.Callable[[float], collections.abc.Awaitable] = (
        asyncio.sleep
    ),
    clock: collections.abc.Callable[[], float] = time.monotonic,
) -> Credentials:
    """Sign in through the browser and store the tokens for 'url'."""
    provider = _pick(url, await providers(client, url), ask, show)
    config = await discover(client, provider)
    device_endpoint = config.get("device_authorization_endpoint")
    if device_endpoint is None:
        raise Refused(
            provider["id"],
            "the identity provider offers no device authorization",
        )
    request = {"client_id": provider["client_id"]}
    if provider.get("scope") is not None:
        request["scope"] = provider["scope"]
    grant = _json(await client.post(device_endpoint, data=request))
    show(
        f"Open {grant['verification_uri']} and enter the code "
        f"{grant['user_code']}"
    )
    interval = grant.get("interval", DEFAULT_INTERVAL)
    deadline = clock() + grant["expires_in"]
    poll = {
        "grant_type": DEVICE_CODE_GRANT,
        "device_code": grant["device_code"],
        "client_id": provider["client_id"],
    }
    while True:
        await sleep(interval)
        if clock() >= deadline:
            raise LoginRequired(url, "the code expired")
        response = await client.post(config["token_endpoint"], data=poll)
        body = response.json()
        if response.is_success:
            break
        error = body.get("error")
        if error == "slow_down":
            interval += SLOW_DOWN_SECONDS
        elif error == "expired_token":
            raise LoginRequired(url, "the code expired")
        elif error != "authorization_pending":
            raise Refused(provider["id"], f"login refused ({error})")
    credentials = _issued(provider, body)
    save(url, credentials)
    return credentials


async def access_token(client: httpx.AsyncClient, url: str) -> str:
    """Return the access token for 'url', refreshed when about to expire."""
    credentials = load(url)
    if credentials is None:
        raise LoginRequired(url, "not logged in")
    if (
        credentials.expires_at is None
        or credentials.expires_at - REFRESH_MARGIN > time.time()
    ):
        return credentials.access_token
    if credentials.refresh_token is None:
        raise LoginRequired(url, "session expired")
    provider = (await providers(client, url)).get(credentials.provider)
    if provider is None:
        raise LoginRequired(url, "session expired")
    config = await discover(client, provider)
    response = await client.post(
        config["token_endpoint"],
        data={
            "grant_type": "refresh_token",
            "refresh_token": credentials.refresh_token,
            "client_id": provider["client_id"],
        },
    )
    if not response.is_success:
        raise LoginRequired(url, "session expired")
    refreshed = _issued(provider, response.json(), credentials.refresh_token)
    save(url, refreshed)
    return refreshed.access_token
