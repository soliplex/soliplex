"""Store an uploaded file, through the installation's upload hooks

Shared by the room and thread upload views, so the two cannot drift
apart.  The file is staged outside every room / thread directory, the
'pre_store' hooks check it there, and only then is it moved into place:
no byte of an upload is in a room or thread directory until every
'pre_store' hook has accepted it.

Each upload is one Logfire span, 'upload {upload_kind} {room_id}', with a
child span for staging, for each hook ('soliplex.upload_hooks'), and for
the move into place:  inside the request's span when FastAPI is
instrumented, so a hook's own spans (a scanner's, say) nest under it too.
"""

import dataclasses
import pathlib
import typing

import anyio
import fastapi
import logfire

from soliplex import authn
from soliplex import installation
from soliplex import loggers
from soliplex import upload_hooks
from soliplex import util

# Seconds a client is asked to wait before retrying an upload which could
# not be checked (a failing scanner, or one which took too long).
HOOK_FAILURE_RETRY_AFTER_SECONDS = 60

HOOK_FAILED_DETAIL = "Upload could not be checked: try again later"
HOOKS_DEADLINE_DETAIL = "Upload check took too long: try again later"


@dataclasses.dataclass(frozen=True, kw_only=True)
class UploadAudit:
    """The audit records for one upload, bound to its room / thread

    Each callable takes the upload's filename first, then keywords:  see
    'loggers.RoomUploadAuditLog' / 'loggers.ThreadUploadAuditLog'.
    """

    added: typing.Callable[..., None]
    rejected: typing.Callable[..., None]
    hook_failed: typing.Callable[..., None]


def _retry_later(detail: str) -> fastapi.HTTPException:
    return fastapi.HTTPException(
        status_code=503,
        detail=detail,
        headers={"Retry-After": str(HOOK_FAILURE_RETRY_AFTER_SECONDS)},
    )


def _store_failed(
    the_logger: loggers.LogWrapper,
    message: str,
    filename: str,
    log_fields: dict[str, typing.Any],
) -> fastapi.HTTPException:
    the_logger.exception(message, **log_fields)
    return fastapi.HTTPException(
        status_code=500,
        detail=f"{message}: {filename}",
    )


async def _discard(staged: util.StagedUpload):
    # Shielded:  a cancelled request still removes its staged file.
    with anyio.CancelScope(shield=True):
        await anyio.to_thread.run_sync(
            util.discard_staged_upload,
            staged.path,
        )


async def store_upload(
    *,
    kind: upload_hooks.UploadKind,
    room_id: str,
    thread_id: str | None,
    upload_file: fastapi.UploadFile,
    filename: str,
    uploads_root: pathlib.Path,
    target: pathlib.Path,
    the_installation: installation.Installation,
    the_user_claims: authn.UserClaims,
    the_logger: loggers.LogWrapper,
    audit: UploadAudit,
    store_failed_message: str,
):
    """Stage 'upload_file', run the hooks on it, and move it onto 'target'

    'filename' is the (stripped) name being stored;  'uploads_root' the
    configured upload directory 'target' lives under.

    Raises 'fastapi.HTTPException':

    - with a hook's 'status_code' (422 by default) and 'public_detail' if
      a 'pre_store' hook rejects the upload;
    - 503, with 'Retry-After', if a hook fails and its 'on_error' rejects
      the upload, or the hooks together exceed their overall timeout;
    - 500 if the upload cannot be written.

    In every case nothing is stored, and the staged file is removed.

    All of it, the 'post_store' hooks included, runs in one span, whose
    'outcome' attribute says how it ended.  A refusal the client caused
    (4xx) leaves the span at 'warn';  a server-side failure (5xx) records
    the exception, as any error.
    """
    with logfire.span(
        "upload {upload_kind} {room_id}",
        upload_kind=str(kind),
        room_id=room_id,
        thread_id=thread_id,
        upload_filename=filename,
    ) as span:
        try:
            await _store_upload(
                span,
                kind=kind,
                room_id=room_id,
                thread_id=thread_id,
                upload_file=upload_file,
                filename=filename,
                uploads_root=uploads_root,
                target=target,
                the_installation=the_installation,
                the_user_claims=the_user_claims,
                the_logger=the_logger,
                audit=audit,
                store_failed_message=store_failed_message,
            )
        except fastapi.HTTPException as exc:
            span.set_attribute("http_status", exc.status_code)

            if exc.status_code >= 500:
                raise

            # Raised outside the span:  inside, it would be recorded as
            # an error, which a rejected upload is not.
            span.set_level("warn")
            refusal = exc
        else:
            span.set_attribute("outcome", "stored")
            return

    raise refusal


async def _store_upload(
    span,
    *,
    kind: upload_hooks.UploadKind,
    room_id: str,
    thread_id: str | None,
    upload_file: fastapi.UploadFile,
    filename: str,
    uploads_root: pathlib.Path,
    target: pathlib.Path,
    the_installation: installation.Installation,
    the_user_claims: authn.UserClaims,
    the_logger: loggers.LogWrapper,
    audit: UploadAudit,
    store_failed_message: str,
):
    # NB: 'filename' is a reserved LogRecord attribute:  passing it as a
    # field raises 'KeyError' from inside the logging call.
    log_fields = {"room_id": room_id, "upload_filename": filename}

    if thread_id is not None:
        log_fields["thread_id"] = thread_id

    staging_dir = util.upload_staging_dir(
        uploads_root,
        the_installation.upload_staging_path,
    )

    try:
        with logfire.span("upload stage"):
            staged = await anyio.to_thread.run_sync(
                util.stage_upload,
                upload_file.file,
                staging_dir,
            )
    except OSError:
        span.set_attribute("outcome", "store_failed")
        raise _store_failed(
            the_logger,
            store_failed_message,
            filename,
            log_fields,
        ) from None

    file_fields = {"sha256": staged.sha256, "size_bytes": staged.size_bytes}
    span.set_attributes(file_fields)

    try:
        candidate = upload_hooks.UploadCandidate(
            kind=kind,
            room_id=room_id,
            thread_id=thread_id,
            filename=filename,
            content_type=upload_file.content_type,
            path=staged.path,
            user_claims=the_user_claims,
            **file_fields,
        )

        try:
            allowed = await the_installation.run_pre_store_upload_hooks(
                candidate,
            )

        except upload_hooks.UploadRejected as exc:
            span.set_attributes(
                {
                    "outcome": "rejected",
                    "hook": exc.hook,
                    "reason": exc.verdict.reason,
                }
            )
            the_logger.warning(
                loggers.UPLOADS_HOOK_REJECTED,
                hook=exc.hook,
                reason=exc.verdict.reason,
                **log_fields,
                **file_fields,
            )
            audit.rejected(
                filename,
                hook=exc.hook,
                reason=exc.verdict.reason,
                **file_fields,
            )
            raise fastapi.HTTPException(
                status_code=exc.verdict.status_code,
                detail=exc.verdict.public_detail,
            ) from None

        except upload_hooks.UploadHookFailed as exc:
            failure = exc.failure
            span.set_attributes(
                {"outcome": "hook_failed", "hook": failure.hook},
            )
            the_logger.exception(
                loggers.UPLOADS_HOOK_FAILED,
                hook=failure.hook,
                error=failure.error,
                timed_out=failure.timed_out,
                **log_fields,
                **file_fields,
            )
            audit.hook_failed(
                filename,
                hook=failure.hook,
                error=failure.error,
                timed_out=failure.timed_out,
                allowed=False,
                **file_fields,
            )
            raise _retry_later(HOOK_FAILED_DETAIL) from None

        except upload_hooks.UploadHooksDeadlineExceeded as exc:
            span.set_attributes(
                {"outcome": "deadline_exceeded", "hook": exc.hook},
            )
            the_logger.exception(
                loggers.UPLOADS_HOOKS_DEADLINE_EXCEEDED,
                hook=exc.hook,
                timeout=exc.timeout,
                **log_fields,
                **file_fields,
            )
            audit.hook_failed(
                filename,
                hook=exc.hook,
                error=str(exc),
                timed_out=True,
                allowed=False,
                **file_fields,
            )
            raise _retry_later(HOOKS_DEADLINE_DETAIL) from None

        for failure in allowed:
            the_logger.warning(
                loggers.UPLOADS_HOOK_FAILURE_ALLOWED,
                hook=failure.hook,
                error=failure.error,
                timed_out=failure.timed_out,
                **log_fields,
                **file_fields,
            )
            audit.hook_failed(
                filename,
                hook=failure.hook,
                error=failure.error,
                timed_out=failure.timed_out,
                allowed=True,
                **file_fields,
            )

        try:
            with logfire.span("upload promote"):
                await anyio.to_thread.run_sync(
                    util.promote_upload,
                    staged,
                    target,
                )
        except OSError:
            span.set_attribute("outcome", "store_failed")
            raise _store_failed(
                the_logger,
                store_failed_message,
                filename,
                log_fields,
            ) from None

    finally:
        # Gone already once promoted:  'missing_ok'.
        await _discard(staged)

    audit.added(filename, **file_fields)

    stored = candidate.model_copy(update={"path": target})
    failures = await the_installation.run_post_store_upload_hooks(stored)

    for failure in failures:
        the_logger.warning(
            loggers.UPLOADS_POST_STORE_HOOK_FAILED,
            hook=failure.hook,
            error=failure.error,
            timed_out=failure.timed_out,
            **log_fields,
            **file_fields,
        )
