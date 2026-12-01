import os
import random

import _test_asgi
import anyio
import pytest
from starlette import requests as starlette_requests

from soliplex.views import open_file

# Two chunks, with no repeating pattern a misplaced read could match
TEST_FILE_BYTES = random.Random(0).randbytes(2 * open_file.CHUNKSIZE)
TEST_CONTENT_LENGTH = str(len(TEST_FILE_BYTES)).encode()
TEST_MEDIA_TYPE = "application/octet-stream"
TEST_HEADERS = {"x-content-type-options": "nosniff"}


@pytest.fixture
def file_path(temp_dir):
    path = temp_dir / "data.bin"
    path.write_bytes(TEST_FILE_BYTES)
    return path


def _response(file):
    return open_file.OpenFileResponse(
        file,
        os.fstat(file.fileno()),
        headers=TEST_HEADERS,
        media_type=TEST_MEDIA_TYPE,
    )


async def _get(path, request_headers=()):
    """Return the status, headers and body of a GET for 'path', having
    checked the response closed the file
    """
    file = path.open("rb")

    found = await _test_asgi.get(_response(file), request_headers)

    assert file.closed
    return found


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
    sent, send = _test_asgi.recording_send()

    file = file_path.open("rb")

    await _response(file)(
        _test_asgi.scope(w_spec_version),
        _test_asgi.receive_until_cancelled,
        send,
    )

    start = sent[0]
    assert start["status"] == 200
    assert (b"content-length", TEST_CONTENT_LENGTH) in start["headers"]
    assert (b"content-type", TEST_MEDIA_TYPE.encode()) in start["headers"]
    assert (b"x-content-type-options", b"nosniff") in start["headers"]
    assert _test_asgi.body(sent) == TEST_FILE_BYTES
    assert all(
        len(message["body"]) <= open_file.CHUNKSIZE
        for message in sent
        if message["type"] == "http.response.body"
    )
    assert file.closed


@pytest.mark.anyio
async def test_openfileresponse_stops_at_stat_size(file_path):
    sent, send = _test_asgi.recording_send()

    file = file_path.open("rb")
    response = _response(file)

    with file_path.open("ab") as appender:
        appender.write(b"x" * 2 * open_file.CHUNKSIZE)

    await response(
        _test_asgi.scope("2.4"), _test_asgi.receive_until_cancelled, send
    )

    assert (b"content-length", TEST_CONTENT_LENGTH) in sent[0]["headers"]
    assert _test_asgi.body(sent) == TEST_FILE_BYTES


@pytest.mark.anyio
async def test_openfileresponse_stops_at_eof_when_truncated(file_path):
    sent, send = _test_asgi.recording_send()

    file = file_path.open("rb")
    response = _response(file)

    with file_path.open("r+b") as truncator:
        truncator.truncate(10)

    with anyio.fail_after(5):  # an empty read must end the body, not loop
        await response(
            _test_asgi.scope("2.4"), _test_asgi.receive_until_cancelled, send
        )

    assert _test_asgi.body(sent) == TEST_FILE_BYTES[:10]
    assert file.closed


@pytest.mark.anyio
async def test_openfileresponse_closes_file_on_send_error(file_path):
    async def send(message):
        raise OSError

    file = file_path.open("rb")

    with pytest.raises(starlette_requests.ClientDisconnect):
        await _response(file)(
            _test_asgi.scope("2.4"), _test_asgi.receive_until_cancelled, send
        )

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
            _test_asgi.scope(w_spec_version),
            _test_asgi.receive_until_cancelled,
            send,
        )

    assert file.closed


def test_file_etag(file_path):
    # A write sets mtime and ctime alike; moving mtime makes a swap of the
    # two fields fail
    mtime = file_path.stat().st_mtime - 60
    os.utime(file_path, (mtime, mtime))
    stat_result = file_path.stat()

    assert open_file.file_etag(stat_result) == (
        f'"{stat_result.st_mtime_ns:x}-{stat_result.st_ctime_ns:x}'
        f'-{stat_result.st_size:x}"'
    )


def test_file_etag_changes_with_mtime(file_path):
    stat_result = file_path.stat()
    before = open_file.file_etag(stat_result)

    mtime = stat_result.st_mtime - 60
    os.utime(file_path, (mtime, mtime))

    assert file_path.stat().st_mtime_ns != stat_result.st_mtime_ns
    assert open_file.file_etag(file_path.stat()) != before


def test_file_etag_changes_with_size(file_path):
    stat_result = file_path.stat()
    before = open_file.file_etag(stat_result)

    with file_path.open("ab") as appender:
        appender.write(b"x")
    os.utime(file_path, ns=(stat_result.st_atime_ns, stat_result.st_mtime_ns))

    assert file_path.stat().st_mtime_ns == stat_result.st_mtime_ns
    assert open_file.file_etag(file_path.stat()) != before


@pytest.mark.anyio
async def test_openfileresponse_advertises_ranges(file_path):
    status, headers, body = await _get(file_path)

    assert status == 200
    assert headers["accept-ranges"] == "bytes"
    assert headers["etag"] == open_file.file_etag(file_path.stat())
    assert headers["x-content-type-options"] == "nosniff"
    assert body == TEST_FILE_BYTES


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_header, exp_start, exp_end",
    [
        ("bytes=0-0", 0, 0),
        ("bytes=10-19", 10, 19),
        # Several reads, ending mid-chunk
        (f"bytes=5-{open_file.CHUNKSIZE + 99}", 5, open_file.CHUNKSIZE + 99),
        ("bytes=-1024", len(TEST_FILE_BYTES) - 1024, len(TEST_FILE_BYTES) - 1),
        ("bytes=0-999999999", 0, len(TEST_FILE_BYTES) - 1),
    ],
)
async def test_openfileresponse_sends_range(
    file_path,
    w_header,
    exp_start,
    exp_end,
):
    status, headers, body = await _get(file_path, [("range", w_header)])

    assert status == 206
    assert headers["content-range"] == (
        f"bytes {exp_start}-{exp_end}/{len(TEST_FILE_BYTES)}"
    )
    assert headers["content-length"] == str(exp_end - exp_start + 1)
    assert headers["etag"] == open_file.file_etag(file_path.stat())
    assert body == TEST_FILE_BYTES[exp_start : exp_end + 1]


@pytest.mark.anyio
async def test_openfileresponse_sends_whole_small_file_as_first_block(
    temp_dir,
):
    # pdfrx_engine 0.9.3 asks for its whole first block (1 MiB by
    # default) whatever the file's size, and rejects a 'Content-Range' not
    # ending at min(exclusive block end, size) - 1
    path = temp_dir / "small.bin"
    path.write_bytes(b"0123456789")

    status, headers, body = await _get(path, [("range", "bytes=0-1048575")])

    assert status == 206
    assert headers["content-range"] == "bytes 0-9/10"
    assert body == b"0123456789"


@pytest.mark.anyio
async def test_openfileresponse_refuses_range_past_end(file_path):
    status, headers, body = await _get(
        file_path, [("range", f"bytes={len(TEST_FILE_BYTES)}-")]
    )

    assert status == 416
    assert headers["content-range"] == f"bytes */{len(TEST_FILE_BYTES)}"
    assert headers["content-length"] == "0"
    assert body == b""


@pytest.mark.anyio
async def test_openfileresponse_refuses_range_of_empty_file(temp_dir):
    path = temp_dir / "empty.bin"
    path.touch()

    status, headers, body = await _get(path, [("range", "bytes=0-")])

    assert status == 416
    assert headers["content-range"] == "bytes */0"
    assert headers["content-length"] == "0"
    assert body == b""


@pytest.mark.anyio
@pytest.mark.parametrize("w_request_headers", [[], [("range", "bytes=-10")]])
async def test_openfileresponse_sends_empty_file(temp_dir, w_request_headers):
    path = temp_dir / "empty.bin"
    path.touch()

    status, headers, body = await _get(path, w_request_headers)

    assert status == 200
    assert headers["content-length"] == "0"
    assert body == b""


def _with_etag(request_headers, etag):
    return [(name, value.format(etag=etag)) for name, value in request_headers]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_request_headers",
    [
        [("range", "bytes=abc")],
        [("range", "bytes=0-1,5-9")],
        [("range", "bytes=10-19"), ("if-range", '"stale"')],
        [("range", "bytes=10-19"), ("if-range", "W/{etag}")],
        [
            ("range", "bytes=10-19"),
            ("if-range", "Tue, 01 Dec 2026 00:00:00 GMT"),
        ],
        # A mismatched 'If-Range' voids even an unsatisfiable range
        [("range", "bytes=999999-"), ("if-range", '"stale"')],
        # Combining a field's lines (RFC 9110 §5.3) leaves neither singular
        # field valid when sent twice, in either order
        [("range", "bytes=10-19"), ("range", "bytes=30-39")],
        [
            ("range", "bytes=10-19"),
            ("if-range", "{etag}"),
            ("if-range", '"stale"'),
        ],
        [
            ("range", "bytes=10-19"),
            ("if-range", '"stale"'),
            ("if-range", "{etag}"),
        ],
        [("if-none-match", '"stale"')],
        # '*' stands alone (RFC 9110 §13.1.2); inside a list it is no tag
        [("if-none-match", '"stale", *')],
    ],
)
async def test_openfileresponse_sends_whole_file(file_path, w_request_headers):
    etag = open_file.file_etag(file_path.stat())

    status, headers, body = await _get(
        file_path, _with_etag(w_request_headers, etag)
    )

    assert status == 200
    assert headers["content-length"] == TEST_CONTENT_LENGTH.decode()
    assert "content-range" not in headers
    assert body == TEST_FILE_BYTES


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_request_headers",
    [
        [("range", "bytes=10-19"), ("if-range", "{etag}")],
        [("range", "bytes=10-19"), ("if-none-match", '"stale"')],
    ],
)
async def test_openfileresponse_honours_validated_range(
    file_path,
    w_request_headers,
):
    etag = open_file.file_etag(file_path.stat())

    status, headers, body = await _get(
        file_path, _with_etag(w_request_headers, etag)
    )

    assert status == 206
    assert body == TEST_FILE_BYTES[10:20]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_if_none_match",
    [
        ["{etag}"],
        ["W/{etag}"],
        ['"stale", {etag}'],
        ["*"],
        # RFC 9110 §5.3: a list may be split across field lines
        ['"stale"', "{etag}"],
    ],
)
@pytest.mark.parametrize("w_range", [None, "bytes=10-19", "bytes=999999-"])
# RFC 9110 §13.2.2 goes on to 'If-None-Match' once 'If-Match' holds
@pytest.mark.parametrize("w_if_match", [None, "{etag}"])
async def test_openfileresponse_answers_not_modified(
    file_path,
    w_if_none_match,
    w_range,
    w_if_match,
):
    etag = open_file.file_etag(file_path.stat())
    request_headers = [("if-none-match", value) for value in w_if_none_match]

    if w_if_match is not None:
        request_headers.append(("if-match", w_if_match))

    if w_range is not None:
        request_headers.append(("range", w_range))

    status, headers, body = await _get(
        file_path, _with_etag(request_headers, etag)
    )

    assert status == 304
    assert headers["etag"] == etag
    assert "content-length" not in headers
    assert "content-type" not in headers
    assert "content-range" not in headers
    assert body == b""


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_if_match",
    [
        ['"stale"'],
        # RFC 9110 §13.1.1 compares strongly: a weak tag never matches
        ["W/{etag}"],
        ['"stale", "other"'],
    ],
)
@pytest.mark.parametrize(
    "w_request_headers",
    [
        [],
        [("range", "bytes=10-19")],
        # A failed precondition outranks an unsatisfiable range
        [("range", "bytes=999999-")],
        # RFC 9110 §13.2.2 evaluates 'If-Match' first
        [("if-none-match", "{etag}")],
    ],
)
async def test_openfileresponse_refuses_unmatched_if_match(
    file_path,
    w_if_match,
    w_request_headers,
):
    etag = open_file.file_etag(file_path.stat())
    request_headers = [("if-match", value) for value in w_if_match]
    request_headers.extend(w_request_headers)

    status, headers, body = await _get(
        file_path, _with_etag(request_headers, etag)
    )

    assert status == 412
    assert headers["etag"] == etag
    assert headers["content-length"] == "0"
    assert "content-range" not in headers
    assert body == b""


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_if_match",
    [
        ["{etag}"],
        ["*"],
        ['"stale", {etag}'],
        ['"stale"', "{etag}"],
    ],
)
@pytest.mark.parametrize(
    "w_range, exp_status, exp_body",
    [
        (None, 200, TEST_FILE_BYTES),
        ("bytes=10-19", 206, TEST_FILE_BYTES[10:20]),
    ],
)
async def test_openfileresponse_honours_matched_if_match(
    file_path,
    w_if_match,
    w_range,
    exp_status,
    exp_body,
):
    etag = open_file.file_etag(file_path.stat())
    request_headers = [("if-match", value) for value in w_if_match]

    if w_range is not None:
        request_headers.append(("range", w_range))

    status, headers, body = await _get(
        file_path, _with_etag(request_headers, etag)
    )

    assert status == exp_status
    assert body == exp_body


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_request_headers, exp_status",
    [
        ([("if-match", "* ")], 200),
        ([("range", "bytes=10-19\t")], 206),
        ([("if-none-match", "* ")], 304),
        ([("range", "bytes=10-19 ")], 206),
        ([("range", "bytes=10-19"), ("if-range", "{etag} ")], 206),
    ],
)
async def test_openfileresponse_trims_field_values(
    file_path,
    w_request_headers,
    exp_status,
):
    # RFC 9110 §5.5: a field value excludes surrounding whitespace;
    # uvicorn's httptools parser keeps the trailing spaces and tabs
    etag = open_file.file_etag(file_path.stat())

    status, headers, body = await _get(
        file_path, _with_etag(w_request_headers, etag)
    )

    assert status == exp_status
