import os
import re
import typing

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


def _read_at_most(file: typing.BinaryIO, size: int):
    remaining = size

    while chunk := file.read(min(CHUNKSIZE, remaining)):
        remaining -= len(chunk)
        yield chunk


class OpenFileResponse(responses.StreamingResponse):
    """Stream at most the first 'stat_result.st_size' bytes of an open
    file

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
        self.file = file
        super().__init__(
            # A file grown after 'stat' must not outrun 'content-length'.
            _read_at_most(file, stat_result.st_size),
            headers=headers,
            media_type=media_type,
        )
        self.headers["content-length"] = str(stat_result.st_size)

    async def __call__(
        self,
        scope: starlette_types.Scope,
        receive: starlette_types.Receive,
        send: starlette_types.Send,
    ) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Safe even mid-read: an anyio cancel waits for Starlette's
            # 'to_thread.run_sync' read to return, and after a native
            # 'Task.cancel()' 'close' waits on the buffer's lock.
            self.file.close()
