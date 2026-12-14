from __future__ import annotations

import os
import pathlib
import time
from unittest import mock

import pytest

from soliplex import installation
from soliplex import util
from soliplex.cli import main as cli_main
from soliplex.cli import uploads as cli_uploads
from soliplex.config import installation as config_installation

PREFIX = util.UPLOAD_PARTIAL_PREFIX
STAGING = util.UPLOAD_STAGING_DIRNAME
TWO_HOURS = 2 * 60 * 60


def _aged(path: pathlib.Path, age_seconds: float) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    then = time.time() - age_seconds
    os.utime(path, (then, then))
    return path


def _write_installation(temp_dir, **paths) -> pathlib.Path:
    lines = ["id: test-installation"]
    lines.extend(f"{key}: {value}" for key, value in paths.items())
    (temp_dir / "installation.yaml").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    return temp_dir


@pytest.fixture
def uploads(temp_dir):
    """Stale and fresh staged / partial uploads, and one stored upload"""
    rooms = temp_dir / "uploads" / "rooms"
    threads = temp_dir / "uploads" / "threads"
    stale = [
        _aged(rooms / STAGING / "staged", TWO_HOURS),
        _aged(rooms / "chat" / f"{PREFIX}aaaa", TWO_HOURS),
        _aged(threads / "thread-1" / f"{PREFIX}bbbb", TWO_HOURS),
    ]
    kept = [
        _aged(rooms / STAGING / "in-flight", 10),
        _aged(rooms / "chat" / f"{PREFIX}in-flight", 10),
        _aged(rooms / "chat" / "stored.txt", TWO_HOURS),
    ]
    _write_installation(
        temp_dir,
        rooms_upload_path="uploads/rooms",
        threads_upload_path="uploads/threads",
    )
    return stale, kept


def _invoke(cli_runner, installation_path, *args):
    return cli_runner.invoke(
        cli_main.the_cli,
        ["uploads", "sweep", str(installation_path), *args],
    )


def _load(installation_path) -> installation.Installation:
    i_config = config_installation.load_installation(
        installation_path / "installation.yaml"
    )
    return installation.Installation(i_config)


def test_stale_upload_files(temp_dir, uploads):
    stale, _ = uploads

    found = cli_uploads.stale_upload_files(_load(temp_dir), 60)

    assert sorted(found) == sorted(stale)


def test_stale_upload_files_w_shared_paths(temp_dir):
    # Rooms and threads share a root, and so a staging directory:  each
    # is scanned once.
    staged = _aged(temp_dir / "up" / STAGING / "staged", TWO_HOURS)
    partial = _aged(temp_dir / "up" / "chat" / f"{PREFIX}aaaa", TWO_HOURS)
    _write_installation(
        temp_dir,
        rooms_upload_path="up",
        threads_upload_path="up",
    )

    found = cli_uploads.stale_upload_files(_load(temp_dir), 60)

    assert found == [staged, partial]


def test_stale_upload_files_wo_upload_paths(temp_dir):
    _write_installation(temp_dir)

    assert cli_uploads.stale_upload_files(_load(temp_dir), 60) == []


def test_sweep_w_dry_run(cli_runner, temp_dir, uploads):
    stale, kept = uploads

    result = _invoke(cli_runner, temp_dir, "--dry-run")

    assert result.exit_code == 0, result.output
    assert "Would remove 3 file(s)" in result.output

    for path in stale + kept:
        assert path.exists()

    for path in stale:
        assert str(path) in result.output


def test_sweep(cli_runner, temp_dir, uploads):
    stale, kept = uploads

    result = _invoke(cli_runner, temp_dir)

    assert result.exit_code == 0, result.output
    assert "Removed 3 file(s)" in result.output

    for path in stale:
        assert not path.exists()
        assert str(path) in result.output

    for path in kept:
        assert path.exists()


def test_sweep_w_max_age(cli_runner, temp_dir, uploads):
    stale, kept = uploads

    result = _invoke(cli_runner, temp_dir, "--max-age", "3h")

    assert result.exit_code == 0, result.output
    assert "Removed 0 file(s)" in result.output

    for path in stale + kept:
        assert path.exists()


@pytest.mark.parametrize("w_max_age", ["59s", "0m"])
def test_sweep_w_max_age_too_short(cli_runner, temp_dir, uploads, w_max_age):
    stale, _ = uploads

    result = _invoke(cli_runner, temp_dir, "--max-age", w_max_age)

    assert result.exit_code == 2
    assert "at least 60s" in result.output

    for path in stale:
        assert path.exists()


def test_sweep_w_max_age_invalid(cli_runner, temp_dir, uploads):
    result = _invoke(cli_runner, temp_dir, "--max-age", "soon")

    assert result.exit_code == 2


def test_sweep_w_failures(cli_runner, temp_dir, uploads):
    stale, _ = uploads

    with mock.patch.object(
        util,
        "remove_stale_uploads",
        return_value=(stale[:1], stale[1:]),
    ) as remove:
        result = _invoke(cli_runner, temp_dir)

    assert result.exit_code == 1
    assert sorted(remove.call_args.args[0]) == sorted(stale)
    assert "Removed 1 file(s)" in result.output

    for path in stale[1:]:
        assert f"Could not remove: {path}" in result.output
