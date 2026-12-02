import contextlib
from unittest import mock

import pydantic_ai
import pytest

from soliplex import agents
from soliplex import installation
from soliplex.tools import file_uploads as file_uploads_tools

TEST_ROOM_ID = "test-room-id"
TEST_THREAD_ID = "test-thread-id"
TEST_FILENAME = "test.txt"
BOGUS_FILENAME = "bogus.txt"
FILENAME_WITH_LEADING_SLASH = object()
FILENAME_WITH_DOTS = "../escaped.txt"
FILENAME_WITH_HIDDEN = ".hidden.txt"
FILENAME_WITH_SUBDIR = "subdir/file.txt"
FILE_CONTENT_BYTES = "\u00001234\u0345".encode("utf-16")
FILE_CONTENT_TEXT = "test thread file content"

no_error = contextlib.nullcontext


@pytest.fixture
def the_installation():
    return mock.create_autospec(installation.Installation)


@pytest.fixture
def ctx_w_deps(the_installation):
    ctx = mock.create_autospec(pydantic_ai.RunContext)
    ctx.deps = mock.create_autospec(agents.AgentDependencies)
    ctx.deps.the_installation = the_installation
    ctx.deps.room_id = TEST_ROOM_ID
    ctx.deps.thread_id = TEST_THREAD_ID

    return ctx


@pytest.fixture
def uploads_path(temp_dir):
    result = temp_dir / "uploads"
    return result


@pytest.fixture
def rooms_upload_path(uploads_path):
    result = uploads_path / "rooms"
    return result


@pytest.fixture
def threads_upload_path(uploads_path):
    result = uploads_path / "threads"
    return result


def _populate_escapes(an_uploads_path):
    (an_uploads_path / "subdir").mkdir(parents=True, exist_ok=True)
    (an_uploads_path / FILENAME_WITH_DOTS).write_text("escape with dots")
    (an_uploads_path / FILENAME_WITH_HIDDEN).write_text("escape with hidden")
    (an_uploads_path / FILENAME_WITH_SUBDIR).write_text("escape with subdir")


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_upload_env, w_room_files, expectation",
    [
        (True, (), no_error(set())),
        (True, ["foo.txt", "bar.txt"], no_error({"foo.txt", "bar.txt"})),
        (True, ["foo.txt", ".hidden"], no_error({"foo.txt"})),
        (
            True,
            None,
            pytest.raises(file_uploads_tools.UploadsPathNotADirectory),
        ),
        (
            False,
            None,
            pytest.raises(file_uploads_tools.UploadsPathNotConfigured),
        ),
    ],
)
async def test_list_room_file_uploads(
    the_installation,
    ctx_w_deps,
    rooms_upload_path,
    w_upload_env,
    w_room_files,
    expectation,
):
    """List filenames of files uploaded to this room

    Args:
      room_id (str, required): UUID of the current AGUI room
    """
    if w_upload_env:
        the_installation.rooms_upload_path = rooms_upload_path

        if w_room_files is not None:
            room_dir = rooms_upload_path / TEST_ROOM_ID
            room_dir.mkdir(parents=True)

            for filename in w_room_files:
                room_file = room_dir / filename
                room_file.write_text("")
    else:
        the_installation.rooms_upload_path = None

    with expectation as expected:
        found = await file_uploads_tools.list_room_file_uploads(ctx_w_deps)

    if not isinstance(expected, pytest.ExceptionInfo):
        assert set(found) == expected


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_upload_env, w_room_file, w_contents, expectation",
    [
        pytest.param(
            True,
            TEST_FILENAME,
            FILE_CONTENT_BYTES,
            no_error(FILE_CONTENT_BYTES),
            id="ok-bytes",
        ),
        pytest.param(
            True,
            TEST_FILENAME,
            FILE_CONTENT_TEXT,
            no_error(FILE_CONTENT_TEXT),
            id="ok-text",
        ),
        pytest.param(
            True,
            BOGUS_FILENAME,
            None,
            pytest.raises(file_uploads_tools.UploadNotFound),
            id="bogus",
        ),
        pytest.param(
            True,
            FILENAME_WITH_LEADING_SLASH,
            None,
            pytest.raises(file_uploads_tools.UploadNotFound),
            id="with-slash",
        ),
        pytest.param(
            True,
            FILENAME_WITH_DOTS,
            None,
            pytest.raises(file_uploads_tools.UploadNotFound),
            id="with-dots",
        ),
        pytest.param(
            True,
            FILENAME_WITH_HIDDEN,
            None,
            pytest.raises(file_uploads_tools.UploadNotFound),
            id="with-hidden",
        ),
        pytest.param(
            True,
            FILENAME_WITH_SUBDIR,
            None,
            pytest.raises(file_uploads_tools.UploadNotFound),
            id="with-subdir",
        ),
        pytest.param(
            True,
            None,
            None,
            pytest.raises(file_uploads_tools.UploadsPathNotADirectory),
            id="no-dir",
        ),
        pytest.param(
            False,
            None,
            None,
            pytest.raises(file_uploads_tools.UploadsPathNotConfigured),
            id="not-configured",
        ),
    ],
)
async def test_get_room_file_upload(
    the_installation,
    ctx_w_deps,
    temp_dir,
    rooms_upload_path,
    w_upload_env,
    w_room_file,
    w_contents,
    expectation,
):
    """List filenames of files uploaded to this room

    Args:
      room_id (str, required): UUID of the current AGUI room
    """
    if w_room_file is FILENAME_WITH_LEADING_SLASH:
        w_slash = temp_dir / "w_slash.txt"
        w_slash.write_text("with leading slash")
        w_room_file = str(w_slash)

    if w_upload_env:
        the_installation.rooms_upload_path = rooms_upload_path

        if w_room_file is not None:
            room_dir = rooms_upload_path / TEST_ROOM_ID
            room_dir.mkdir(parents=True)
            _populate_escapes(room_dir)

            room_file = room_dir / TEST_FILENAME
            if w_contents is not None:
                if isinstance(w_contents, bytes):
                    room_file.write_bytes(w_contents)
                else:
                    room_file.write_text(w_contents)
    else:
        the_installation.rooms_upload_path = None

    with expectation as expected:
        found = await file_uploads_tools.get_room_file_upload(
            ctx_w_deps,
            filename=w_room_file,
        )

    if not isinstance(expected, pytest.ExceptionInfo):
        assert found == expected


@pytest.mark.anyio
async def test_get_room_file_upload_w_hidden_name(
    the_installation,
    ctx_w_deps,
    rooms_upload_path,
):
    the_installation.rooms_upload_path = rooms_upload_path
    room_dir = rooms_upload_path / TEST_ROOM_ID
    room_dir.mkdir(parents=True)
    (room_dir / ".hidden").write_text(FILE_CONTENT_TEXT)

    with pytest.raises(file_uploads_tools.UploadNotFound):
        await file_uploads_tools.get_room_file_upload(
            ctx_w_deps,
            filename=".hidden",
        )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_upload_env, w_thread_files, expectation",
    [
        (True, (), no_error(set())),
        (True, ["foo.txt", "bar.txt"], no_error({"foo.txt", "bar.txt"})),
        (True, ["foo.txt", ".hidden"], no_error({"foo.txt"})),
        (
            True,
            None,
            pytest.raises(file_uploads_tools.UploadsPathNotADirectory),
        ),
        (
            False,
            None,
            pytest.raises(file_uploads_tools.UploadsPathNotConfigured),
        ),
    ],
)
async def test_list_thread_file_uploads(
    the_installation,
    ctx_w_deps,
    threads_upload_path,
    w_upload_env,
    w_thread_files,
    expectation,
):
    """List filenames of files uploaded to this thread

    Args:
      thread_id (str, required): UUID of the current AGUI thread
    """
    if w_upload_env:
        the_installation.threads_upload_path = threads_upload_path

        if w_thread_files is not None:
            thread_dir = threads_upload_path / TEST_THREAD_ID
            thread_dir.mkdir(parents=True)

            for filename in w_thread_files:
                thread_file = thread_dir / filename
                thread_file.write_text("")
    else:
        the_installation.threads_upload_path = None

    with expectation as expected:
        found = await file_uploads_tools.list_thread_file_uploads(ctx_w_deps)

    if not isinstance(expected, pytest.ExceptionInfo):
        assert set(found) == expected


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_upload_env, w_thread_file, w_contents, expectation",
    [
        pytest.param(
            True,
            TEST_FILENAME,
            FILE_CONTENT_BYTES,
            no_error(FILE_CONTENT_BYTES),
            id="ok-bytes",
        ),
        pytest.param(
            True,
            TEST_FILENAME,
            FILE_CONTENT_TEXT,
            no_error(FILE_CONTENT_TEXT),
            id="ok-text",
        ),
        pytest.param(
            True,
            BOGUS_FILENAME,
            None,
            pytest.raises(file_uploads_tools.UploadNotFound),
            id="bogus",
        ),
        pytest.param(
            True,
            FILENAME_WITH_LEADING_SLASH,
            None,
            pytest.raises(file_uploads_tools.UploadNotFound),
            id="with-slash",
        ),
        pytest.param(
            True,
            FILENAME_WITH_DOTS,
            None,
            pytest.raises(file_uploads_tools.UploadNotFound),
            id="with-dots",
        ),
        pytest.param(
            True,
            FILENAME_WITH_HIDDEN,
            None,
            pytest.raises(file_uploads_tools.UploadNotFound),
            id="with-hidden",
        ),
        pytest.param(
            True,
            FILENAME_WITH_SUBDIR,
            None,
            pytest.raises(file_uploads_tools.UploadNotFound),
            id="with-subdir",
        ),
        pytest.param(
            True,
            None,
            None,
            pytest.raises(file_uploads_tools.UploadsPathNotADirectory),
            id="no-dir",
        ),
        pytest.param(
            False,
            None,
            None,
            pytest.raises(file_uploads_tools.UploadsPathNotConfigured),
            id="not-configured",
        ),
    ],
)
async def test_get_thread_file_upload(
    the_installation,
    ctx_w_deps,
    temp_dir,
    threads_upload_path,
    w_upload_env,
    w_thread_file,
    w_contents,
    expectation,
):
    """List filenames of files uploaded to this thread

    Args:
      thread_id (str, required): UUID of the current AGUI thread
    """
    if w_thread_file is FILENAME_WITH_LEADING_SLASH:
        w_slash = temp_dir / "w_slash.txt"
        w_slash.write_text("with leading slash")
        w_thread_file = str(w_slash)

    if w_upload_env:
        the_installation.threads_upload_path = threads_upload_path

        if w_thread_file is not None:
            thread_dir = threads_upload_path / TEST_THREAD_ID
            thread_dir.mkdir(parents=True)
            _populate_escapes(thread_dir)

            thread_file = thread_dir / TEST_FILENAME
            if w_contents is not None:
                if isinstance(w_contents, bytes):
                    thread_file.write_bytes(w_contents)
                else:
                    thread_file.write_text(w_contents)
    else:
        the_installation.threads_upload_path = None

    with expectation as expected:
        found = await file_uploads_tools.get_thread_file_upload(
            ctx_w_deps,
            filename=w_thread_file,
        )

    if not isinstance(expected, pytest.ExceptionInfo):
        assert found == expected


@pytest.mark.anyio
async def test_get_thread_file_upload_w_hidden_name(
    the_installation,
    ctx_w_deps,
    threads_upload_path,
):
    the_installation.threads_upload_path = threads_upload_path
    thread_dir = threads_upload_path / TEST_THREAD_ID
    thread_dir.mkdir(parents=True)
    (thread_dir / ".hidden").write_text(FILE_CONTENT_TEXT)

    with pytest.raises(file_uploads_tools.UploadNotFound):
        await file_uploads_tools.get_thread_file_upload(
            ctx_w_deps,
            filename=".hidden",
        )
