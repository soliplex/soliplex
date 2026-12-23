import os

import anyio
import pytest
from starlette import responses as starlette_responses

from soliplex.views import open_file

CHUNK_COUNT = starlette_responses.FileResponse.chunk_size // 5
TEST_FILE_BYTES = b"0123456789" * CHUNK_COUNT
TEST_MEDIA_TYPE = "application/octet-stream"


class SendError(Exception):
    """Sentinel raised by the fake send to stop streaming."""


TEST_HEADERS = {
    "content-disposition": "attachment; filename*=UTF-8''data.bin",
    "x-content-type-options": "nosniff",
}


@pytest.fixture
def file_path(temp_dir):
    path = temp_dir / "data.bin"
    path.write_bytes(TEST_FILE_BYTES)
    return path


def _scope(method="GET", spec_version="2.4", headers=None, extensions=None):
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec_version},
        "method": method,
        "path": "/v1/workdirs/room/thread/file/data.bin",
        "headers": headers or [],
    }

    if extensions is not None:
        scope["extensions"] = extensions

    return scope


async def _receive_until_cancelled():
    await anyio.sleep_forever()


def _recording_send():
    sent = []

    async def send(message):
        sent.append(message)

    return sent, send


def _body(sent):
    return b"".join(
        message["body"]
        for message in sent
        if message["type"] == "http.response.body"
    )


def _header_map(sent):
    start = next(m for m in sent if m["type"] == "http.response.start")
    return {k.decode(): v.decode() for k, v in start["headers"]}


@pytest.mark.anyio
async def test_nffr___call___get_sends_file_and_closes_it(file_path):
    sent, send = _recording_send()

    file = file_path.open("rb")
    nff_response = open_file.NoFollowFileResponse(
        file,
        os.fstat(file.fileno()),
        headers=TEST_HEADERS,
        media_type=TEST_MEDIA_TYPE,
    )

    await nff_response(_scope(), _receive_until_cancelled, send)

    assert _body(sent) == TEST_FILE_BYTES
    headers = _header_map(sent)
    assert headers["content-length"] == str(len(TEST_FILE_BYTES))
    disposition = TEST_HEADERS["content-disposition"]
    assert headers["content-disposition"] == disposition
    assert headers["content-type"] == TEST_MEDIA_TYPE
    assert headers["accept-ranges"] == "bytes"
    assert "etag" in headers
    assert file.closed


@pytest.mark.anyio
async def test_nffr___call___head_sends_empty_body_and_closes_file(
    file_path,
):
    sent, send = _recording_send()

    file = file_path.open("rb")
    nff_response = open_file.NoFollowFileResponse(
        file,
        os.fstat(file.fileno()),
        headers=TEST_HEADERS,
        media_type=TEST_MEDIA_TYPE,
    )

    await nff_response(_scope(method="HEAD"), _receive_until_cancelled, send)

    assert _body(sent) == b""
    assert _header_map(sent)["content-length"] == str(len(TEST_FILE_BYTES))
    assert file.closed


@pytest.mark.anyio
async def test_nffr___call___range_request_returns_partial_content(
    file_path,
):
    sent, send = _recording_send()

    file = file_path.open("rb")
    nff_response = open_file.NoFollowFileResponse(
        file,
        os.fstat(file.fileno()),
        headers=TEST_HEADERS,
        media_type=TEST_MEDIA_TYPE,
    )

    await nff_response(
        _scope(headers=[(b"range", b"bytes=2-5")]),
        _receive_until_cancelled,
        send,
    )

    start = next(m for m in sent if m["type"] == "http.response.start")
    assert start["status"] == 206
    headers = _header_map(sent)
    assert headers["content-range"] == f"bytes 2-5/{len(TEST_FILE_BYTES)}"
    assert headers["content-length"] == "4"
    assert _body(sent) == TEST_FILE_BYTES[2:6]
    assert file.closed


@pytest.mark.anyio
async def test_nffr___call___unsatisfiable_range_returns_416(file_path):
    sent, send = _recording_send()
    file = file_path.open("rb")
    nff_response = open_file.NoFollowFileResponse(
        file,
        os.fstat(file.fileno()),
        headers=TEST_HEADERS,
        media_type=TEST_MEDIA_TYPE,
    )

    await nff_response(
        _scope(headers=[(b"range", b"bytes=%d-" % len(TEST_FILE_BYTES))]),
        _receive_until_cancelled,
        send,
    )

    start = next(m for m in sent if m["type"] == "http.response.start")
    assert start["status"] == 416
    expected = f"bytes */{len(TEST_FILE_BYTES)}"
    assert _header_map(sent)["content-range"] == expected
    assert file.closed


@pytest.mark.anyio
async def test_nffr___call___grown_file_is_capped_at_stat_size(file_path):
    sent, send = _recording_send()
    file = file_path.open("rb")
    nff_response = open_file.NoFollowFileResponse(
        file,
        os.fstat(file.fileno()),
        headers=TEST_HEADERS,
        media_type=TEST_MEDIA_TYPE,
    )

    with file_path.open("ab") as appender:
        appender.write(b"x" * len(TEST_FILE_BYTES))

    await nff_response(_scope(), _receive_until_cancelled, send)

    assert _body(sent) == TEST_FILE_BYTES
    assert _header_map(sent)["content-length"] == str(len(TEST_FILE_BYTES))


@pytest.mark.anyio
async def test_nffr___call___truncated_file_ends_at_eof(file_path):
    sent, send = _recording_send()
    file = file_path.open("rb")
    nff_response = open_file.NoFollowFileResponse(
        file,
        os.fstat(file.fileno()),
        headers=TEST_HEADERS,
        media_type=TEST_MEDIA_TYPE,
    )

    with file_path.open("r+b") as truncator:
        truncator.truncate(10)

    await nff_response(_scope(), _receive_until_cancelled, send)

    assert _body(sent) == TEST_FILE_BYTES[:10]
    assert file.closed


@pytest.mark.anyio
async def test_nffr___call___pathsend_extension_is_ignored(file_path):
    sent, send = _recording_send()
    file = file_path.open("rb")
    nff_response = open_file.NoFollowFileResponse(
        file,
        os.fstat(file.fileno()),
        headers=TEST_HEADERS,
        media_type=TEST_MEDIA_TYPE,
    )

    await nff_response(
        _scope(extensions={"http.response.pathsend": {}}),
        _receive_until_cancelled,
        send,
    )

    assert all(message["type"] != "http.response.pathsend" for message in sent)
    assert _body(sent) == TEST_FILE_BYTES
    assert file.closed


@pytest.mark.anyio
@pytest.mark.parametrize("w_spec_version", ["2.0", "2.4"])
async def test_nffr___call___send_error_closes_file(file_path, w_spec_version):
    async def send(message):
        raise SendError

    file = file_path.open("rb")
    nff_response = open_file.NoFollowFileResponse(
        file,
        os.fstat(file.fileno()),
        headers=TEST_HEADERS,
        media_type=TEST_MEDIA_TYPE,
    )

    with pytest.raises(SendError):
        await nff_response(
            _scope(spec_version=w_spec_version),
            _receive_until_cancelled,
            send,
        )

    assert file.closed


@pytest.mark.anyio
async def test_nffr___call___cancelled_response_closes_file(file_path):
    async def send(message):
        await anyio.sleep_forever()

    file = file_path.open("rb")
    nff_response = open_file.NoFollowFileResponse(
        file,
        os.fstat(file.fileno()),
        headers=TEST_HEADERS,
        media_type=TEST_MEDIA_TYPE,
    )

    with anyio.move_on_after(0.1):
        await nff_response(_scope(), _receive_until_cancelled, send)

    assert file.closed


def test_nffr___call___init_failure_closes_file(file_path):
    file = file_path.open("rb")

    with pytest.raises(UnicodeEncodeError):
        open_file.NoFollowFileResponse(
            file,
            os.fstat(file.fileno()),
            headers={"x-bad": "mon\u010dcle"},
            media_type=TEST_MEDIA_TYPE,
        )

    assert file.closed
