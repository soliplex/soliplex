import asyncio
import contextlib
import dataclasses
import datetime
import errno
import functools
import hashlib
import json
import logging
import os
import pathlib
import re
import shutil
import stat
import subprocess
import time
import typing
import uuid

import logfire
from starlette import datastructures

from soliplex import loggers

FOUR_OR_MORE_PERIODS = re.compile(r"\.{4,}")
TWO_OR_MORE_ELLIPSES = re.compile(r"…{2,}")

# import to log
logger = logging.getLogger("uvicorn.error")


def scrub_private_keys(
    json_dict: dict[str, typing.Any],
) -> dict[str, typing.Any]:
    """Return a copy of 'json_dict' with private keys removed

    'json_dict'
        the dict to be copied
    """
    scrubbed = {}
    for key, value in json_dict.items():
        if not key.startswith("_"):
            if isinstance(value, dict):
                value = scrub_private_keys(value)
            if isinstance(value, list):
                if value and isinstance(value[0], dict):
                    value = [scrub_private_keys(item) for item in value]
            scrubbed[key] = value
    return scrubbed


class GitMetadata:
    """Capture Git hash / branch / tag information for the repo


    To override these values (e.g., when running in a container without
    a git clone), put the relevant values in these files inside the directory
    referenced by 'file_path':

    - 'git-hash.txt'
    - 'git-branch.txt'
    - 'git-tag.txt'
    """

    _git_hash = None
    _git_branch = None
    _git_tag = None

    def __init__(self, file_path: str | pathlib.Path):
        self.file_path = pathlib.Path(file_path)
        self.repo_dir = (
            self.file_path.parent
            if self.file_path.is_file()
            else self.file_path
        )

        hash_path = self.repo_dir / "git-hash.txt"

        if hash_path.is_file():
            self._git_hash = hash_path.read_text(encoding="utf-8").strip()

        branch_path = self.repo_dir / "git-branch.txt"

        if branch_path.is_file():
            self._git_branch = branch_path.read_text(encoding="utf-8").strip()

        tag_path = self.repo_dir / "git-tag.txt"

        if tag_path.is_file():
            self._git_tag = tag_path.read_text(encoding="utf-8").strip()

    @property
    def git_hash(self) -> str:
        if self._git_hash is None:
            repo_dir = str(self.repo_dir)
            try:
                self._git_hash = (
                    subprocess.check_output(
                        ["git", "-C", repo_dir, "rev-parse", "HEAD"],
                        stderr=subprocess.DEVNULL,
                    )
                    .decode("utf-8")
                    .strip()
                )
            except subprocess.CalledProcessError:
                self._git_hash = "unknown"

        return self._git_hash

    @property
    def git_branch(self) -> str:
        if self._git_branch is None:
            repo_dir = str(self.repo_dir)
            try:
                branches_lines = subprocess.check_output(
                    [
                        "git",
                        "-C",
                        repo_dir,
                        "branch",
                        "--list",
                    ],
                    stderr=subprocess.DEVNULL,
                ).decode("ascii")

                for branch_line in branches_lines.splitlines():
                    flag = branch_line[0]
                    branch_name = branch_line[2:]

                    if flag == "*":
                        self._git_branch = branch_name
                        break
            except subprocess.CalledProcessError:
                self._git_branch = "unknown"

        return self._git_branch

    @property
    def git_tag(self) -> str:
        if self._git_tag is None:
            repo_dir = str(self.repo_dir)
            try:
                tags_lines = subprocess.check_output(
                    [
                        "git",
                        "-C",
                        repo_dir,
                        "tag",
                        "--list",
                        "--sort=creatordate",
                        "--format=%(objectname) %(refname:strip=2)",
                    ],
                    stderr=subprocess.DEVNULL,
                ).decode("ascii")

                for tag_line in tags_lines.splitlines():
                    tag_line = tag_line.strip()
                    if tag_line:
                        long_hash, tag_name = tag_line.split(" ", 1)
                        if long_hash == self.git_hash:
                            self._git_tag = tag_name
                            break
            except subprocess.CalledProcessError:
                self._git_tag = "unknown"

        return self._git_tag


def strip_default_port(url: datastructures.URL) -> datastructures.URL:
    """
    Returns a new URL instance with the default port removed
    for http (80) and https (443).
    """
    if (url.scheme == "http" and url.port == 80) or (
        url.scheme == "https" and url.port == 443
    ):
        # Build userinfo if present
        userinfo = ""
        if url.username:
            userinfo = url.username
            if url.password:
                userinfo += f":{url.password}"
            userinfo += "@"
        # Rebuild the URL without the port
        return datastructures.URL(
            f"{url.scheme}://"
            f"{userinfo}"
            f"{url.hostname}"
            f"{url.path or ''}"
            f"{f'?{url.query}' if url.query else ''}"
            f"{f'#{url.fragment}' if url.fragment else ''}"
        )
    return url


UNIX_EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.UTC)


def modified_at(stat_result: os.stat_result) -> datetime.datetime | None:
    """Return the modification time in 'stat_result', in UTC.

    'None' when a 'datetime' cannot hold it (outside years 1 to 9999):
    whoever writes the file can set any time, and a filesystem may store
    it as set.  Adding to the epoch, unlike 'fromtimestamp', fails only
    with 'OverflowError', and the same way on every platform.
    """
    try:
        return UNIX_EPOCH + datetime.timedelta(seconds=stat_result.st_mtime)
    except OverflowError:
        return None


# An upload is written to a hidden file in its target's directory, then
# renamed onto the target's name.
UPLOAD_PARTIAL_PREFIX = ".soliplex-upload-"

_UPLOAD_COPY_CHUNK_BYTES = 1024 * 1024


def is_hidden_upload_name(name: str) -> bool:
    """Is 'name' hidden in an uploads directory?

    Hidden files (a leading '.') cannot be uploaded, and are never listed,
    downloaded, or deleted through the API, nor shown to the agent's
    tools.  They include partial uploads ('UPLOAD_PARTIAL_PREFIX') and the
    Linux NFS client's '.nfsXXXX' files.
    """
    return name.startswith(".")


def store_upload(source: typing.BinaryIO, target: pathlib.Path):
    """Copy 'source' onto 'target', replacing any file or symlink there

    Blocking:  call from a worker thread.  'source' is copied in chunks
    from its start into a hidden file in 'target's directory (created if
    needed), which is then renamed onto 'target'.  On failure, the hidden
    file is removed and 'target' is left as it was;  if the removal fails
    too, it is logged, naming the hidden file left behind.

    Raises:

    - 'OSError' if the directory, the hidden file, or the rename fails.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.parent / f"{UPLOAD_PARTIAL_PREFIX}{uuid.uuid4().hex}"
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)

    try:
        with open(os.open(partial, flags, 0o600), "wb") as out:
            source.seek(0)
            shutil.copyfileobj(source, out, _UPLOAD_COPY_CHUNK_BYTES)
            out.flush()
            os.fsync(out.fileno())

        os.replace(partial, target)
    except BaseException:
        # Closed already:  on NFS, unlinking an open file leaves '.nfs*'.
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            logger.exception(loggers.UPLOADS_PARTIAL_NOT_REMOVED, partial)
        raise


#
# Upload staging
#
# An upload is first written into a staging directory on the same
# filesystem as its target, but outside every room / thread directory:
# no listing, download, agent tool or sandbox mount can see it there.
# The upload hooks check the staged file, and only then is it renamed
# into place.
#
UPLOAD_STAGING_DIRNAME = ".soliplex-staging"

# Staged files older than this are left over from a crash, and may go.
UPLOAD_STAGING_MAX_AGE_SECONDS = 60 * 60


@dataclasses.dataclass(frozen=True, kw_only=True)
class StagedUpload:
    """An upload written to the staging directory, not yet in place."""

    path: pathlib.Path
    size_bytes: int
    sha256: str


def upload_staging_dir(
    uploads_root: pathlib.Path,
    staging_path: pathlib.Path | None = None,
) -> pathlib.Path:
    """Return the staging directory for uploads below 'uploads_root'

    'staging_path', when configured, overrides the default:  a hidden
    directory at the top of 'uploads_root', beside the room / thread
    directories.
    """
    if staging_path is not None:
        return pathlib.Path(staging_path)

    return pathlib.Path(uploads_root) / UPLOAD_STAGING_DIRNAME


def discard_staged_upload(path: pathlib.Path):
    """Remove a staged (or partial) upload, logging any failure

    Never raises 'OSError':  a file left behind is logged, naming it, for
    the operator (or the orphan sweep) to remove.
    """
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.exception(loggers.UPLOADS_PARTIAL_NOT_REMOVED, path)


def stage_upload(
    source: typing.BinaryIO,
    staging_dir: pathlib.Path,
) -> StagedUpload:
    """Copy 'source' into a new file in 'staging_dir'

    Blocking:  call from a worker thread.  'source' is copied in chunks
    from its start into a new file, mode '0600', in 'staging_dir'
    (created, mode '0700', if needed), computing its size and SHA-256 as
    it goes.  On failure, the new file is removed.

    The digest identifies the file in logs and audit records, so that a
    rejected upload can be matched to a scanner's own logs:  it is not a
    security control.

    Raises:

    - 'OSError' if the directory or the file cannot be written.
    """
    staging_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    staged = staging_dir / uuid.uuid4().hex
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    digest = hashlib.sha256(usedforsecurity=False)
    size_bytes = 0

    try:
        with open(os.open(staged, flags, 0o600), "wb") as out:
            source.seek(0)

            while chunk := source.read(_UPLOAD_COPY_CHUNK_BYTES):
                digest.update(chunk)
                out.write(chunk)
                size_bytes += len(chunk)

            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        # Closed already:  on NFS, unlinking an open file leaves '.nfs*'.
        discard_staged_upload(staged)
        raise

    return StagedUpload(
        path=staged,
        size_bytes=size_bytes,
        sha256=digest.hexdigest(),
    )


def promote_upload(staged: StagedUpload, target: pathlib.Path):
    """Move a checked upload from staging onto 'target'

    Blocking:  call from a worker thread.  Replaces any file or symlink at
    'target', creating its directory if needed.

    Staging shares the target's filesystem, so this is one atomic rename.
    If the operator has linked the target's directory to another
    filesystem, the rename fails with 'EXDEV':  the staged file is then
    copied in through 'store_upload' (a hidden file in the target's
    directory, renamed onto 'target'), and removed from staging.  Only
    bytes the hooks have accepted are ever copied.

    Raises:

    - 'OSError' if the directory, the rename, or the fallback copy fails;
      the staged file is then left for the caller to discard.
    """
    target.parent.mkdir(parents=True, exist_ok=True)

    try:
        os.replace(staged.path, target)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise

        logger.warning(loggers.UPLOADS_PROMOTE_CROSS_DEVICE, target)

        with open(staged.path, "rb") as source:
            store_upload(source, target)

        discard_staged_upload(staged.path)


def _stale_entries(
    directory: pathlib.Path,
    max_age_seconds: float,
    now: float,
    prefix: str = "",
) -> list[pathlib.Path]:
    """Entries of 'directory' named with 'prefix', older than the max age

    A missing 'directory' has none;  entries which vanish meanwhile are
    skipped.
    """
    found = []

    try:
        entries = list(os.scandir(directory))
    except FileNotFoundError:
        return found

    for entry in entries:
        if not entry.name.startswith(prefix):
            continue

        try:
            stat_result = entry.stat(follow_symlinks=False)
        except FileNotFoundError:
            continue

        if now - stat_result.st_mtime >= max_age_seconds:
            found.append(pathlib.Path(entry.path))

    return found


def stale_staged_uploads(
    staging_dir: pathlib.Path,
    max_age_seconds: float = UPLOAD_STAGING_MAX_AGE_SECONDS,
    *,
    now: float | None = None,
) -> list[pathlib.Path]:
    """Staged uploads in 'staging_dir' older than 'max_age_seconds'

    Blocking:  call from a worker thread.  Only entries old enough that
    no upload can still be in flight are returned.
    """
    if now is None:
        now = time.time()

    return _stale_entries(staging_dir, max_age_seconds, now)


def stale_upload_partials(
    uploads_root: pathlib.Path,
    max_age_seconds: float = UPLOAD_STAGING_MAX_AGE_SECONDS,
    *,
    now: float | None = None,
) -> list[pathlib.Path]:
    """Partial uploads below 'uploads_root' older than 'max_age_seconds'

    Blocking:  call from a worker thread.  Looks for files named with
    'UPLOAD_PARTIAL_PREFIX' in each room / thread directory:  left behind
    by a crash, either from releases which wrote every upload that way,
    or from 'promote_upload's cross-device fallback, which still does.
    Hidden directories (the staging directory among them) and symlinks
    are not entered.
    """
    if now is None:
        now = time.time()

    found = []

    try:
        entries = list(os.scandir(uploads_root))
    except FileNotFoundError:
        return found

    for entry in entries:
        if is_hidden_upload_name(entry.name):
            continue

        if not entry.is_dir(follow_symlinks=False):
            continue

        found.extend(
            _stale_entries(
                pathlib.Path(entry.path),
                max_age_seconds,
                now,
                UPLOAD_PARTIAL_PREFIX,
            )
        )

    return found


def remove_stale_uploads(
    paths: typing.Iterable[pathlib.Path],
) -> tuple[list[pathlib.Path], list[pathlib.Path]]:
    """Remove each of 'paths'

    Blocking:  call from a worker thread.  Paths which vanish meanwhile
    are skipped;  those which cannot be removed are logged.

    Returns the paths removed, and those which could not be.
    """
    removed = []
    failed = []

    for path in paths:
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError:
            logger.exception(loggers.UPLOADS_PARTIAL_NOT_REMOVED, path)
            failed.append(path)
            continue

        removed.append(path)

    return removed, failed


def sweep_upload_staging(
    staging_dir: pathlib.Path,
    max_age_seconds: float = UPLOAD_STAGING_MAX_AGE_SECONDS,
    *,
    now: float | None = None,
) -> list[pathlib.Path]:
    """Remove staged uploads older than 'max_age_seconds'

    Blocking:  call from a worker thread.  Only entries old enough that
    no upload can still be in flight are touched, so this is safe while
    other workers are serving uploads.  A missing 'staging_dir' has
    nothing to sweep.  Entries which vanish meanwhile, or cannot be
    removed, are skipped (the latter logged).

    Returns the paths removed.
    """
    stale = stale_staged_uploads(staging_dir, max_age_seconds, now=now)
    removed, _ = remove_stale_uploads(stale)
    return removed


def sweep_upload_staging_dirs(
    staging_dirs: typing.Iterable[pathlib.Path],
    max_age_seconds: float = UPLOAD_STAGING_MAX_AGE_SECONDS,
):
    """Sweep each of 'staging_dirs' (see 'sweep_upload_staging')

    Blocking:  call from a worker thread.  Never raises 'OSError':  a
    directory which cannot be read is logged and skipped.
    """
    for staging_dir in dict.fromkeys(staging_dirs):
        try:
            removed = sweep_upload_staging(staging_dir, max_age_seconds)
        except OSError:
            logger.exception(loggers.UPLOADS_STAGING_SWEEP_FAILED, staging_dir)
            continue

        if removed:
            logger.info(
                loggers.UPLOADS_STAGING_SWEPT,
                len(removed),
                staging_dir,
            )


def upload_files(directory: pathlib.Path) -> dict[str, os.stat_result]:
    """Map each file in the uploads 'directory' to its stat.

    Symlinks are followed, as the download views follow them: the
    operator may link a shared file in.  A missing 'directory' has no
    files.  One stat decides each entry, so an entry which is not a
    regular file when stat'd, or cannot be stat'd, is left out, as are
    hidden files (see 'is_hidden_upload_name').
    """
    files = {}

    for file_or_sub in directory.glob("*"):
        if is_hidden_upload_name(file_or_sub.name):
            continue

        try:
            stat_result = file_or_sub.stat()
        except OSError:  # removed, a dangling or looping link, access denied
            continue

        if stat.S_ISREG(stat_result.st_mode):
            files[file_or_sub.name] = stat_result

    return files


@contextlib.contextmanager
def noop(*arg, **kw):
    yield


def logfire_span(span_name):
    def decorator(func):
        if asyncio.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args, **kwargs):
                start_span = getattr(logfire, "start_span", None)
                if start_span is None:  # true in tests
                    start_span = noop
                with start_span(span_name):
                    return await func(*args, **kwargs)

            return async_wrapper
        else:

            @functools.wraps(func)
            def sync_wrapper(*args, **kwargs):
                start_span = getattr(logfire, "start_span", None)
                if start_span is None:  # true in tests
                    start_span = noop  # pragma: no cover
                with start_span(span_name):
                    return func(*args, **kwargs)

            return sync_wrapper

    return decorator


def preprocess_markdown(text: str) -> str:
    """Remove repeated punctuation from markdown

    Avoids overflowing embedding context.
    """
    parsed = FOUR_OR_MORE_PERIODS.sub("...", text)
    parsed = TWO_OR_MORE_ELLIPSES.sub("…", parsed)
    return parsed


class SQLA_JSONSerializationError(TypeError):
    def __init__(self, obj):
        self.obj = obj
        super().__init__(f"Cannot serialize {obj} to JSON")


def sqla_json_defaults(obj):
    """Serialize known types to JSON-compatible form"""
    if isinstance(obj, datetime.datetime | datetime.date | datetime.time):
        return obj.isoformat()

    raise SQLA_JSONSerializationError(obj)


def serialize_sqla_json(sqla_json_data):
    return json.dumps(sqla_json_data, default=sqla_json_defaults)
