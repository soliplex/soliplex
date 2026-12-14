from __future__ import annotations

import os
import pathlib
from unittest import mock

import _test_upload_hooks
import pytest

from soliplex import installation
from soliplex import util
from soliplex.cli.audit import uploads as audit_uploads
from soliplex.config import installation as config_installation
from soliplex.config import upload_hooks as config_upload_hooks


def _hook(name, **kwargs):
    return config_upload_hooks.UploadHookConfig(
        name=name,
        hook=_test_upload_hooks.accept_hook,
        **kwargs,
    )


def _the_installation(upload_hooks=None, **kwargs):
    i_config = config_installation.InstallationConfig(
        id="test",
        upload_hooks=upload_hooks,
        **kwargs,
    )
    return installation.Installation(i_config)


def test__nearest_existing(tmp_path):
    existing = tmp_path / "exists"
    existing.mkdir()

    assert audit_uploads._nearest_existing(existing) == existing
    assert audit_uploads._nearest_existing(existing / "a" / "b") == existing


def test__upload_hook_notes_wo_hooks():
    assert audit_uploads._upload_hook_notes(_the_installation()) == []


def test__upload_hook_notes():
    hooks_config = config_upload_hooks.UploadHooksConfig(
        hooks=[
            _hook("reject"),
            _hook("allow", on_error="allow"),
            # A failing 'post_store' hook never stops an upload anyway.
            _hook("post_allow", stage="post_store", on_error="allow"),
        ],
    )

    found = audit_uploads._upload_hook_notes(_the_installation(hooks_config))

    assert found == [{"hook": "allow", "stage": "pre_store"}]


def test__invalid_upload_hook_timeouts_wo_hooks():
    found = audit_uploads._invalid_upload_hook_timeouts(_the_installation())

    assert found == {}


@pytest.mark.parametrize(
    "w_hooks, exp_hooks",
    [
        ([_hook("none")], []),
        ([_hook("shorter", timeout=30)], []),
        ([_hook("equal", timeout=60)], []),
        ([_hook("longer", timeout=90)], ["longer"]),
        ([_hook("post", timeout=90, stage="post_store")], []),
    ],
)
def test__invalid_upload_hook_timeouts(w_hooks, exp_hooks):
    hooks_config = config_upload_hooks.UploadHooksConfig(
        timeout=60,
        hooks=w_hooks,
    )

    found = audit_uploads._invalid_upload_hook_timeouts(
        _the_installation(hooks_config),
    )

    if exp_hooks:
        assert found == {
            "upload_hook_timeouts": [
                {"hook": name, "timeout": 90, "overall_timeout": 60}
                for name in exp_hooks
            ],
        }
    else:
        assert found == {}


@pytest.mark.parametrize("w_rooms", [False, True])
@pytest.mark.parametrize("w_threads", [False, True])
def test__upload_staging_cross_device_same(tmp_path, w_rooms, w_threads):
    kwargs = {}

    if w_rooms:
        kwargs["rooms_upload_path"] = tmp_path / "rooms"

    if w_threads:
        (tmp_path / "threads").mkdir()
        kwargs["threads_upload_path"] = tmp_path / "threads"

    found = audit_uploads._upload_staging_cross_device(
        _the_installation(**kwargs),
    )

    assert found == {}


def test__upload_staging_cross_device_differs(tmp_path):
    rooms = tmp_path / "rooms"
    rooms.mkdir()
    staging = tmp_path / "staging"
    staging.mkdir()
    real_stat = os.stat

    def fake_stat(path, *args, **kwargs):
        result = real_stat(path, *args, **kwargs)

        if pathlib.Path(path) == staging:
            return mock.Mock(st_dev=result.st_dev + 1)

        return result

    the_installation = _the_installation(
        rooms_upload_path=rooms,
        upload_staging_path=staging,
    )

    with mock.patch.object(os, "stat", side_effect=fake_stat):
        found = audit_uploads._upload_staging_cross_device(the_installation)

    assert found == {
        "upload_staging_cross_device": [
            {"uploads_path": str(rooms), "staging_path": str(staging)},
        ],
    }


def test__upload_staging_cross_device_default_staging(tmp_path):
    rooms = tmp_path / "rooms"
    rooms.mkdir()
    exp_staging = rooms / util.UPLOAD_STAGING_DIRNAME
    the_installation = _the_installation(rooms_upload_path=rooms)

    with mock.patch.object(
        audit_uploads,
        "_nearest_existing",
        wraps=audit_uploads._nearest_existing,
    ) as nearest:
        audit_uploads._upload_staging_cross_device(the_installation)

    assert nearest.call_args_list == [mock.call(rooms), mock.call(exp_staging)]


@pytest.mark.parametrize(
    "w_hooks, w_paths, exp_kinds",
    [
        (None, {"rooms_upload_path": "r", "threads_upload_path": "t"}, []),
        # Only 'post_store' hooks:  nothing is checked before storing
        (
            [_hook("post", stage="post_store")],
            {"rooms_upload_path": "r", "threads_upload_path": "t"},
            [],
        ),
        (
            [_hook("both")],
            {"rooms_upload_path": "r", "threads_upload_path": "t"},
            [],
        ),
        (
            [_hook("rooms", applies_to=["room"])],
            {"rooms_upload_path": "r", "threads_upload_path": "t"},
            ["thread"],
        ),
        (
            [_hook("threads", applies_to=["thread"])],
            {"rooms_upload_path": "r", "threads_upload_path": "t"},
            ["room"],
        ),
        # No thread uploads configured:  nothing unchecked
        (
            [_hook("rooms", applies_to=["room"])],
            {"rooms_upload_path": "r"},
            [],
        ),
    ],
)
def test__unchecked_upload_kinds(w_hooks, w_paths, exp_kinds):
    hooks_config = (
        None
        if w_hooks is None
        else config_upload_hooks.UploadHooksConfig(hooks=w_hooks)
    )
    paths = {key: pathlib.Path(value) for key, value in w_paths.items()}
    the_installation = _the_installation(hooks_config, **paths)

    found = audit_uploads._unchecked_upload_kinds(the_installation)

    assert found == exp_kinds


@pytest.mark.parametrize(
    "w_staging, exp_upload_dirs",
    [
        (None, []),  # the default:  hidden, directly below each root
        ("elsewhere/staging", []),
        ("uploads/rooms", []),  # a root itself is no room's directory
        ("uploads/rooms/.staging", []),
        ("uploads/rooms/.staging/deeper", []),
        ("uploads/rooms/chat", ["uploads/rooms/chat"]),
        ("uploads/rooms/chat/deeper", ["uploads/rooms/chat"]),
        ("uploads/threads/thread-1", ["uploads/threads/thread-1"]),
    ],
)
def test__staging_inside_upload_dirs(tmp_path, w_staging, exp_upload_dirs):
    the_installation = _the_installation(
        rooms_upload_path=tmp_path / "uploads" / "rooms",
        threads_upload_path=tmp_path / "uploads" / "threads",
        upload_staging_path=(
            None if w_staging is None else tmp_path / w_staging
        ),
    )

    found = audit_uploads._staging_inside_upload_dirs(the_installation)

    assert [warning["upload_dir"] for warning in found] == [
        str(tmp_path / upload_dir) for upload_dir in exp_upload_dirs
    ]


def test__staging_inside_upload_dirs_w_shared_root(tmp_path):
    # Rooms and threads in one directory:  reported once.
    root = tmp_path / "uploads"
    the_installation = _the_installation(
        rooms_upload_path=root,
        threads_upload_path=root,
        upload_staging_path=root / "chat",
    )

    found = audit_uploads._staging_inside_upload_dirs(the_installation)

    assert found == [
        {
            "staging_path": str(root / "chat"),
            "upload_dir": str(root / "chat"),
        }
    ]


def test__staging_inside_upload_dirs_wo_upload_dirs(tmp_path):
    the_installation = _the_installation(
        upload_staging_path=tmp_path / "staging",
    )

    assert audit_uploads._staging_inside_upload_dirs(the_installation) == []
