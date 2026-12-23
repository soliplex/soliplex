"""Serve an already-open file without reopening it by path.

'FileResponse' fills its stat headers from a supplied 'stat_result', but
its '_open_file' reopens 'self.path', which would follow a symlink the
caller opened with 'O_NOFOLLOW' instead. This module serves the caller's
file object through the same response machinery.
"""

import contextlib
import os
import typing

import anyio
from starlette import responses as starlette_responses
from starlette import types as starlette_types


class _CappedReader:
    """Sync binary reader yielding at most 'size' bytes in total

    'FileResponse' streams until a short read; a file that grows after
    its 'fstat' would otherwise send more bytes than the declared
    'content-length'. Reads are capped against the fstat size.
    """

    def __init__(self, file: typing.BinaryIO, size: int):
        self._file = file
        self._size = size
        self._remaining = size

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0 or size > self._remaining:
            size = self._remaining

        chunk = self._file.read(size) if size else b""
        self._remaining -= len(chunk)
        return chunk

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        position = self._file.seek(offset, whence)
        self._remaining = max(0, self._size - position)
        return position

    def close(self) -> None:
        self._file.close()


class NoFollowFileResponse(starlette_responses.FileResponse):
    """Serve 'file' with 'FileResponse' without reopening it

    Reads come from the caller-opened 'file' (e.g. an 'open_beneath' fd),
    so no component of its path is resolved again. 'http.response.pathsend'
    is dropped from the scope, so a server acting on it cannot bypass the
    fd either. The response closes 'file' however the call ends: the
    shielded close in '_open_file' covers a cancellation during streaming,
    the 'finally' here covers every other exit, including one before
    streaming starts and HEAD requests.
    """

    def __init__(
        self,
        file: typing.BinaryIO,
        stat_result: os.stat_result,
        *,
        path: str = "",
        headers: dict[str, str] | None = None,
        media_type: str | None = None,
    ):
        try:
            file.seek(0)
            self._file = file
            self._size = stat_result.st_size
            super().__init__(
                path,
                stat_result=stat_result,
                headers=headers,
                media_type=media_type,
            )
        except Exception:
            file.close()
            raise

    async def __call__(
        self,
        scope: starlette_types.Scope,
        receive: starlette_types.Receive,
        send: starlette_types.Send,
    ) -> None:
        extensions = scope.get("extensions")

        if extensions and "http.response.pathsend" in extensions:
            scope = {
                **scope,
                "extensions": {
                    key: value
                    for key, value in extensions.items()
                    if key != "http.response.pathsend"
                },
            }

        try:
            await super().__call__(scope, receive, send)
        finally:
            if not self._file.closed:
                self._file.close()

    @contextlib.asynccontextmanager
    async def _open_file(self):
        file = anyio.wrap_file(_CappedReader(self._file, self._size))

        try:
            yield file
        finally:
            with anyio.CancelScope(shield=True):
                await file.aclose()
