import os

import anyio
import pytest
from starlette import requests as starlette_requests

from soliplex.views import open_file

TEST_FILE_BYTES = b"0123456789" * (open_file.CHUNKSIZE // 5)  # ~2 chunks
TEST_CONTENT_LENGTH = str(len(TEST_FILE_BYTES)).encode()
TEST_MEDIA_TYPE = "application/octet-stream"
TEST_HEADERS = {"x-content-type-options": "nosniff"}


@pytest.fixture
def file_path(temp_dir):
    path = temp_dir / "data.bin"
    path.write_bytes(TEST_FILE_BYTES)
    return path


def _scope(spec_version):
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec_version},
        "method": "GET",
        "headers": [],
    }


async def _receive_until_cancelled():
    await anyio.sleep_forever()


def _response(file):
    return open_file.OpenFileResponse(
        file,
        os.fstat(file.fileno()),
        headers=TEST_HEADERS,
        media_type=TEST_MEDIA_TYPE,
    )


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


@pytest.mark.parametrize(
    "w_header, expected",
    [
        (None, None),
        ("bytes=0-0", (0, 0)),
        ("bytes=0-9", (0, 9)),
        ("bytes=0-99", (0, 99)),
        ("bytes=99-99", (99, 99)),
        ("bytes=99-", (99, 99)),
        ("bytes=-1", (99, 99)),
        ("bytes=90-", (90, 99)),
        ("bytes=-10", (90, 99)),
        ("bytes=-500", (0, 99)),
        ("bytes=0-500", (0, 99)),
        ("bytes=5-2", None),
        ("bytes=abc", None),
        ("bytes=-", None),
        ("items=0-1", None),
        ("bytes=0-1,5-9", None),
        ("Bytes=0-9", None),
        ("bytes= 0-9", None),
        pytest.param("bytes=0-" + "9" * 18, (0, 99), id="18-digit-last"),
        pytest.param("bytes=0-" + "9" * 19, None, id="19-digit-last"),
        pytest.param("bytes=" + "9" * 19 + "-", None, id="19-digit-first"),
        # Past the default 4300-digit limit of 'int'
        pytest.param("bytes=" + "9" * 5000 + "-", None, id="huge-first"),
        pytest.param("bytes=0-" + "9" * 5000, None, id="huge-last"),
    ],
)
def test_parse_range(w_header, expected):
    assert open_file.parse_range(w_header, 100) == expected


def test_parse_range_suffix_of_empty_file():
    # RFC 9110 §14.1.2 calls it satisfiable, but no 206 can describe it;
    # §14.2 lets a server ignore a Range on an empty representation
    assert open_file.parse_range("bytes=-10", 0) is None


@pytest.mark.parametrize(
    "w_header, w_size",
    [
        ("bytes=100-", 100),
        ("bytes=-0", 100),
        ("bytes=0-", 0),
        ("bytes=-0", 0),
        pytest.param("bytes=" + "9" * 18 + "-", 100, id="18-digit-first"),
    ],
)
def test_parse_range_unsatisfiable(w_header, w_size):
    with pytest.raises(open_file.UnsatisfiableRange):
        open_file.parse_range(w_header, w_size)


@pytest.mark.anyio
@pytest.mark.parametrize("w_spec_version", ["2.0", "2.4"])
async def test_openfileresponse_sends_file(file_path, w_spec_version):
    sent, send = _recording_send()

    file = file_path.open("rb")

    await _response(file)(
        _scope(w_spec_version), _receive_until_cancelled, send
    )

    start = sent[0]
    assert start["status"] == 200
    assert (b"content-length", TEST_CONTENT_LENGTH) in start["headers"]
    assert (b"content-type", TEST_MEDIA_TYPE.encode()) in start["headers"]
    assert (b"x-content-type-options", b"nosniff") in start["headers"]
    assert _body(sent) == TEST_FILE_BYTES
    assert all(
        len(message["body"]) <= open_file.CHUNKSIZE
        for message in sent
        if message["type"] == "http.response.body"
    )
    assert file.closed


@pytest.mark.anyio
async def test_openfileresponse_stops_at_stat_size(file_path):
    sent, send = _recording_send()

    file = file_path.open("rb")
    response = _response(file)

    with file_path.open("ab") as appender:
        appender.write(b"x" * 2 * open_file.CHUNKSIZE)

    await response(_scope("2.4"), _receive_until_cancelled, send)

    assert (b"content-length", TEST_CONTENT_LENGTH) in sent[0]["headers"]
    assert _body(sent) == TEST_FILE_BYTES


@pytest.mark.anyio
async def test_openfileresponse_stops_at_eof_when_truncated(file_path):
    sent, send = _recording_send()

    file = file_path.open("rb")
    response = _response(file)

    with file_path.open("r+b") as truncator:
        truncator.truncate(10)

    with anyio.fail_after(5):  # an empty read must end the body, not loop
        await response(_scope("2.4"), _receive_until_cancelled, send)

    assert _body(sent) == TEST_FILE_BYTES[:10]
    assert file.closed


@pytest.mark.anyio
async def test_openfileresponse_closes_file_on_send_error(file_path):
    async def send(message):
        raise OSError

    file = file_path.open("rb")

    with pytest.raises(starlette_requests.ClientDisconnect):
        await _response(file)(_scope("2.4"), _receive_until_cancelled, send)

    assert file.closed


@pytest.mark.anyio
@pytest.mark.parametrize("w_spec_version", ["2.0", "2.4"])
async def test_openfileresponse_closes_file_on_cancel(
    file_path,
    w_spec_version,
):
    async def send(message):
        await anyio.sleep_forever()

    file = file_path.open("rb")

    with anyio.move_on_after(0):
        await _response(file)(
            _scope(w_spec_version), _receive_until_cancelled, send
        )

    assert file.closed
