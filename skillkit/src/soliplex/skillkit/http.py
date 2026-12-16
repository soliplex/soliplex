"""The 'soliplex.http' module of skill scripts, and its egress policy."""

import asyncio
import collections.abc
import dataclasses
import ipaddress
import pathlib
import socket
import typing

import httpx

from soliplex.skillkit import bundle
from soliplex.skillkit import limits

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

_PARAM_TYPES = (str, int, float, bool)

# The wheel ships these stubs as 'soliplex/http.pyi' for authors' editors.
STUBS = (pathlib.Path(__file__).parents[1] / "http.pyi").read_text(
    encoding="utf-8"
)


class HttpRefused(PermissionError):
    def __init__(self, url: object, reason: str):
        self.url = url
        self.reason = reason
        super().__init__(f"url {url!r}: {reason}")


def url_allowed(url: str, prefixes: collections.abc.Iterable[str]) -> bool:
    """Whether the normalised 'url' lies under one of 'prefixes'."""
    # Prefixes end in '/', so this matches whole host and path segments.
    return any(url.startswith(prefix) for prefix in prefixes)


def grant_covers(
    network: collections.abc.Iterable[str],
    network_allow: collections.abc.Collection[str],
) -> bool:
    """Whether every prefix in 'network' lies under 'network_allow'."""
    return all(url_allowed(prefix, network_allow) for prefix in network)


async def _resolve(hostname: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(
        hostname, 443, type=socket.SOCK_STREAM
    )
    return [str(info[4][0]) for info in infos]


def _is_global(address: IPAddress) -> bool:
    return address.is_global


@dataclasses.dataclass
class HttpHost:
    """'http.get' for one run of a script granted 'network'."""

    network: list[str]
    is_allowed_address: collections.abc.Callable[[IPAddress], bool] = (
        _is_global
    )
    transport: httpx.AsyncBaseTransport | None = None
    calls: int = 0

    async def get(
        self, url: str, params: dict[str, typing.Any] | None = None
    ) -> dict[str, typing.Any]:
        """GET 'url' and return its status, URL, content type and text."""
        self.calls += 1
        if self.calls > limits.MAX_HOST_CALLS:
            raise HttpRefused(
                url, f"more than {limits.MAX_HOST_CALLS} calls in one run"
            )
        if not isinstance(url, str):
            raise HttpRefused(url, "must be a string")
        target = bundle.parse_url(url)
        if not url_allowed(target, self.network):
            raise HttpRefused(url, "not under the skill's network")
        requested = httpx.URL(target, params=_query(url, params))
        hostname = requested.raw_host.decode("ascii")
        async with asyncio.timeout(limits.HTTP_TIMEOUT_SECS):
            address = await self._address(url, hostname)
            return await self._fetch(url, requested, hostname, address)

    async def _address(self, url: str, hostname: str) -> IPAddress:
        addresses = [ipaddress.ip_address(a) for a in await _resolve(hostname)]
        if not all(self.is_allowed_address(a) for a in addresses):
            raise HttpRefused(url, "resolves to a non-global address")
        return addresses[0]

    async def _fetch(
        self,
        url: str,
        requested: httpx.URL,
        hostname: str,
        address: IPAddress,
    ) -> dict[str, typing.Any]:
        # A new client per call: no connection reused across hostnames
        # sharing an address, and no proxy taken from the environment.
        async with httpx.AsyncClient(
            transport=self.transport,
            trust_env=False,
            timeout=limits.HTTP_TIMEOUT_SECS,
        ) as client:
            async with client.stream(
                "GET",
                requested.copy_with(host=str(address)),
                headers={
                    "Host": hostname,
                    "Accept-Encoding": "identity",
                },
                extensions={"sni_hostname": hostname},
            ) as response:
                encoding = response.headers.get("content-encoding", "identity")
                if encoding.lower() != "identity":
                    raise HttpRefused(
                        url, f"response has content encoding {encoding!r}"
                    )
                body = bytearray()
                async for chunk in response.aiter_raw():
                    body += chunk
                    if len(body) > limits.MAX_RESPONSE_BYTES:
                        raise HttpRefused(
                            url,
                            f"response over {limits.MAX_RESPONSE_BYTES} bytes",
                        )
        return {
            "status": response.status_code,
            "url": str(requested),
            "content_type": response.headers.get("content-type", ""),
            "text": body.decode(response.encoding or "utf-8", "replace"),
        }


def _query(url: str, params: object) -> dict[str, str]:
    if params is None:
        return {}
    if not isinstance(params, dict) or not all(
        isinstance(key, str) and isinstance(value, _PARAM_TYPES)
        for key, value in params.items()
    ):
        raise HttpRefused(
            url, "params must map strings to str, int, float or bool"
        )
    return {
        key: str(value).lower() if isinstance(value, bool) else str(value)
        for key, value in params.items()
    }
