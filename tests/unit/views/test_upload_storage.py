"""'upload_storage.store_upload', driven for real

Real files under a temporary directory, real hooks:  only the logger and
the audit callables are mocks.
"""

import hashlib
import io
import os
import uuid
from unittest import mock

import _test_upload_hooks
import anyio
import fastapi
import pytest
from starlette import datastructures

from soliplex import loggers
from soliplex import upload_hooks
from soliplex import util
from soliplex.config import upload_hooks as config_upload_hooks
from soliplex.views import upload_storage

THE_USER_CLAIMS = {"email": "phreddy@example.com"}
ROOM_ID = "test-room"
THREAD_ID = str(uuid.uuid4())
FILENAME = "test_file.txt"
CONTENT = b"DEADBEEF"
FILE_FIELDS = {
    "sha256": hashlib.sha256(CONTENT).hexdigest(),
    "size_bytes": len(CONTENT),
}
STORE_FAILED = "test store failed"

ROOM = upload_hooks.UploadKind.ROOM
THREAD = upload_hooks.UploadKind.THREAD


class FakeInstallation:
    """Runs the real hook runners against 'hooks_config'"""

    def __init__(self, hooks_config=None, upload_staging_path=None):
        self.hooks_config = hooks_config
        self.upload_staging_path = upload_staging_path

    async def run_pre_store_upload_hooks(self, candidate):
        return await upload_hooks.run_pre_store_hooks(
            candidate,
            self.hooks_config,
            installation_config=None,
        )

    async def run_post_store_upload_hooks(self, candidate):
        return await upload_hooks.run_post_store_hooks(
            candidate,
            self.hooks_config,
            installation_config=None,
        )


def _hooks(*hooks, timeout=config_upload_hooks.DEFAULT_UPLOAD_HOOKS_TIMEOUT):
    return config_upload_hooks.UploadHooksConfig(
        timeout=timeout,
        hooks=list(hooks),
    )


def _hook(name, hook, **kwargs):
    return config_upload_hooks.UploadHookConfig(
        name=name,
        hook=hook,
        **kwargs,
    )


@pytest.fixture
def uploads_root(temp_dir):
    result = temp_dir / "uploads"
    result.mkdir()
    return result


@pytest.fixture
def audit():
    return upload_storage.UploadAudit(
        added=mock.Mock(),
        rejected=mock.Mock(),
        hook_failed=mock.Mock(),
    )


@pytest.fixture
def the_logger():
    return mock.create_autospec(loggers.LogWrapper)


def _target(uploads_root, kind):
    sub = ROOM_ID if kind == ROOM else THREAD_ID
    return uploads_root / sub / FILENAME


async def _store(
    uploads_root,
    the_installation,
    the_logger,
    audit,
    kind=ROOM,
):
    await upload_storage.store_upload(
        kind=kind,
        room_id=ROOM_ID,
        thread_id=THREAD_ID if kind == THREAD else None,
        upload_file=fastapi.UploadFile(
            file=io.BytesIO(CONTENT),
            filename=FILENAME,
            headers=datastructures.Headers({"Content-Type": "text/plain"}),
        ),
        filename=FILENAME,
        uploads_root=uploads_root,
        target=_target(uploads_root, kind),
        the_installation=the_installation,
        the_user_claims=THE_USER_CLAIMS,
        the_logger=the_logger,
        audit=audit,
        store_failed_message=STORE_FAILED,
    )


def _log_fields(kind):
    result = {"room_id": ROOM_ID, "upload_filename": FILENAME}

    if kind == THREAD:
        result["thread_id"] = THREAD_ID

    return result


def _assert_staging_empty(staging_dir):
    assert not staging_dir.exists() or os.listdir(staging_dir) == []


@pytest.mark.anyio
@pytest.mark.parametrize("w_existing", [False, True])
@pytest.mark.parametrize("w_staging_path", [False, True])
@pytest.mark.parametrize("kind", [ROOM, THREAD])
async def test_store_upload_stages_until_hooks_accept(
    temp_dir,
    uploads_root,
    the_logger,
    audit,
    kind,
    w_staging_path,
    w_existing,
):
    target = _target(uploads_root, kind)

    if w_existing:
        target.parent.mkdir()
        target.write_bytes(b"old content")

    if w_staging_path:
        staging_dir = temp_dir / "staging"
    else:
        staging_dir = uploads_root / util.UPLOAD_STAGING_DIRNAME

    seen = []

    async def checking_hook(candidate):
        # The guarantee:  while any 'pre_store' hook runs, nothing of the
        # upload is in its target directory, not even a hidden file.
        if target.parent.exists():
            in_target_dir = os.listdir(target.parent)
        else:
            in_target_dir = []

        exp_in_target_dir = [FILENAME] if w_existing else []
        assert in_target_dir == exp_in_target_dir

        if w_existing:
            assert target.read_bytes() == b"old content"

        assert candidate.path.parent == staging_dir
        assert candidate.path.read_bytes() == CONTENT
        seen.append(candidate)

    post_seen = []

    async def post_hook(candidate):
        post_seen.append(candidate)

    the_installation = FakeInstallation(
        _hooks(
            _hook("checking", checking_hook),
            _hook("post", post_hook, stage="post_store"),
        ),
        upload_staging_path=staging_dir if w_staging_path else None,
    )

    await _store(uploads_root, the_installation, the_logger, audit, kind)

    assert target.read_bytes() == CONTENT
    assert os.listdir(target.parent) == [FILENAME]
    _assert_staging_empty(staging_dir)

    (candidate,) = seen
    assert candidate.kind == kind
    assert candidate.room_id == ROOM_ID
    assert candidate.filename == FILENAME
    assert candidate.content_type == "text/plain"
    assert candidate.user_claims == THE_USER_CLAIMS
    assert candidate.sha256 == FILE_FIELDS["sha256"]
    assert candidate.size_bytes == FILE_FIELDS["size_bytes"]

    if kind == THREAD:
        assert str(candidate.thread_id) == THREAD_ID
    else:
        assert candidate.thread_id is None

    # 'post_store' hooks see the stored file.
    (stored,) = post_seen
    assert stored.path == target
    assert stored.sha256 == candidate.sha256

    audit.added.assert_called_once_with(FILENAME, **FILE_FIELDS)
    audit.rejected.assert_not_called()
    audit.hook_failed.assert_not_called()


@pytest.mark.anyio
async def test_store_upload_wo_hooks(uploads_root, the_logger, audit):
    await _store(uploads_root, FakeInstallation(), the_logger, audit)

    assert _target(uploads_root, ROOM).read_bytes() == CONTENT
    audit.added.assert_called_once_with(FILENAME, **FILE_FIELDS)


@pytest.mark.anyio
@pytest.mark.parametrize("w_existing", [False, True])
@pytest.mark.parametrize("kind", [ROOM, THREAD])
async def test_store_upload_rejected(
    uploads_root,
    the_logger,
    audit,
    kind,
    w_existing,
):
    target = _target(uploads_root, kind)

    if w_existing:
        target.parent.mkdir()
        target.write_bytes(b"old content")

    the_installation = FakeInstallation(
        _hooks(_hook("reject", _test_upload_hooks.reject_hook)),
    )

    with pytest.raises(fastapi.HTTPException) as exc_info:
        await _store(uploads_root, the_installation, the_logger, audit, kind)

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == "Rejected for testing"

    if w_existing:
        assert target.read_bytes() == b"old content"
    else:
        assert not target.parent.exists()

    _assert_staging_empty(uploads_root / util.UPLOAD_STAGING_DIRNAME)

    the_logger.warning.assert_called_once_with(
        loggers.UPLOADS_HOOK_REJECTED,
        hook="reject",
        reason="test rejection",
        **_log_fields(kind),
        **FILE_FIELDS,
    )
    audit.rejected.assert_called_once_with(
        FILENAME,
        hook="reject",
        reason="test rejection",
        **FILE_FIELDS,
    )
    audit.added.assert_not_called()


@pytest.mark.anyio
async def test_store_upload_hook_failed(uploads_root, the_logger, audit):
    the_installation = FakeInstallation(
        _hooks(_hook("raising", _test_upload_hooks.raising_hook)),
    )

    with pytest.raises(fastapi.HTTPException) as exc_info:
        await _store(uploads_root, the_installation, the_logger, audit)

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == upload_storage.HOOK_FAILED_DETAIL
    assert exc_info.value.headers == {
        "Retry-After": str(upload_storage.HOOK_FAILURE_RETRY_AFTER_SECONDS),
    }
    assert not _target(uploads_root, ROOM).parent.exists()
    _assert_staging_empty(uploads_root / util.UPLOAD_STAGING_DIRNAME)

    the_logger.exception.assert_called_once_with(
        loggers.UPLOADS_HOOK_FAILED,
        hook="raising",
        error="ScannerDown()",
        timed_out=False,
        **_log_fields(ROOM),
        **FILE_FIELDS,
    )
    audit.hook_failed.assert_called_once_with(
        FILENAME,
        hook="raising",
        error="ScannerDown()",
        timed_out=False,
        allowed=False,
        **FILE_FIELDS,
    )
    audit.added.assert_not_called()


@pytest.mark.anyio
async def test_store_upload_hooks_deadline_exceeded(
    uploads_root,
    the_logger,
    audit,
):
    the_installation = FakeInstallation(
        _hooks(
            _hook(
                "slow",
                _test_upload_hooks.slow_hook,
                on_error="allow",  # does not save it
            ),
            timeout=0.01,
        ),
    )

    with pytest.raises(fastapi.HTTPException) as exc_info:
        await _store(uploads_root, the_installation, the_logger, audit)

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == upload_storage.HOOKS_DEADLINE_DETAIL
    assert "Retry-After" in exc_info.value.headers
    assert not _target(uploads_root, ROOM).parent.exists()
    _assert_staging_empty(uploads_root / util.UPLOAD_STAGING_DIRNAME)

    the_logger.exception.assert_called_once_with(
        loggers.UPLOADS_HOOKS_DEADLINE_EXCEEDED,
        hook="slow",
        timeout=0.01,
        **_log_fields(ROOM),
        **FILE_FIELDS,
    )
    ((args, kwargs),) = audit.hook_failed.call_args_list
    assert args == (FILENAME,)
    error = kwargs.pop("error")
    assert "0.01s timeout" in error
    assert kwargs == {
        "hook": "slow",
        "timed_out": True,
        "allowed": False,
        **FILE_FIELDS,
    }
    audit.added.assert_not_called()


@pytest.mark.anyio
async def test_store_upload_hook_failure_allowed(
    uploads_root,
    the_logger,
    audit,
):
    the_installation = FakeInstallation(
        _hooks(
            _hook(
                "raising",
                _test_upload_hooks.raising_hook,
                on_error="allow",
            ),
        ),
    )

    await _store(uploads_root, the_installation, the_logger, audit)

    assert _target(uploads_root, ROOM).read_bytes() == CONTENT
    the_logger.warning.assert_called_once_with(
        loggers.UPLOADS_HOOK_FAILURE_ALLOWED,
        hook="raising",
        error="ScannerDown()",
        timed_out=False,
        **_log_fields(ROOM),
        **FILE_FIELDS,
    )
    audit.hook_failed.assert_called_once_with(
        FILENAME,
        hook="raising",
        error="ScannerDown()",
        timed_out=False,
        allowed=True,
        **FILE_FIELDS,
    )
    audit.added.assert_called_once_with(FILENAME, **FILE_FIELDS)


@pytest.mark.anyio
async def test_store_upload_post_store_failure(
    uploads_root,
    the_logger,
    audit,
):
    the_installation = FakeInstallation(
        _hooks(
            _hook(
                "raising",
                _test_upload_hooks.raising_hook,
                stage="post_store",
            ),
        ),
    )

    await _store(uploads_root, the_installation, the_logger, audit, THREAD)

    assert _target(uploads_root, THREAD).read_bytes() == CONTENT
    the_logger.warning.assert_called_once_with(
        loggers.UPLOADS_POST_STORE_HOOK_FAILED,
        hook="raising",
        error="ScannerDown()",
        timed_out=False,
        **_log_fields(THREAD),
        **FILE_FIELDS,
    )
    audit.added.assert_called_once_with(FILENAME, **FILE_FIELDS)


@pytest.mark.anyio
async def test_store_upload_w_stage_failure(uploads_root, the_logger, audit):
    with (
        mock.patch.object(
            util,
            "stage_upload",
            side_effect=OSError("No space left on device"),
        ),
        pytest.raises(fastapi.HTTPException) as exc_info,
    ):
        await _store(uploads_root, FakeInstallation(), the_logger, audit)

    assert exc_info.value.status_code == 500
    assert exc_info.value.detail == f"{STORE_FAILED}: {FILENAME}"
    the_logger.exception.assert_called_once_with(
        STORE_FAILED,
        **_log_fields(ROOM),
    )
    audit.added.assert_not_called()


@pytest.mark.anyio
async def test_store_upload_w_promote_failure(
    uploads_root,
    the_logger,
    audit,
):
    with (
        mock.patch.object(
            util,
            "promote_upload",
            side_effect=OSError("Permission denied"),
        ),
        pytest.raises(fastapi.HTTPException) as exc_info,
    ):
        await _store(
            uploads_root,
            FakeInstallation(),
            the_logger,
            audit,
            THREAD,
        )

    assert exc_info.value.status_code == 500
    assert exc_info.value.detail == f"{STORE_FAILED}: {FILENAME}"
    _assert_staging_empty(uploads_root / util.UPLOAD_STAGING_DIRNAME)
    the_logger.exception.assert_called_once_with(
        STORE_FAILED,
        **_log_fields(THREAD),
    )
    audit.added.assert_not_called()


@pytest.mark.anyio
async def test_store_upload_cancelled_mid_hook(
    uploads_root,
    the_logger,
    audit,
):
    the_installation = FakeInstallation(
        _hooks(_hook("slow", _test_upload_hooks.slow_hook)),
    )

    with anyio.move_on_after(0.05) as scope:
        await _store(uploads_root, the_installation, the_logger, audit)

    assert scope.cancelled_caught
    assert not _target(uploads_root, ROOM).parent.exists()
    _assert_staging_empty(uploads_root / util.UPLOAD_STAGING_DIRNAME)
    audit.added.assert_not_called()


# --- Logfire spans ---------------------------------------------------------

UPLOAD_SPAN = "upload {upload_kind} {room_id}"
HOOK_SPAN = "upload hook {hook}"
LEVEL_WARN = 13
LEVEL_ERROR = 17


def _spans(capfire):
    return capfire.exporter.exported_spans_as_dict()


def _upload_span(spans):
    (span,) = [span for span in spans if span["name"] == UPLOAD_SPAN]
    return span


def _children(spans, parent):
    parent_id = parent["context"]["span_id"]
    return [
        span["name"]
        for span in spans
        if (span.get("parent") or {}).get("span_id") == parent_id
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("kind", [ROOM, THREAD])
async def test_store_upload_span_wraps_the_whole_upload(
    uploads_root,
    the_logger,
    audit,
    capfire,
    kind,
):
    the_installation = FakeInstallation(
        _hooks(
            _hook("accept", _test_upload_hooks.accept_hook),
            _hook("notify", _test_upload_hooks.none_hook, stage="post_store"),
        ),
    )

    await _store(uploads_root, the_installation, the_logger, audit, kind)

    spans = _spans(capfire)
    upload = _upload_span(spans)
    attributes = upload["attributes"]
    assert attributes["upload_kind"] == str(kind)
    assert attributes["room_id"] == ROOM_ID
    assert attributes["upload_filename"] == FILENAME
    assert attributes["outcome"] == "stored"
    assert attributes["sha256"] == FILE_FIELDS["sha256"]
    assert attributes["size_bytes"] == FILE_FIELDS["size_bytes"]
    assert "http_status" not in attributes

    if kind == THREAD:
        assert attributes["thread_id"] == THREAD_ID

    # Staging, both hooks, and the move into place, in order, inside it.
    assert _children(spans, upload) == [
        "upload stage",
        HOOK_SPAN,
        "upload promote",
        HOOK_SPAN,
    ]
    hooks = [span for span in spans if span["name"] == HOOK_SPAN]
    assert [span["attributes"]["hook"] for span in hooks] == [
        "accept",
        "notify",
    ]
    assert [span["attributes"]["stage"] for span in hooks] == [
        "pre_store",
        "post_store",
    ]
    assert [span["attributes"]["verdict"] for span in hooks] == [
        "accept",
        "accept",
    ]


@pytest.mark.anyio
async def test_store_upload_span_rejected_is_a_warning(
    uploads_root,
    the_logger,
    audit,
    capfire,
):
    the_installation = FakeInstallation(
        _hooks(_hook("reject", _test_upload_hooks.reject_hook)),
    )

    with pytest.raises(fastapi.HTTPException):
        await _store(uploads_root, the_installation, the_logger, audit)

    spans = _spans(capfire)
    upload = _upload_span(spans)
    attributes = upload["attributes"]
    assert attributes["outcome"] == "rejected"
    assert attributes["hook"] == "reject"
    assert attributes["reason"] == "test rejection"
    assert attributes["http_status"] == 422
    assert attributes["logfire.level_num"] == LEVEL_WARN
    assert "events" not in upload  # no exception recorded

    (hook,) = [span for span in spans if span["name"] == HOOK_SPAN]
    assert hook["attributes"]["verdict"] == "reject"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "hook, hooks_timeout, outcome",
    [
        (_test_upload_hooks.raising_hook, 10, "hook_failed"),
        (_test_upload_hooks.slow_hook, 0.01, "deadline_exceeded"),
    ],
)
async def test_store_upload_span_hook_failure_is_an_error(
    uploads_root,
    the_logger,
    audit,
    capfire,
    hook,
    hooks_timeout,
    outcome,
):
    the_installation = FakeInstallation(
        _hooks(_hook("failing", hook), timeout=hooks_timeout),
    )

    with pytest.raises(fastapi.HTTPException):
        await _store(uploads_root, the_installation, the_logger, audit)

    upload = _upload_span(_spans(capfire))
    attributes = upload["attributes"]
    assert attributes["outcome"] == outcome
    assert attributes["hook"] == "failing"
    assert attributes["http_status"] == 503
    assert attributes["logfire.level_num"] == LEVEL_ERROR
    [event] = upload["events"]
    assert event["name"] == "exception"


@pytest.mark.anyio
@pytest.mark.parametrize("failing", ["stage_upload", "promote_upload"])
async def test_store_upload_span_store_failure_is_an_error(
    uploads_root,
    the_logger,
    audit,
    capfire,
    failing,
):
    with (
        mock.patch.object(util, failing, side_effect=OSError("disk full")),
        pytest.raises(fastapi.HTTPException),
    ):
        await _store(uploads_root, FakeInstallation(), the_logger, audit)

    attributes = _upload_span(_spans(capfire))["attributes"]
    assert attributes["outcome"] == "store_failed"
    assert attributes["http_status"] == 500
    assert attributes["logfire.level_num"] == LEVEL_ERROR
