import os
import re
import typing

from starlette import concurrency
from starlette import datastructures
from starlette import responses
from starlette import types as starlette_types

CHUNKSIZE = 2**16  # 64k

# A position over 18 digits (an exabyte) voids the whole header rather
# than reaching 'int', which refuses strings over 4300 digits by default:
# RFC 9110 §14.1.2 requires guarding against such numerals.
_BYTE_RANGE = re.compile(r"bytes=(\d{0,18})-(\d{0,18})")


class UnsatisfiableRange(ValueError):
    """A valid 'Range' header RFC 9110 §14.1.2 calls unsatisfiable"""


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """Return the inclusive '(start, end)' a 'Range' header selects

    'None' means serve the whole file: no header; one this parser does
    not read as a single byte range (it accepts only lower-case 'bytes=',
    no whitespace, one range, positions of at most 18 digits, and a last
    position no smaller than the first); or a non-zero suffix range of an
    empty file. RFC 9110 §14.2 lets a server ignore any 'Range'.

    Raises 'UnsatisfiableRange' for a range it reads but RFC 9110
    §14.1.2 calls unsatisfiable: a zero-length suffix, or a first
    position at or past 'size'.
    """
    match = _BYTE_RANGE.fullmatch(header or "")

    if match is None:
        return None

    first, last = match.groups()

    if not first:
        if not last:
            return None

        suffix_length = int(last)

        if suffix_length == 0:
            raise UnsatisfiableRange(header)

        if size == 0:
            return None

        return max(size - suffix_length, 0), size - 1

    start = int(first)

    if last and int(last) < start:
        return None

    if start >= size:
        raise UnsatisfiableRange(header)

    end = min(int(last), size - 1) if last else size - 1
    return start, end


def file_etag(stat_result: os.stat_result) -> str:
    """Return the 'ETag' for the file 'stat_result' describes

    Sent as strong, though two same-size versions written within one
    filesystem timestamp tick share it. 'st_ctime_ns', which user space
    cannot set, catches a same-size rewrite restoring the mtime (e.g.
    'cp -p', 'tar'); on Windows (CPython 3.13) it is the creation time,
    which a rewrite keeps, so there such a rewrite keeps the tag too.
    """
    return (
        f'"{stat_result.st_mtime_ns:x}-{stat_result.st_ctime_ns:x}'
        f'-{stat_result.st_size:x}"'
    )


def _field_value(
    request_headers: datastructures.Headers,
    name: str,
) -> str | None:
    """Return the value of every field line named 'name', combined

    RFC 9110 §5.3 lets a recipient combine them comma-separated: a list
    field keeps every member, while a doubled 'Range' no longer parses
    and a doubled 'If-Range' no longer matches. Each line loses the
    surrounding spaces and tabs (§5.6.3) which §5.5 excludes from a field
    value; uvicorn's httptools parser keeps the trailing ones.
    """
    lines = [line.strip(" \t") for line in request_headers.getlist(name)]
    return ", ".join(lines) if lines else None


def _matches(field_value: str, etag: str, *, weakly: bool) -> bool:
    """Whether an 'If-Match' / 'If-None-Match' value names 'etag'

    RFC 9110 §8.8.3.2: weak comparison ignores a 'W/' prefix; strong
    comparison never matches a weak tag, as 'etag' itself is strong.
    """
    if field_value == "*":
        return True

    tags = (tag.strip() for tag in field_value.split(","))

    if weakly:
        tags = (tag.removeprefix("W/") for tag in tags)

    return etag in tags


def _read_range(file: typing.BinaryIO, start: int, length: int):
    file.seek(start)
    remaining = length

    while chunk := file.read(min(CHUNKSIZE, remaining)):
        remaining -= len(chunk)
        yield chunk


class OpenFileResponse(responses.StreamingResponse):
    """Stream an open file, or the one byte range a request asks for

    The request's headers decide the response when it is called: an
    unmatched 'If-Match' gets a 412; a matching 'If-None-Match' a 304;
    otherwise a 'Range', unless a mismatched 'If-Range' voids it, gets a
    206 when 'parse_range' resolves it or a 416 when it raises
    'UnsatisfiableRange'; and anything else a 200 of at most the first
    'stat_result.st_size' bytes.

    When called, the response closes 'file' however the call ends.
    Starlette never closes the body iterator, and skips 'background'
    whenever streaming raises (e.g. uvicorn's 'Response content shorter
    than Content-Length' for a file truncated mid-download), so neither
    can be trusted to close it.
    """

    def __init__(
        self,
        file: typing.BinaryIO,
        stat_result: os.stat_result,
        *,
        headers: dict[str, str],
        media_type: str,
    ):
        self._file = file
        self._size = stat_result.st_size
        super().__init__((), headers=headers, media_type=media_type)
        self.headers["accept-ranges"] = "bytes"
        self.headers["etag"] = file_etag(stat_result)

    async def __call__(
        self,
        scope: starlette_types.Scope,
        receive: starlette_types.Receive,
        send: starlette_types.Send,
    ) -> None:
        try:
            self._respond_to(datastructures.Headers(scope=scope))
            await super().__call__(scope, receive, send)
        finally:
            # Safe even mid-read: an anyio cancel waits for the
            # 'to_thread.run_sync' read in 'iterate_in_threadpool' to
            # return, and after a native 'Task.cancel()' 'close' waits on
            # the buffer's lock.
            self._file.close()

    def _respond_to(self, request_headers: datastructures.Headers) -> None:
        """Set the status, headers and body the request selects

        The entity-tag preconditions ('If-Match', 'If-None-Match',
        'If-Range') go in RFC 9110 §13.2.2's order, all before the range:
        "Range is ignored when a conditional GET would result in a 304
        (Not Modified) response" (§14.2). 'If-Unmodified-Since' and
        'If-Modified-Since' are not evaluated: this response publishes no
        'Last-Modified' for a client to send back.
        """
        etag = self.headers["etag"]
        if_match = _field_value(request_headers, "if-match")

        if if_match is not None and not _matches(if_match, etag, weakly=False):
            self.status_code = 412
            self.headers["content-length"] = "0"
            return

        if_none_match = _field_value(request_headers, "if-none-match")

        if if_none_match is not None and _matches(
            if_none_match, etag, weakly=True
        ):
            self.status_code = 304
            # RFC 9110 §15.4.5: a 304 should not repeat 'Content-Type'
            # (§8.3); nor is 'content-length' set for one (§8.6 allows
            # either).
            del self.headers["content-type"]
            return

        if_range = _field_value(request_headers, "if-range")

        if if_range is None or if_range == etag:
            range_header = _field_value(request_headers, "range")
        else:
            range_header = None

        try:
            selected = parse_range(range_header, self._size)
        except UnsatisfiableRange:
            self.status_code = 416
            self.headers["content-range"] = f"bytes */{self._size}"
            self.headers["content-length"] = "0"
            return

        if selected is None:
            start, end = 0, self._size - 1
        else:
            start, end = selected
            self.status_code = 206
            self.headers["content-range"] = f"bytes {start}-{end}/{self._size}"

        length = end - start + 1
        self.headers["content-length"] = str(length)
        # A file grown after 'stat' must not outrun 'content-length'.
        self.body_iterator = concurrency.iterate_in_threadpool(
            _read_range(self._file, start, length)
        )
