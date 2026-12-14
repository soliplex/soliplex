import pathlib
import uuid

import _test_upload_hooks
import pydantic
import pytest

from soliplex import upload_hooks
from soliplex.config import upload_hooks as config_upload_hooks

THE_USER_CLAIMS = {"email": "phreddy@example.com"}
SHA256 = "ab" * 32
THREAD_ID = uuid.uuid4()
I_CONFIG = object()  # stands in for the installation config

ROOM = upload_hooks.UploadKind.ROOM
THREAD = upload_hooks.UploadKind.THREAD


def _candidate(kind=ROOM, **kwargs):
    defaults = {
        "kind": kind,
        "room_id": "test-room",
        "thread_id": THREAD_ID if kind == THREAD else None,
        "filename": "test.txt",
        "content_type": "text/plain",
        "path": pathlib.Path("/staging/abc"),
        "size_bytes": 8,
        "sha256": SHA256,
        "user_claims": THE_USER_CLAIMS,
    }
    defaults.update(kwargs)
    return upload_hooks.UploadCandidate(**defaults)


def _hook(name, hook, **kwargs):
    return config_upload_hooks.UploadHookConfig(
        name=name,
        hook=hook,
        **kwargs,
    )


def _hooks(*hooks, timeout=config_upload_hooks.DEFAULT_UPLOAD_HOOKS_TIMEOUT):
    return config_upload_hooks.UploadHooksConfig(
        timeout=timeout,
        hooks=list(hooks),
    )


# --- UploadCandidate -----------------------------------------------------


@pytest.mark.parametrize("kind", [ROOM, THREAD])
def test_uploadcandidate_ctor(kind):
    found = _candidate(kind)

    assert found.kind == kind
    assert found.size_bytes == 8


@pytest.mark.parametrize(
    "kind, thread_id",
    [
        (THREAD, None),
        (ROOM, THREAD_ID),
    ],
)
def test_uploadcandidate_thread_id_must_match_kind(kind, thread_id):
    with pytest.raises(pydantic.ValidationError, match="does not match"):
        _candidate(kind, thread_id=thread_id)


def test_uploadcandidate_thread_id_must_be_uuid4():
    with pytest.raises(pydantic.ValidationError):
        _candidate(THREAD, thread_id="not-a-uuid")


def test_uploadcandidate_size_bytes_non_negative():
    with pytest.raises(pydantic.ValidationError):
        _candidate(size_bytes=-1)


def test_uploadcandidate_is_frozen():
    found = _candidate()

    with pytest.raises(pydantic.ValidationError):
        found.filename = "other.txt"


# --- UploadVerdict -------------------------------------------------------


def test_uploadverdict_accept():
    found = upload_hooks.UploadVerdict.accept()

    assert found.verdict == "accept"
    assert not found.rejected
    assert found.reason is None
    assert found.public_detail is None
    assert found.status_code is None


def test_uploadverdict_reject_defaults():
    found = upload_hooks.UploadVerdict.reject("EICAR")

    assert found.verdict == "reject"
    assert found.rejected
    assert found.reason == "EICAR"
    assert found.public_detail == upload_hooks.DEFAULT_REJECT_DETAIL
    assert found.status_code == upload_hooks.DEFAULT_REJECT_STATUS_CODE


def test_uploadverdict_reject_explicit():
    found = upload_hooks.UploadVerdict.reject(
        "type",
        public_detail="Only PDFs",
        status_code=415,
    )

    assert found.public_detail == "Only PDFs"
    assert found.status_code == 415


def test_uploadverdict_ctor_reject_fills_defaults():
    found = upload_hooks.UploadVerdict(verdict="reject", reason="EICAR")

    assert found.public_detail == upload_hooks.DEFAULT_REJECT_DETAIL
    assert found.status_code == upload_hooks.DEFAULT_REJECT_STATUS_CODE


@pytest.mark.parametrize(
    "w_kwargs, match",
    [
        ({"verdict": "reject"}, "requires 'reason'"),
        ({"verdict": "reject", "reason": ""}, "requires 'reason'"),
        (
            {"verdict": "reject", "reason": "x", "public_detail": None},
            "requires 'public_detail'",
        ),
        (
            {"verdict": "reject", "reason": "x", "status_code": None},
            "requires 'status_code'",
        ),
        ({"verdict": "accept", "reason": "x"}, "takes no 'reason'"),
        (
            {"verdict": "accept", "public_detail": "x"},
            "takes no 'public_detail'",
        ),
        ({"verdict": "accept", "status_code": 422}, "takes no 'status_code'"),
        ({"verdict": "reject", "reason": "x", "status_code": 200}, "400"),
        ({"verdict": "reject", "reason": "x", "status_code": 503}, "499"),
        ({"verdict": "maybe"}, "verdict"),
    ],
)
def test_uploadverdict_invalid(w_kwargs, match):
    with pytest.raises(pydantic.ValidationError, match=match):
        upload_hooks.UploadVerdict(**w_kwargs)


def test_uploadverdict_is_frozen():
    found = upload_hooks.UploadVerdict.accept()

    with pytest.raises(pydantic.ValidationError):
        found.verdict = "reject"


# --- run_pre_store_hooks -------------------------------------------------


@pytest.mark.anyio
async def test_run_pre_store_hooks_wo_config():
    found = await upload_hooks.run_pre_store_hooks(
        _candidate(),
        None,
        installation_config=I_CONFIG,
    )

    assert found == []


@pytest.mark.anyio
@pytest.mark.parametrize("kind", [ROOM, THREAD])
async def test_run_pre_store_hooks_all_accept(kind):
    hooks_config = _hooks(
        _hook("accept", _test_upload_hooks.accept_hook),
        _hook("none", _test_upload_hooks.none_hook),
        _hook(
            "extra",
            _test_upload_hooks.w_extra_params_hook,
            extra_params={"token": "expected"},
        ),
        _hook("iconfig", _test_upload_hooks.w_iconfig_hook),
        # Not run:  wrong stage, or wrong kind.
        _hook("post", _test_upload_hooks.reject_hook, stage="post_store"),
        _hook(
            "other_kind",
            _test_upload_hooks.reject_hook,
            applies_to=(THREAD if kind == ROOM else ROOM,),
        ),
    )

    found = await upload_hooks.run_pre_store_hooks(
        _candidate(kind),
        hooks_config,
        installation_config=I_CONFIG,
    )

    assert found == []


@pytest.mark.anyio
async def test_run_pre_store_hooks_first_rejection_stops_chain():
    hooks_config = _hooks(
        _hook("accept", _test_upload_hooks.accept_hook),
        _hook("reject", _test_upload_hooks.reject_hook),
        # Would raise 'UploadHookFailed', were it run.
        _hook("raising", _test_upload_hooks.raising_hook),
    )

    with pytest.raises(upload_hooks.UploadRejected) as exc_info:
        await upload_hooks.run_pre_store_hooks(
            _candidate(),
            hooks_config,
            installation_config=I_CONFIG,
        )

    assert exc_info.value.hook == "reject"
    assert exc_info.value.verdict.reason == "test rejection"
    assert exc_info.value.verdict.public_detail == "Rejected for testing"
    assert "test rejection" in str(exc_info.value)


@pytest.mark.anyio
async def test_run_pre_store_hooks_w_extra_params_rejects_bad_token():
    hooks_config = _hooks(
        _hook(
            "extra",
            _test_upload_hooks.w_extra_params_hook,
            extra_params={"token": "wrong"},
        ),
    )

    with pytest.raises(upload_hooks.UploadRejected, match="bad token"):
        await upload_hooks.run_pre_store_hooks(
            _candidate(),
            hooks_config,
            installation_config=I_CONFIG,
        )


@pytest.mark.anyio
async def test_run_pre_store_hooks_passes_installation_config():
    hooks_config = _hooks(_hook("iconfig", _test_upload_hooks.w_iconfig_hook))

    with pytest.raises(upload_hooks.UploadRejected, match="no installation"):
        await upload_hooks.run_pre_store_hooks(
            _candidate(),
            hooks_config,
            installation_config=None,
        )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "w_hook, w_timeout, exp_timed_out, exp_error",
    [
        (_test_upload_hooks.raising_hook, None, False, "ScannerDown()"),
        (_test_upload_hooks.bad_return_hook, None, False, "returned dict"),
        (_test_upload_hooks.slow_hook, 0.01, True, "timed out after 0.01s"),
    ],
)
async def test_run_pre_store_hooks_failure_rejects(
    w_hook,
    w_timeout,
    exp_timed_out,
    exp_error,
):
    hooks_config = _hooks(_hook("failing", w_hook, timeout=w_timeout))

    with pytest.raises(upload_hooks.UploadHookFailed) as exc_info:
        await upload_hooks.run_pre_store_hooks(
            _candidate(),
            hooks_config,
            installation_config=I_CONFIG,
        )

    failure = exc_info.value.failure
    assert failure.hook == "failing"
    assert failure.timed_out is exp_timed_out
    assert failure.allowed is False
    assert exp_error in failure.error
    assert "'failing' failed" in str(exc_info.value)


@pytest.mark.anyio
async def test_run_pre_store_hooks_failure_allowed():
    hooks_config = _hooks(
        _hook(
            "raising",
            _test_upload_hooks.raising_hook,
            on_error="allow",
        ),
        _hook(
            "slow",
            _test_upload_hooks.slow_hook,
            timeout=0.01,
            on_error="allow",
        ),
        _hook("accept", _test_upload_hooks.accept_hook),
    )

    found = await upload_hooks.run_pre_store_hooks(
        _candidate(),
        hooks_config,
        installation_config=I_CONFIG,
    )

    assert found == [
        upload_hooks.UploadHookFailure(
            hook="raising",
            error="ScannerDown()",
            timed_out=False,
            allowed=True,
        ),
        upload_hooks.UploadHookFailure(
            hook="slow",
            error="timed out after 0.01s",
            timed_out=True,
            allowed=True,
        ),
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("w_on_error", ["reject", "allow"])
@pytest.mark.parametrize("w_hook_timeout", [None, 5.0])
async def test_run_pre_store_hooks_deadline_exceeded(
    w_on_error,
    w_hook_timeout,
):
    # The overall timeout wins over a longer (or no) per-hook timeout,
    # and over 'on_error: allow'.
    hooks_config = _hooks(
        _hook("accept", _test_upload_hooks.accept_hook),
        _hook(
            "slow",
            _test_upload_hooks.slow_hook,
            timeout=w_hook_timeout,
            on_error=w_on_error,
        ),
        timeout=0.01,
    )

    with pytest.raises(upload_hooks.UploadHooksDeadlineExceeded) as exc_info:
        await upload_hooks.run_pre_store_hooks(
            _candidate(),
            hooks_config,
            installation_config=I_CONFIG,
        )

    assert exc_info.value.hook == "slow"
    assert exc_info.value.timeout == 0.01
    assert "running: 'slow'" in str(exc_info.value)


# --- run_post_store_hooks ------------------------------------------------


@pytest.mark.anyio
async def test_run_post_store_hooks_wo_config():
    found = await upload_hooks.run_post_store_hooks(
        _candidate(),
        None,
        installation_config=I_CONFIG,
    )

    assert found == []


@pytest.mark.anyio
async def test_run_post_store_hooks():
    calls = []

    async def recording_hook(candidate):
        calls.append(candidate)

    hooks_config = _hooks(
        # A rejection after storing is ignored, and the chain continues.
        _hook("reject", _test_upload_hooks.reject_hook, stage="post_store"),
        _hook("raising", _test_upload_hooks.raising_hook, stage="post_store"),
        _hook(
            "slow",
            _test_upload_hooks.slow_hook,
            stage="post_store",
            timeout=0.01,
        ),
        _hook("recording", recording_hook, stage="post_store"),
        # Not run:  wrong stage.
        _hook("pre", _test_upload_hooks.raising_hook),
        timeout=0.001,  # does not apply to 'post_store' hooks
    )
    candidate = _candidate()

    found = await upload_hooks.run_post_store_hooks(
        candidate,
        hooks_config,
        installation_config=I_CONFIG,
    )

    assert [(failure.hook, failure.timed_out) for failure in found] == [
        ("raising", False),
        ("slow", True),
    ]
    assert calls == [candidate]
