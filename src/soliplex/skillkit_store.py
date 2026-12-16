"""The store of published skillkit skill versions.

Each version lives in '<root>/<name>/<version>/', written once by 'add'.
"""

from __future__ import annotations

import asyncio
import collections.abc
import dataclasses
import hashlib
import io
import os
import pathlib
import shutil
import stat
import tempfile
import zipfile
import zlib

from soliplex.skillkit import bundle
from soliplex.skillkit import limits
from soliplex.skillkit import runner

Claim = collections.abc.Callable[[str, bool], collections.abc.Awaitable[None]]


class VersionExists(ValueError):
    def __init__(self, name: str, version: str):
        self.name = name
        self.version = version
        super().__init__(f"{name} {version} is already published")


@dataclasses.dataclass(frozen=True)
class Published:
    name: str
    version: str
    sha256: str


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def versions(root: pathlib.Path, name: str) -> list[str]:
    """Return the published versions of 'name', oldest first."""
    try:
        entries = list((root / name).iterdir())
    except FileNotFoundError:
        return []
    found = [
        entry.name
        for entry in entries
        if bundle.VERSION_PATTERN.fullmatch(entry.name)
    ]
    return sorted(found, key=_version_key)


def bundle_path(root: pathlib.Path, name: str, version: str) -> pathlib.Path:
    return root / name / version


async def add(root: pathlib.Path, data: bytes, claim: Claim) -> Published:
    """Check the zip 'data' and move it into the store as a new version.

    'claim(name, has_versions)' raises when the uploader may not publish
    the name.  An existing version raises 'VersionExists'.
    """
    root.mkdir(parents=True, exist_ok=True)
    unpacked = pathlib.Path(tempfile.mkdtemp(prefix=".upload-", dir=root))
    try:
        skill = await asyncio.to_thread(_unpack, data, unpacked)
        await runner.check_bundle(skill)
        await claim(skill.name, bool(versions(root, skill.name)))
        target = bundle_path(root, skill.name, skill.version)
        target.parent.mkdir(exist_ok=True)
        try:
            os.rename(unpacked, target)
        except OSError:
            if target.exists():
                raise VersionExists(skill.name, skill.version) from None
            raise
    finally:
        await asyncio.to_thread(shutil.rmtree, unpacked, ignore_errors=True)
    return Published(
        name=skill.name,
        version=skill.version,
        sha256=hashlib.sha256(data).hexdigest(),
    )


_ARCHIVE = "archive"


class InvalidArchive(bundle.BundleError):
    def __init__(self, subject: str, reason: str):
        super().__init__([f"{subject}: {reason}"])


def _unpack(data: bytes, target: pathlib.Path) -> bundle.Bundle:
    _extract(data, target)
    return bundle.load_bundle(target)


def _extract(data: bytes, target: pathlib.Path) -> None:
    """Unpack the zip 'data' into the empty directory 'target'."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            _extract_entries(archive, target)
    except (zipfile.BadZipFile, zlib.error, EOFError):
        raise InvalidArchive(_ARCHIVE, "not a zip file") from None


def _extract_entries(archive: zipfile.ZipFile, target: pathlib.Path) -> None:
    files = 0
    unpacked = 0
    for info in archive.infolist():
        name = info.filename
        parts = name.split("/")
        # 'filename' has '\\' turned into '/' on Windows.
        if "\\" in info.orig_filename:
            raise InvalidArchive(info.orig_filename, "absolute path or '..'")
        if (
            name.startswith("/")
            or any(":" in part for part in parts)
            or ".." in parts
        ):
            raise InvalidArchive(name, "absolute path or '..'")
        if stat.S_ISLNK(info.external_attr >> 16):
            raise InvalidArchive(name, "symbolic link")
        # Directories are created for the files they hold.
        if info.is_dir():
            continue
        files += 1
        if files > limits.MAX_ARCHIVE_FILES:
            raise InvalidArchive(
                _ARCHIVE, f"more than {limits.MAX_ARCHIVE_FILES} files"
            )
        path = target.joinpath(*parts)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            output = path.open("xb")
        except (FileExistsError, NotADirectoryError, IsADirectoryError):
            raise InvalidArchive(
                name, "duplicate or conflicting entry"
            ) from None
        with output:
            try:
                source = archive.open(info)
            except (RuntimeError, NotImplementedError):
                raise InvalidArchive(
                    name, "encrypted or compressed with an unsupported method"
                ) from None
            with source:
                while chunk := source.read(64 * limits.KiB):
                    unpacked += len(chunk)
                    if unpacked > limits.MAX_UNPACKED_BYTES:
                        raise InvalidArchive(
                            _ARCHIVE,
                            f"more than {limits.MAX_UNPACKED_BYTES} bytes "
                            "unpacked",
                        )
                    output.write(chunk)
