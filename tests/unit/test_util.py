import contextlib
import datetime
import errno
import hashlib
import io
import os
import pathlib
from unittest import mock

import logfire
import pytest
from starlette import datastructures

from soliplex import loggers
from soliplex import util

GIT_HASH = "test-git-hash"
GIT_BRANCH = "test-git-branch"
GIT_TAG = "test-git-tag"


@pytest.mark.parametrize(
    "to_scrub, expected",
    [
        ({}, {}),
        ({"foo": "bar"}, {"foo": "bar"}),
        ({"foo": "bar", "_qux": "spam"}, {"foo": "bar"}),
        (
            {"foo": "bar", "baz": {"spam": "qux"}},
            {"foo": "bar", "baz": {"spam": "qux"}},
        ),
        (
            {"foo": "bar", "baz": {"_spam": "qux"}},
            {"foo": "bar", "baz": {}},
        ),
        ({"foo": "bar", "spam": []}, {"foo": "bar", "spam": []}),
        (
            {"foo": "bar", "spam": [{"baz": "bam"}]},
            {"foo": "bar", "spam": [{"baz": "bam"}]},
        ),
        (
            {"foo": "bar", "spam": [{"baz": "bam", "_bif": "spaz"}]},
            {"foo": "bar", "spam": [{"baz": "bam"}]},
        ),
    ],
)
def test_scrub_private_keys(to_scrub, expected):
    found = util.scrub_private_keys(to_scrub)

    assert found == expected


@pytest.mark.parametrize("w_override_files", [False, True])
@pytest.mark.parametrize("w_file_path_file", [False, True])
def test_gitmetadata_ctor(temp_dir, w_file_path_file, w_override_files):
    if w_file_path_file:
        file_path = temp_dir / "filename.txt"
        file_path.touch()
    else:
        file_path = temp_dir

    if w_override_files:
        hash_file = temp_dir / "git-hash.txt"
        hash_file.write_text(GIT_HASH)
        branch_file = temp_dir / "git-branch.txt"
        branch_file.write_text(GIT_BRANCH)
        tag_file = temp_dir / "git-tag.txt"
        tag_file.write_text(GIT_TAG)

    found = util.GitMetadata(file_path)

    if w_override_files:
        assert found._git_hash == GIT_HASH
        assert found._git_branch == GIT_BRANCH
        assert found._git_tag == GIT_TAG
    else:
        assert found._git_hash is None
        assert found._git_branch is None
        assert found._git_tag is None


# Git refnames may hold any UTF-8, so the override files are read as
# UTF-8 rather than the host locale encoding. Under 'cp1252' (the Windows
# default) '’' / '—' would mojibake silently and 'Ł' (U+0141 ->
# b"\xc5\x81") would raise, since 0x81 is one of cp1252's undefined
# slots. Written as bytes so the fixture is UTF-8 on any host.
NON_ASCII_HASH = "hash-Łódź"
NON_ASCII_BRANCH = "feature/Ada-Lovelace’s-notes"
NON_ASCII_TAG = "v1.0—Łódź"


def test_gitmetadata_ctor_w_non_ascii_override_files(temp_dir):
    """UTF-8 override files decode the same whatever the host locale."""
    (temp_dir / "git-hash.txt").write_bytes(NON_ASCII_HASH.encode("utf-8"))
    (temp_dir / "git-branch.txt").write_bytes(NON_ASCII_BRANCH.encode("utf-8"))
    (temp_dir / "git-tag.txt").write_bytes(NON_ASCII_TAG.encode("utf-8"))

    found = util.GitMetadata(temp_dir)

    assert found._git_hash == NON_ASCII_HASH
    assert found._git_branch == NON_ASCII_BRANCH
    assert found._git_tag == NON_ASCII_TAG


@pytest.mark.parametrize("w_already", [None, "already"])
@mock.patch("soliplex.util.subprocess")
def test_gitmetadata_git_hash(subp, temp_dir, w_already):
    gitmeta = util.GitMetadata(temp_dir)

    if w_already:
        expected = gitmeta._git_hash = "already"
    else:
        subp.check_output.return_value = f"{GIT_HASH}\n".encode("ascii")
        expected = GIT_HASH

    found = gitmeta.git_hash

    assert found == expected

    if w_already:
        subp.check_output.assert_not_called()
    else:
        subp.check_output.assert_called_once_with(
            ["git", "-C", str(temp_dir), "rev-parse", "HEAD"],
            stderr=subp.DEVNULL,
        )


@pytest.mark.parametrize(
    "w_lines, expected",
    [
        ([], None),
        (
            ["  other-branch"],
            None,
        ),
        (
            [
                f"* {GIT_BRANCH}",
            ],
            GIT_BRANCH,
        ),
        (
            [
                "  other-branch",
                f"* {GIT_BRANCH}",
            ],
            GIT_BRANCH,
        ),
        (
            [
                "  other-branch",
                f"* {GIT_BRANCH}",
                "  waaa-branch",
            ],
            GIT_BRANCH,
        ),
    ],
)
@pytest.mark.parametrize("w_already", [None, "already"])
@mock.patch("soliplex.util.subprocess")
def test_gitmetadata_git_branch(subp, temp_dir, w_already, w_lines, expected):
    gitmeta = util.GitMetadata(temp_dir)

    if w_already:
        expected = gitmeta._git_branch = "already"
    else:
        subp.check_output.return_value = "\n".join(w_lines).encode("ascii")

    found = gitmeta.git_branch

    assert found == expected

    if w_already:
        subp.check_output.assert_not_called()
    else:
        subp.check_output.assert_called_once_with(
            ["git", "-C", str(temp_dir), "branch", "--list"],
            stderr=subp.DEVNULL,
        )


@pytest.mark.parametrize(
    "w_lines, expected",
    [
        ([], None),
        (
            ["DEADBEEF other-tag"],
            None,
        ),
        (
            [
                f"{GIT_HASH} {GIT_TAG}",
            ],
            GIT_TAG,
        ),
        (
            [
                "DEADBEEF other-tag",
                f"{GIT_HASH} {GIT_TAG}",
            ],
            GIT_TAG,
        ),
        (
            [
                "DEADBEEF other-tag",
                "",
                f"{GIT_HASH} {GIT_TAG}",
                "FACEDACE waaa-tag",
            ],
            GIT_TAG,
        ),
    ],
)
@pytest.mark.parametrize("w_already", [None, "already"])
@mock.patch("soliplex.util.subprocess")
def test_gitmetadata_git_tag(subp, temp_dir, w_already, w_lines, expected):
    gitmeta = util.GitMetadata(temp_dir)
    gitmeta._git_hash = GIT_HASH

    if w_already:
        expected = gitmeta._git_tag = "already"
    else:
        subp.check_output.return_value = "\n".join(w_lines).encode("ascii")

    found = gitmeta.git_tag

    assert found == expected

    if w_already:
        subp.check_output.assert_not_called()
    else:
        subp.check_output.assert_called_once_with(
            [
                "git",
                "-C",
                str(temp_dir),
                "tag",
                "--list",
                "--sort=creatordate",
                "--format=%(objectname) %(refname:strip=2)",
            ],
            stderr=subp.DEVNULL,
        )


@mock.patch("soliplex.util.subprocess.check_output")
def test_gitmetadata_git_hash_w_calledprocesserror(check_output, temp_dir):
    """Test git_hash returns 'unknown' when git command fails."""
    import subprocess

    gitmeta = util.GitMetadata(temp_dir)
    check_output.side_effect = subprocess.CalledProcessError(128, "git")

    found = gitmeta.git_hash

    assert found == "unknown"


@mock.patch("soliplex.util.subprocess.check_output")
def test_gitmetadata_git_branch_w_calledprocesserror(check_output, temp_dir):
    """Test git_branch returns 'unknown' when git command fails."""
    import subprocess

    gitmeta = util.GitMetadata(temp_dir)
    check_output.side_effect = subprocess.CalledProcessError(128, "git")

    found = gitmeta.git_branch

    assert found == "unknown"


@mock.patch("soliplex.util.subprocess.check_output")
def test_gitmetadata_git_tag_w_calledprocesserror(check_output, temp_dir):
    """Test git_tag returns 'unknown' when git command fails."""
    import subprocess

    gitmeta = util.GitMetadata(temp_dir)
    gitmeta._git_hash = GIT_HASH  # Set hash so tag lookup proceeds
    check_output.side_effect = subprocess.CalledProcessError(128, "git")

    found = gitmeta.git_tag

    assert found == "unknown"


@pytest.mark.parametrize(
    "start_url, expected",
    [
        # HTTP default port
        (
            "http://localhost:80/foo/bar",
            "http://localhost/foo/bar",
        ),
        # HTTPS default port
        (
            "https://localhost:443/foo/bar",
            "https://localhost/foo/bar",
        ),
        # HTTP non-default port
        (
            "http://localhost:8080/foo/bar",
            "http://localhost:8080/foo/bar",
        ),
        # HTTPS non-default port
        (
            "https://localhost:4443/foo/bar",
            "https://localhost:4443/foo/bar",
        ),
        # no port
        (
            "http://localhost/foo/bar",
            "http://localhost/foo/bar",
        ),
        # username / password
        (
            "http://user:pass@localhost:80/foo/bar",
            "http://user:pass@localhost/foo/bar",
        ),
        (
            "https://user:pass@localhost:443/foo/bar",
            "https://user:pass@localhost/foo/bar",
        ),
        (
            "http://user:pass@localhost:8080/foo/bar",
            "http://user:pass@localhost:8080/foo/bar",
        ),
        (
            "https://user:pass@localhost:4443/foo/bar",
            "https://user:pass@localhost:4443/foo/bar",
        ),
        # Only username
        (
            "http://user@localhost:80/foo/bar",
            "http://user@localhost/foo/bar",
        ),
        (
            "https://user@localhost:443/foo/bar",
            "https://user@localhost/foo/bar",
        ),
        (
            "http://user@localhost:8080/foo/bar",
            "http://user@localhost:8080/foo/bar",
        ),
        (
            "https://user@localhost:4443/foo/bar",
            "https://user@localhost:4443/foo/bar",
        ),
        # Query string
        (
            "http://localhost:80/foo/bar?baz=1&qux=2",
            "http://localhost/foo/bar?baz=1&qux=2",
        ),
        (
            "https://localhost:443/foo/bar?baz=1",
            "https://localhost/foo/bar?baz=1",
        ),
        (
            "http://localhost:8080/foo/bar?baz=1",
            "http://localhost:8080/foo/bar?baz=1",
        ),
        # Anchor fragment
        (
            "http://localhost:80/foo/bar#frag",
            "http://localhost/foo/bar#frag",
        ),
        (
            "https://localhost:443/foo/bar#frag",
            "https://localhost/foo/bar#frag",
        ),
        (
            "http://localhost:8080/foo/bar#frag",
            "http://localhost:8080/foo/bar#frag",
        ),
        # Query string + anchor fragment
        (
            "http://localhost:80/foo/bar?baz=1#frag",
            "http://localhost/foo/bar?baz=1#frag",
        ),
        (
            "https://localhost:443/foo/bar?baz=1#frag",
            "https://localhost/foo/bar?baz=1#frag",
        ),
        (
            "http://localhost:8080/foo/bar?baz=1#frag",
            "http://localhost:8080/foo/bar?baz=1#frag",
        ),
    ],
)
def test_strip_default_port(start_url, expected):
    found = util.strip_default_port(datastructures.URL(start_url))

    assert found == expected


def test_modified_at_is_utc():
    stat_result = os.stat_result((0,) * 8 + (1_761_725_730, 0))

    found = util.modified_at(stat_result)

    # On a UTC host a local time compares and prints the same as UTC.
    assert found.tzinfo is datetime.UTC


@pytest.mark.parametrize(
    "w_mtime, expected",
    [
        pytest.param(
            1_761_725_730.5,
            datetime.datetime(
                2025, 10, 29, 8, 15, 30, 500_000, tzinfo=datetime.UTC
            ),
            id="sub_second",
        ),
        pytest.param(-62_135_596_801, None, id="before_year_1"),
        pytest.param(
            -62_135_596_800,
            datetime.datetime(1, 1, 1, tzinfo=datetime.UTC),
            id="first_second_of_year_1",
        ),
        pytest.param(
            253_402_300_799,
            datetime.datetime(9999, 12, 31, 23, 59, 59, tzinfo=datetime.UTC),
            id="last_second_of_year_9999",
        ),
        pytest.param(253_402_300_800, None, id="year_10000"),
    ],
)
def test_modified_at_w_mtime(w_mtime, expected):
    stat_result = os.stat_result((0,) * 8 + (w_mtime, 0))

    found = util.modified_at(stat_result)

    assert found == expected


def test_upload_files_maps_file_to_its_stat(temp_dir):
    file_path = temp_dir / "a.txt"
    file_path.write_text("a")
    expected = file_path.stat()

    found = util.upload_files(temp_dir)

    assert found == {"a.txt": expected}


def test_upload_files_skips_subdirectory(temp_dir):
    (temp_dir / "sub").mkdir()

    found = util.upload_files(temp_dir)

    assert found == {}


def test_upload_files_wo_directory(temp_dir):

    found = util.upload_files(temp_dir / "nonesuch")

    assert found == {}


def test_upload_files_skips_file_removed_before_stat(temp_dir):
    (temp_dir / "kept.txt").write_text("kept")
    (temp_dir / "vanishing.txt").write_text("vanishing")
    real_glob = pathlib.Path.glob

    def glob_then_remove(path, pattern):
        found = list(real_glob(path, pattern))
        (path / "vanishing.txt").unlink()
        return found

    with mock.patch.object(
        pathlib.Path,
        "glob",
        autospec=True,
        side_effect=glob_then_remove,
    ):
        found = util.upload_files(temp_dir)

    assert list(found) == ["kept.txt"]


def test_upload_files_skips_hidden_file(temp_dir):
    (temp_dir / "kept.txt").write_text("kept")
    (temp_dir / ".hidden").write_text("hidden")

    found = util.upload_files(temp_dir)

    assert list(found) == ["kept.txt"]


@pytest.mark.parametrize(
    "name, expected",
    [
        ("report.pdf", False),
        ("a.nfs1", False),
        (".env", True),
        (".nfs000000000001", True),
        (f"{util.UPLOAD_PARTIAL_PREFIX}0123abcd", True),
    ],
)
def test_is_hidden_upload_name(name, expected):
    found = util.is_hidden_upload_name(name)

    assert found is expected


def test_store_upload_wo_directory(temp_dir):
    source = io.BytesIO(b"content")
    source.seek(3)
    target = temp_dir / "uploads" / "a.txt"

    util.store_upload(source, target)

    assert target.read_bytes() == b"content"
    assert [path.name for path in target.parent.iterdir()] == ["a.txt"]


def test_store_upload_replaces_existing(temp_dir):
    source = io.BytesIO(b"new")
    target = temp_dir / "a.txt"
    target.write_bytes(b"old content")

    util.store_upload(source, target)

    assert target.read_bytes() == b"new"
    assert [path.name for path in temp_dir.iterdir()] == ["a.txt"]


def test_store_upload_w_copy_failure(temp_dir):
    source = mock.create_autospec(io.BytesIO, instance=True)
    source.read.side_effect = OSError("broken spool")
    target = temp_dir / "a.txt"
    target.write_bytes(b"old content")

    with pytest.raises(OSError, match="broken spool"):
        util.store_upload(source, target)

    assert target.read_bytes() == b"old content"
    assert [path.name for path in temp_dir.iterdir()] == ["a.txt"]


@mock.patch.object(util, "logger")
def test_store_upload_w_cleanup_failure(logger, temp_dir):
    source = mock.create_autospec(io.BytesIO, instance=True)
    source.read.side_effect = OSError("broken spool")
    target = temp_dir / "a.txt"

    with (
        mock.patch.object(
            pathlib.Path,
            "unlink",
            side_effect=OSError("stuck"),
        ),
        pytest.raises(OSError, match="broken spool"),
    ):
        util.store_upload(source, target)

    (left_behind,) = temp_dir.iterdir()
    assert left_behind.name.startswith(util.UPLOAD_PARTIAL_PREFIX)
    logger.exception.assert_called_once_with(
        loggers.UPLOADS_PARTIAL_NOT_REMOVED,
        left_behind,
    )


CONTENT = b"content" * 1000
CONTENT_SHA256 = hashlib.sha256(CONTENT).hexdigest()


@pytest.mark.parametrize("w_staging_path", [None, "/elsewhere/staging"])
def test_upload_staging_dir(w_staging_path):
    uploads_root = pathlib.Path("/uploads/rooms")

    found = util.upload_staging_dir(uploads_root, w_staging_path)

    if w_staging_path is None:
        assert found == uploads_root / util.UPLOAD_STAGING_DIRNAME
    else:
        assert found == pathlib.Path(w_staging_path)


def test_discard_staged_upload(temp_dir):
    staged = temp_dir / "staged"
    staged.write_bytes(b"x")

    util.discard_staged_upload(staged)
    util.discard_staged_upload(staged)  # already gone:  no error

    assert not staged.exists()


@mock.patch.object(util, "logger")
def test_discard_staged_upload_w_failure(logger, temp_dir):
    staged = temp_dir / "staged"

    with mock.patch.object(
        pathlib.Path,
        "unlink",
        side_effect=OSError("stuck"),
    ):
        util.discard_staged_upload(staged)

    logger.exception.assert_called_once_with(
        loggers.UPLOADS_PARTIAL_NOT_REMOVED,
        staged,
    )


@pytest.mark.parametrize("w_chunk_bytes", [None, 1000, 3])
def test_stage_upload(temp_dir, w_chunk_bytes):
    source = io.BytesIO(CONTENT)
    source.seek(3)  # copied from the start regardless
    staging_dir = temp_dir / "uploads" / util.UPLOAD_STAGING_DIRNAME

    with contextlib.ExitStack() as stack:
        if w_chunk_bytes is not None:
            stack.enter_context(
                mock.patch.object(
                    util,
                    "_UPLOAD_COPY_CHUNK_BYTES",
                    w_chunk_bytes,
                )
            )

        found = util.stage_upload(source, staging_dir)

    assert found.path.parent == staging_dir
    assert found.path.read_bytes() == CONTENT
    assert found.size_bytes == len(CONTENT)
    assert found.sha256 == CONTENT_SHA256
    assert list(staging_dir.iterdir()) == [found.path]


def test_stage_upload_empty(temp_dir):
    found = util.stage_upload(io.BytesIO(b""), temp_dir)

    assert found.size_bytes == 0
    assert found.sha256 == hashlib.sha256(b"").hexdigest()


def test_stage_upload_w_copy_failure(temp_dir):
    source = mock.create_autospec(io.BytesIO, instance=True)
    source.read.side_effect = OSError("broken spool")

    with pytest.raises(OSError, match="broken spool"):
        util.stage_upload(source, temp_dir)

    assert list(temp_dir.iterdir()) == []


def _staged(temp_dir, content=CONTENT):
    staging_dir = temp_dir / util.UPLOAD_STAGING_DIRNAME
    return util.stage_upload(io.BytesIO(content), staging_dir)


def test_promote_upload_wo_directory(temp_dir):
    staged = _staged(temp_dir)
    target = temp_dir / "room" / "a.txt"

    util.promote_upload(staged, target)

    assert target.read_bytes() == CONTENT
    assert not staged.path.exists()
    assert [path.name for path in target.parent.iterdir()] == ["a.txt"]


def test_promote_upload_replaces_existing(temp_dir):
    staged = _staged(temp_dir, b"new")
    target = temp_dir / "room" / "a.txt"
    target.parent.mkdir()
    target.write_bytes(b"old content")

    util.promote_upload(staged, target)

    assert target.read_bytes() == b"new"


@mock.patch.object(util, "logger")
def test_promote_upload_cross_device(logger, temp_dir):
    staged = _staged(temp_dir)
    target = temp_dir / "room" / "a.txt"
    real_replace = os.replace
    calls = []

    def replace(src, dst):
        calls.append((src, dst))

        if len(calls) == 1:  # the rename out of staging
            raise OSError(errno.EXDEV, "Invalid cross-device link")

        return real_replace(src, dst)

    with mock.patch.object(os, "replace", side_effect=replace):
        util.promote_upload(staged, target)

    assert target.read_bytes() == CONTENT
    assert not staged.path.exists()
    # Copied in through a hidden partial, renamed onto the target.
    (_, (partial, dst)) = calls
    assert pathlib.Path(partial).name.startswith(util.UPLOAD_PARTIAL_PREFIX)
    assert dst == target
    logger.warning.assert_called_once_with(
        loggers.UPLOADS_PROMOTE_CROSS_DEVICE,
        target,
    )


def test_promote_upload_w_other_failure(temp_dir):
    staged = _staged(temp_dir)
    target = temp_dir / "room" / "a.txt"

    with (
        mock.patch.object(
            os,
            "replace",
            side_effect=OSError(errno.EACCES, "denied"),
        ),
        pytest.raises(OSError, match="denied"),
    ):
        util.promote_upload(staged, target)

    # Left for the caller to discard.
    assert staged.path.read_bytes() == CONTENT
    assert not target.exists()


NOW = 1_000_000.0


def _aged(path, age_seconds):
    path.write_bytes(b"x")
    os.utime(path, (NOW - age_seconds, NOW - age_seconds))
    return path


def test_sweep_upload_staging(temp_dir):
    stale = _aged(temp_dir / "stale", util.UPLOAD_STAGING_MAX_AGE_SECONDS)
    fresh = _aged(temp_dir / "fresh", 10)

    found = util.sweep_upload_staging(temp_dir, now=NOW)

    assert found == [stale]
    assert not stale.exists()
    assert fresh.exists()


def test_sweep_upload_staging_w_max_age(temp_dir):
    older = _aged(temp_dir / "older", 100)
    _aged(temp_dir / "newer", 10)

    found = util.sweep_upload_staging(temp_dir, 50, now=NOW)

    assert found == [older]


def test_sweep_upload_staging_wo_now(temp_dir):
    path = temp_dir / "staged"
    path.write_bytes(b"x")

    found = util.sweep_upload_staging(temp_dir)

    assert found == []
    assert path.exists()


def test_sweep_upload_staging_wo_directory(temp_dir):
    found = util.sweep_upload_staging(temp_dir / "nonesuch")

    assert found == []


@pytest.mark.parametrize("w_fails_at", ["stat", "unlink"])
def test_sweep_upload_staging_w_vanishing_entry(temp_dir, w_fails_at):
    _aged(temp_dir / "stale", 1000)

    if w_fails_at == "stat":
        patch = mock.patch.object(
            os.DirEntry,
            "stat",
            side_effect=FileNotFoundError(),
        )
    else:
        patch = mock.patch.object(
            pathlib.Path,
            "unlink",
            side_effect=FileNotFoundError(),
        )

    with patch:
        found = util.sweep_upload_staging(temp_dir, 50, now=NOW)

    assert found == []


@mock.patch.object(util, "logger")
def test_sweep_upload_staging_w_unlink_failure(logger, temp_dir):
    stale = _aged(temp_dir / "stale", 1000)

    with mock.patch.object(
        pathlib.Path,
        "unlink",
        side_effect=PermissionError("denied"),
    ):
        found = util.sweep_upload_staging(temp_dir, 50, now=NOW)

    assert found == []
    logger.exception.assert_called_once_with(
        loggers.UPLOADS_PARTIAL_NOT_REMOVED,
        stale,
    )


@mock.patch.object(util, "logger")
@mock.patch.object(util, "sweep_upload_staging")
def test_sweep_upload_staging_dirs(sweep, logger):
    one = pathlib.Path("/uploads/rooms/.soliplex-staging")
    two = pathlib.Path("/uploads/threads/.soliplex-staging")
    three = pathlib.Path("/unreadable")
    removed = [one / "a", one / "b"]
    sweep.side_effect = [removed, [], PermissionError("denied")]

    util.sweep_upload_staging_dirs([one, two, one, three], 99)

    # Each directory once, in order.
    assert sweep.call_args_list == [
        mock.call(one, 99),
        mock.call(two, 99),
        mock.call(three, 99),
    ]
    logger.info.assert_called_once_with(
        loggers.UPLOADS_STAGING_SWEPT,
        2,
        one,
    )
    logger.exception.assert_called_once_with(
        loggers.UPLOADS_STAGING_SWEEP_FAILED,
        three,
    )


@pytest.fixture
def mock_span():
    with mock.patch.object(
        logfire, "start_span", mock.MagicMock(), create=True
    ) as patched:
        yield patched


@pytest.mark.anyio
def test_logfile_span_w_sync_function(mock_span):
    @util.logfire_span("test_span")
    def foo(x):
        return x + 1

    result = foo(3)
    assert result == 4
    mock_span.assert_called_once_with("test_span")
    # Check that the context manager was entered and exited
    assert mock_span.return_value.__enter__.called
    assert mock_span.return_value.__exit__.called


@pytest.mark.anyio
async def test_logfile_span_w_async_function(mock_span):
    @util.logfire_span("test_async_span")
    async def bar(x):
        return x * 2

    result = await bar(4)
    assert result == 8
    mock_span.assert_called_once_with("test_async_span")
    # Check that the context manager was entered and exited
    assert mock_span.return_value.__enter__.called
    assert mock_span.return_value.__exit__.called


def test_logfile_span_preserves_function_metadata(mock_span):
    @util.logfire_span("meta_span")
    def baz():
        """A test docstring."""

    assert baz.__name__ == "baz"
    assert baz.__doc__ == "A test docstring."


@pytest.mark.parametrize(
    "text, expected",
    [
        # Test 4+ dots get replaced with ...
        ("foo....bar", "foo...bar"),
        ("foo.....bar", "foo...bar"),
        ("foo..........bar", "foo...bar"),
        # Test 2+ ellipses get replaced with …
        ("foo……bar", "foo…bar"),
        ("foo………bar", "foo…bar"),
        ("foo…………bar", "foo…bar"),
        # Test 3 or fewer dots are not modified
        ("foo...bar", "foo...bar"),
        ("foo..bar", "foo..bar"),
        ("foo.bar", "foo.bar"),
        ("foobar", "foobar"),
        # Test 1 ellipse is not modified
        ("foo…bar", "foo…bar"),
        # Test multiple replacements in same string
        ("foo....bar....baz", "foo...bar...baz"),
        ("foo……bar……baz", "foo…bar…baz"),
        ("start......middle.....end", "start...middle...end"),
        # Test edge cases
        ("", ""),
        ("....", "..."),
        ("...", "..."),
        ("..........", "..."),
        ("…", "…"),
        ("……", "…"),
        # Test dots at beginning/end of string
        ("....text", "...text"),
        ("text....", "text..."),
        # Test ellipses at beginning/end of string
        ("text……", "text…"),
        ("……text", "…text"),
        # Test dots with newlines and other characters
        ("line1....\nline2", "line1...\nline2"),
        ("test....\t....test", "test...\t...test"),
        # Test ellipses with newlines and other characters
        ("line1……\nline2", "line1…\nline2"),
        ("test……\t……test", "test…\t…test"),
    ],
)
def test_preprocess_markdown(text, expected):
    assert util.preprocess_markdown(text) == expected


@pytest.mark.parametrize(
    "w_object, expectation",
    [
        (
            datetime.date(2026, 1, 27),
            contextlib.nullcontext("2026-01-27"),
        ),
        (
            datetime.time(9, 49, 27),
            contextlib.nullcontext("09:49:27"),
        ),
        (
            datetime.datetime(2026, 1, 27, 9, 49, 27, tzinfo=datetime.UTC),
            contextlib.nullcontext("2026-01-27T09:49:27+00:00"),
        ),
        (
            object(),
            pytest.raises(util.SQLA_JSONSerializationError),
        ),
    ],
)
def test_sqla_json_defaults(w_object, expectation):
    with expectation as expected:
        found = util.sqla_json_defaults(w_object)

    if not isinstance(expected, pytest.ExceptionInfo):
        assert found == expected


@mock.patch("json.dumps")
def test_serialize_sqla_json(jd):
    data = {
        "timestamp": datetime.datetime.now(datetime.UTC),
    }

    found = util.serialize_sqla_json(data)

    assert found is jd.return_value

    jd.assert_called_once_with(data, default=util.sqla_json_defaults)


def test_stale_staged_uploads(temp_dir):
    stale = _aged(temp_dir / "stale", util.UPLOAD_STAGING_MAX_AGE_SECONDS)
    _aged(temp_dir / "fresh", 10)

    found = util.stale_staged_uploads(temp_dir, now=NOW)

    assert found == [stale]
    assert stale.exists()


def test_stale_staged_uploads_wo_now(temp_dir):
    (temp_dir / "staged").write_bytes(b"x")

    assert util.stale_staged_uploads(temp_dir, 3600) == []


def test_stale_staged_uploads_wo_directory(temp_dir):
    assert util.stale_staged_uploads(temp_dir / "nonesuch", now=NOW) == []


def test_stale_upload_partials(temp_dir):
    prefix = util.UPLOAD_PARTIAL_PREFIX
    room = temp_dir / "room"
    room.mkdir()
    thread = temp_dir / "6f1c2b2e-0000-4000-8000-000000000000"
    thread.mkdir()
    staging = temp_dir / util.UPLOAD_STAGING_DIRNAME
    staging.mkdir()

    stale_room = _aged(room / f"{prefix}aaaa", 1000)
    stale_thread = _aged(thread / f"{prefix}bbbb", 1000)
    _aged(room / f"{prefix}fresh", 10)
    _aged(room / "stored.txt", 1000)  # an upload, not a partial
    _aged(staging / f"{prefix}hidden", 1000)  # hidden dirs not entered
    _aged(temp_dir / "loose.txt", 1000)  # a file, not a room / thread dir

    found = util.stale_upload_partials(temp_dir, 50, now=NOW)

    assert sorted(found) == sorted([stale_room, stale_thread])


def test_stale_upload_partials_wo_now(temp_dir):
    room = temp_dir / "room"
    room.mkdir()
    (room / f"{util.UPLOAD_PARTIAL_PREFIX}aaaa").write_bytes(b"x")

    assert util.stale_upload_partials(temp_dir, 3600) == []


def test_stale_upload_partials_wo_directory(temp_dir):
    assert util.stale_upload_partials(temp_dir / "nonesuch", now=NOW) == []


@mock.patch.object(util, "logger")
def test_remove_stale_uploads(logger, temp_dir):
    gone = _aged(temp_dir / "gone", 0)
    vanished = temp_dir / "vanished"
    stuck = _aged(temp_dir / "stuck", 0)
    real_unlink = pathlib.Path.unlink

    def unlink(path, *args, **kwargs):
        if path.name == "stuck":
            raise PermissionError("denied")
        return real_unlink(path, *args, **kwargs)

    with mock.patch.object(pathlib.Path, "unlink", unlink):
        removed, failed = util.remove_stale_uploads([gone, vanished, stuck])

    assert removed == [gone]
    assert failed == [stuck]
    assert not gone.exists()
    assert stuck.exists()
    logger.exception.assert_called_once_with(
        loggers.UPLOADS_PARTIAL_NOT_REMOVED,
        stuck,
    )
