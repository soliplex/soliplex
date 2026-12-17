import asyncio
import datetime
import gzip
import ipaddress
import ssl

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID
from cryptography.x509.oid import NameOID

from soliplex.skillkit import bundle
from soliplex.skillkit import http
from soliplex.skillkit import limits

API = "https://aviationweather.gov/api/data/"


@pytest.mark.parametrize(
    "url, allowed",
    [
        ("https://aviationweather.gov/api/data/metar", True),
        ("https://aviationweather.gov/api/data/", True),
        ("https://aviationweather.gov/api/data", False),
        ("https://aviationweather.gov/api/database", False),
        ("https://aviationweather.gov.evil.example/api/data/", False),
        ("https://other.gov/api/data/metar", False),
    ],
)
def test_url_allowed(url, allowed):
    assert http.url_allowed(url, [API]) is allowed


@pytest.mark.parametrize(
    "network, network_allow, covered",
    [
        ([], [], True),
        ([API], [API], True),
        ([API], ["https://aviationweather.gov/"], True),
        (["https://aviationweather.gov/"], [API], False),
        ([API, "https://other.gov/"], [API], False),
        ([API], ["https://aviationweather.gov/api/dat/"], False),
    ],
)
def test_grant_covers(network, network_allow, covered):
    assert http.grant_covers(network, network_allow) is covered


def _host(handler, *, addresses=("93.184.216.34",), monkeypatch, **kwargs):
    async def resolve(hostname):
        assert hostname == "aviationweather.gov"
        return list(addresses)

    monkeypatch.setattr(http, "_resolve", resolve)
    return http.HttpHost(
        [API], transport=httpx.MockTransport(handler), **kwargs
    )


def _ok(request):
    return httpx.Response(
        200,
        headers={"content-type": "text/plain; charset=utf-8"},
        stream=httpx.ByteStream(b"KJFK 161751Z"),
    )


@pytest.mark.asyncio
async def test_get(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return _ok(request)

    host = _host(handler, monkeypatch=monkeypatch)

    result = await host.get(
        f"{API}metar", {"ids": "KJFK", "hours": 2, "taf": True, "x": 1.5}
    )

    assert result == {
        "status": 200,
        "url": f"{API}metar?ids=KJFK&hours=2&taf=true&x=1.5",
        "content_type": "text/plain; charset=utf-8",
        "text": "KJFK 161751Z",
    }
    [request] = requests
    assert request.url == httpx.URL(
        "https://93.184.216.34/api/data/metar?ids=KJFK&hours=2&taf=true&x=1.5"
    )
    assert request.headers["host"] == "aviationweather.gov"
    assert request.headers["accept-encoding"] == "identity"
    assert request.extensions["sni_hostname"] == "aviationweather.gov"


@pytest.mark.asyncio
async def test_get_ipv6(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return _ok(request)

    host = _host(handler, addresses=["2606:4700::1"], monkeypatch=monkeypatch)

    await host.get(f"{API}metar")

    assert requests[0].url == httpx.URL(
        "https://[2606:4700::1]/api/data/metar"
    )


@pytest.mark.asyncio
async def test_get_idna_host(monkeypatch):
    resolved = []
    requests = []

    async def resolve(hostname):
        resolved.append(hostname)
        return ["93.184.216.34"]

    def handler(request):
        requests.append(request)
        return _ok(request)

    monkeypatch.setattr(http, "_resolve", resolve)
    host = http.HttpHost(
        [bundle.parse_prefix("https://bücher.example/")],
        transport=httpx.MockTransport(handler),
    )

    result = await host.get("https://bücher.example/a")

    assert result["url"] == "https://xn--bcher-kva.example/a"
    assert resolved == ["xn--bcher-kva.example"]
    assert requests[0].headers["host"] == "xn--bcher-kva.example"
    assert requests[0].extensions["sni_hostname"] == "xn--bcher-kva.example"


@pytest.mark.asyncio
async def test_get_ignores_proxy_environment(monkeypatch):
    proxied = []

    server = await asyncio.start_server(
        lambda reader, writer: proxied.append(writer), "127.0.0.1", 0
    )
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("ALL_PROXY", f"http://127.0.0.1:{port}")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)

    async def resolve(hostname):
        return ["127.0.0.1"]

    monkeypatch.setattr(http, "_resolve", resolve)
    host = http.HttpHost([API], is_allowed_address=lambda address: True)

    try:
        with pytest.raises(httpx.ConnectError):
            await host.get(f"{API}metar")
    finally:
        server.close()

    assert proxied == []


@pytest.mark.asyncio
async def test_get_returns_redirects(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            302,
            headers={"location": f"{API}taf"},
            stream=httpx.ByteStream(b""),
        )

    host = _host(handler, monkeypatch=monkeypatch)

    result = await host.get(f"{API}metar")

    assert result["status"] == 302
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_get_decodes_declared_charset(monkeypatch):
    def handler(request):
        return httpx.Response(
            200,
            headers={"content-type": "text/plain; charset=latin-1"},
            stream=httpx.ByteStream("café".encode("latin-1")),
        )

    host = _host(handler, monkeypatch=monkeypatch)

    result = await host.get(f"{API}metar")

    assert result["text"] == "café"


def _refused(exc_info, url, reason):
    assert exc_info.value.url == url
    assert exc_info.value.reason == reason
    assert str(exc_info.value) == f"url {url!r}: {reason}"


@pytest.mark.asyncio
async def test_get_refuses_url_outside_network(monkeypatch):
    host = _host(_ok, monkeypatch=monkeypatch)
    url = "https://aviationweather.gov/api/database"

    with pytest.raises(http.HttpRefused) as exc_info:
        await host.get(url)

    _refused(exc_info, url, "not under the skill's network")


@pytest.mark.asyncio
async def test_get_refuses_invalid_url(monkeypatch):
    host = _host(_ok, monkeypatch=monkeypatch)

    with pytest.raises(bundle.InvalidUrl, match="must not contain a query"):
        await host.get(f"{API}metar?ids=KJFK")


@pytest.mark.asyncio
async def test_get_refuses_url_of_wrong_type(monkeypatch):
    host = _host(_ok, monkeypatch=monkeypatch)

    with pytest.raises(http.HttpRefused) as exc_info:
        await host.get(1)  # type: ignore[arg-type]

    _refused(exc_info, 1, "must be a string")


@pytest.mark.parametrize(
    "params",
    [
        ["ids", "KJFK"],
        {"ids": ["KJFK"]},
        {"ids": None},
        {1: "KJFK"},
    ],
)
@pytest.mark.asyncio
async def test_get_refuses_params(params, monkeypatch):
    host = _host(_ok, monkeypatch=monkeypatch)
    url = f"{API}metar"

    with pytest.raises(http.HttpRefused) as exc_info:
        await host.get(url, params)

    _refused(
        exc_info,
        url,
        "params must map strings to str, int, float or bool",
    )


@pytest.mark.parametrize(
    "addresses",
    [
        ["127.0.0.1"],
        ["10.0.0.1"],
        ["169.254.169.254"],
        ["::1"],
        ["::ffff:127.0.0.1"],
        ["93.184.216.34", "192.168.1.1"],
    ],
)
@pytest.mark.asyncio
async def test_get_refuses_non_global_address(addresses, monkeypatch):
    host = _host(_ok, addresses=addresses, monkeypatch=monkeypatch)
    url = f"{API}metar"

    with pytest.raises(http.HttpRefused) as exc_info:
        await host.get(url)

    _refused(exc_info, url, "resolves to a non-global address")


@pytest.mark.asyncio
async def test_get_address_check_is_a_parameter(monkeypatch):
    seen = []

    def is_allowed(address):
        seen.append(address)
        return True

    host = _host(
        _ok,
        addresses=["127.0.0.1"],
        monkeypatch=monkeypatch,
        is_allowed_address=is_allowed,
    )

    result = await host.get(f"{API}metar")

    assert result["status"] == 200
    assert seen == [ipaddress.ip_address("127.0.0.1")]


@pytest.mark.asyncio
async def test_get_refuses_calls_over_limit(monkeypatch):
    host = _host(_ok, monkeypatch=monkeypatch)
    url = f"{API}metar"
    for _ in range(limits.MAX_HOST_CALLS):
        await host.get(url)

    with pytest.raises(http.HttpRefused) as exc_info:
        await host.get(url)

    _refused(
        exc_info, url, f"more than {limits.MAX_HOST_CALLS} calls in one run"
    )


@pytest.mark.asyncio
async def test_get_refuses_encoded_response(monkeypatch):
    def handler(request):
        return httpx.Response(
            200,
            headers={"content-encoding": "gzip"},
            stream=httpx.ByteStream(gzip.compress(b"KJFK")),
        )

    host = _host(handler, monkeypatch=monkeypatch)
    url = f"{API}metar"

    with pytest.raises(http.HttpRefused) as exc_info:
        await host.get(url)

    _refused(exc_info, url, "response has content encoding 'gzip'")


@pytest.mark.asyncio
async def test_get_accepts_identity_encoding(monkeypatch):
    def handler(request):
        return httpx.Response(
            200,
            headers={"content-encoding": "Identity"},
            stream=httpx.ByteStream(b"KJFK"),
        )

    host = _host(handler, monkeypatch=monkeypatch)

    result = await host.get(f"{API}metar")

    assert result["text"] == "KJFK"


@pytest.mark.asyncio
async def test_get_refuses_large_response(monkeypatch):
    chunk = b"x" * (64 * limits.KiB)

    async def body():
        while True:
            yield chunk

    def handler(request):
        return httpx.Response(200, content=body())

    host = _host(handler, monkeypatch=monkeypatch)
    url = f"{API}metar"

    with pytest.raises(http.HttpRefused) as exc_info:
        await host.get(url)

    _refused(
        exc_info,
        url,
        f"response over {limits.MAX_RESPONSE_BYTES} bytes",
    )


@pytest.mark.asyncio
async def test_get_accepts_response_at_limit(monkeypatch):
    def handler(request):
        return httpx.Response(
            200, stream=httpx.ByteStream(b"x" * limits.MAX_RESPONSE_BYTES)
        )

    host = _host(handler, monkeypatch=monkeypatch)

    result = await host.get(f"{API}metar")

    assert len(result["text"]) == limits.MAX_RESPONSE_BYTES


@pytest.mark.asyncio
async def test_get_times_out_on_slow_body(monkeypatch):
    monkeypatch.setattr(limits, "HTTP_TIMEOUT_SECS", 0.2)

    async def body():
        yield b"KJFK"
        await asyncio.Event().wait()

    def handler(request):
        return httpx.Response(200, content=body())

    host = _host(handler, monkeypatch=monkeypatch)

    with pytest.raises(TimeoutError):
        await host.get(f"{API}metar")


@pytest.mark.asyncio
async def test_get_times_out_on_slow_resolution(monkeypatch):
    monkeypatch.setattr(limits, "HTTP_TIMEOUT_SECS", 0.2)
    host = _host(_ok, monkeypatch=monkeypatch)

    async def resolve(hostname):
        await asyncio.sleep(10)

    monkeypatch.setattr(http, "_resolve", resolve)

    with pytest.raises(TimeoutError):
        await host.get(f"{API}metar")


@pytest.mark.asyncio
async def test_resolve():
    addresses = await http._resolve("localhost")

    assert addresses
    assert all(ipaddress.ip_address(a).is_loopback for a in addresses)


def _certificates(hostname):
    now = datetime.datetime.now(datetime.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test CA")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),
            False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    key = ec.generate_private_key(ec.SECP256R1())
    leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([]))
        .issuer_name(ca_name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(hostname)]), True
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(
                ca_key.public_key()
            ),
            False,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False
        )
        .sign(ca_key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return (
        ca.public_bytes(serialization.Encoding.PEM).decode(),
        leaf.public_bytes(serialization.Encoding.PEM) + key_pem,
    )


class _ToPort(httpx.AsyncHTTPTransport):
    """Sends every request to 'port' instead of 443."""

    def __init__(self, port, **kwargs):
        super().__init__(**kwargs)
        self.port = port

    async def handle_async_request(self, request):
        request.url = request.url.copy_with(port=self.port)
        return await super().handle_async_request(request)


@pytest.mark.asyncio
async def test_get_connects_to_resolved_address_with_sni(
    tmp_path, monkeypatch
):
    hostname = "skill.test"
    ca_pem, server_pem = _certificates(hostname)
    server_file = tmp_path / "server.pem"
    server_file.write_bytes(server_pem)
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(server_file)
    seen = {}

    def sni_callback(ssl_object, server_name, context):
        seen["sni"] = server_name

    server_context.sni_callback = sni_callback

    async def serve(reader, writer):
        head = await reader.readuntil(b"\r\n\r\n")
        seen["address"] = writer.get_extra_info("sockname")[0]
        seen["head"] = head.decode()
        writer.write(
            b"HTTP/1.1 200 OK\r\ncontent-type: text/plain\r\n"
            b"content-length: 2\r\nconnection: close\r\n\r\nok"
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(
        serve, "127.0.0.1", 0, ssl=server_context
    )
    port = server.sockets[0].getsockname()[1]

    async def resolve(name):
        assert name == hostname
        return ["127.0.0.1"]

    monkeypatch.setattr(http, "_resolve", resolve)
    host = http.HttpHost(
        [f"https://{hostname}/"],
        is_allowed_address=lambda address: True,
        transport=_ToPort(
            port, verify=ssl.create_default_context(cadata=ca_pem)
        ),
    )

    async with server:
        result = await host.get(f"https://{hostname}/data", {"q": "1"})

    assert result == {
        "status": 200,
        "url": f"https://{hostname}/data?q=1",
        "content_type": "text/plain",
        "text": "ok",
    }
    assert seen["sni"] == hostname
    assert seen["address"] == "127.0.0.1"
    assert seen["head"].startswith("GET /data?q=1 HTTP/1.1\r\n")
    assert f"\r\nHost: {hostname}\r\n" in seen["head"]
