import os
import typing

from starlette import responses
from starlette import types as starlette_types

CHUNKSIZE = 2**16  # 64k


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
