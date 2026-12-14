import functools
import pathlib

import fastapi
import pydantic
from fastapi import responses

from soliplex import agui
from soliplex import authn
from soliplex import authz
from soliplex import installation
from soliplex import loggers
from soliplex import models
from soliplex import upload_hooks
from soliplex import views
from soliplex.views import agui as soliplex_views_agui
from soliplex.views import upload_storage
from soliplex.views import util as soliplex_views_util

router = fastapi.APIRouter(tags=["uploads"])

depend_the_installation = installation.depend_the_installation
depend_the_threads = agui.depend_the_threads
depend_the_room_authz = views.depend_the_room_authz_policy
depend_the_user_claims = views.depend_the_user_claims
depend_the_logger = views.depend_the_logger

ThreadUploadAuditLog = loggers.ThreadUploadAuditLog


def get_the_thread_upload_audit_log(
    the_user_claims: authn.UserClaims = depend_the_user_claims,
) -> ThreadUploadAuditLog:
    return ThreadUploadAuditLog(claims=the_user_claims)


depend_the_thread_upload_audit_log = fastapi.Depends(
    get_the_thread_upload_audit_log,
)


@soliplex_views_util.logfire_span(
    "GET /v1/uploads/{room_id}/thread/{thread_id}",
)
@router.get("/v1/uploads/{room_id}/thread/{thread_id}")
async def get_uploads_room_id_thread_thread_id(
    request: fastapi.Request,
    room_id: str,
    thread_id: pydantic.UUID4,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> models.ThreadUploads:
    """Return a list of files uploaded to the thread"""
    thread_id = str(thread_id)

    the_logger.debug(loggers.UPLOADS_GET_ROOM_THREAD)

    await soliplex_views_agui._check_thread_ownership(
        room_id=room_id,
        thread_id=thread_id,
        the_installation=the_installation,
        the_threads=the_threads,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )

    uploads_path = the_installation.threads_upload_path

    if uploads_path is None:
        raise fastapi.HTTPException(
            status_code=404,
            detail="Thread uploads not configured",
        )

    thread_dir = pathlib.Path(uploads_path) / thread_id
    files = soliplex_views_util.upload_files(thread_dir)

    return models.ThreadUploads(
        room_id=room_id,
        thread_id=thread_id,
        uploads=[
            models.FileUpload(
                filename=filename,
                url=str(  # The two URL types are not compatible
                    request.url_for(
                        # View function name, not the route path.
                        "get_uploads_room_id_thread_thread_id_filename",
                        room_id=room_id,
                        thread_id=thread_id,
                        filename=filename,
                    )
                ),
                modified_at=soliplex_views_util.modified_at(stat_result),
                size_bytes=stat_result.st_size,
            )
            for filename, stat_result in files.items()
        ],
    )


@soliplex_views_util.logfire_span(
    "GET /v1/uploads/{room_id}/thread/{thread_id}/file/{filename}",
)
@router.get(
    "/v1/uploads/{room_id}/thread/{thread_id}/file/{filename}",
    response_class=responses.FileResponse,
)
async def get_uploads_room_id_thread_thread_id_filename(
    room_id: str,
    thread_id: pydantic.UUID4,
    filename: str,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
) -> str:  # file path, converted to file response by FastAPI
    """Download a file from the thread uploads directory

    Unlike sandbox workdir files, which are created by a possibly-
    hallucinating or mischievous agent, files in the thread-uploads tree
    are durable.  The operator may choose to add a symlink into a particular
    thread's directory to share a large dataset, without requiring that
    the user download it from somewhere and then re-upload it here.
    """
    thread_id = str(thread_id)

    the_logger.debug(loggers.UPLOADS_GET_ROOM_THREAD_FILE)

    await soliplex_views_agui._check_thread_ownership(
        room_id=room_id,
        thread_id=thread_id,
        the_installation=the_installation,
        the_threads=the_threads,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )

    uploads_path = the_installation.threads_upload_path

    if uploads_path is None:
        raise fastapi.HTTPException(
            status_code=404,
            detail="Thread uploads not configured",
        )

    thread_dir = pathlib.Path(uploads_path) / thread_id

    if not thread_dir.is_dir():
        raise fastapi.HTTPException(
            status_code=404,
            detail=f"No uploads in thread: {thread_id}",
        )

    file_path = thread_dir / filename

    if (
        soliplex_views_util.is_hidden_upload_name(filename)
        or not file_path.is_file()
    ):
        raise fastapi.HTTPException(
            status_code=404,
            detail=f"No thread upload: {filename}",
        )

    return str(file_path)


@soliplex_views_util.logfire_span(
    "POST /v1/uploads/{room_id}/thread/{thread_id}/",
)
@router.post("/v1/uploads/{room_id}/thread/{thread_id}", status_code=204)
async def post_uploads_room_id_thread_thread_id(
    room_id: str,
    thread_id: pydantic.UUID4,
    upload_file: fastapi.UploadFile,
    the_installation: installation.Installation = depend_the_installation,
    the_threads: agui.ThreadStorage = depend_the_threads,
    the_room_authz: authz.RoomAuthorizationPolicy = depend_the_room_authz,
    the_user_claims: authn.UserClaims = depend_the_user_claims,
    the_logger: loggers.LogWrapper = depend_the_logger,
    the_audit: ThreadUploadAuditLog = depend_the_thread_upload_audit_log,
) -> fastapi.Response:
    """Upload a file for a thread within the given room

    Body of request must be a file matching the `Content-Type' header
    of the request.  The file passes through the installation's upload
    hooks before it is stored (see 'upload_storage.store_upload').
    """
    thread_id = str(thread_id)

    the_logger.debug(loggers.UPLOADS_POST_ROOM_THREAD)

    room_config = await soliplex_views_agui._check_thread_ownership(
        room_id=room_id,
        thread_id=thread_id,
        the_installation=the_installation,
        the_threads=the_threads,
        the_room_authz=the_room_authz,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
    )

    if not room_config.has_sandbox:
        raise fastapi.HTTPException(
            status_code=405,
            detail="Sandbox not configured",
            headers={"Allow": "GET"},
        )

    uploads_path = the_installation.threads_upload_path

    if uploads_path is None:
        raise fastapi.HTTPException(
            status_code=405,
            detail="Thread uploads not configured",
            headers={"Allow": "GET"},
        )

    stripped_filename = pathlib.Path(upload_file.filename).name

    if soliplex_views_util.is_hidden_upload_name(stripped_filename):
        raise fastapi.HTTPException(
            status_code=400,
            detail=f"Upload filename starts with '.': {stripped_filename}",
        )

    uploads_root = pathlib.Path(uploads_path)

    await upload_storage.store_upload(
        kind=upload_hooks.UploadKind.THREAD,
        room_id=room_id,
        thread_id=thread_id,
        upload_file=upload_file,
        filename=stripped_filename,
        uploads_root=uploads_root,
        target=uploads_root / thread_id / stripped_filename,
        the_installation=the_installation,
        the_user_claims=the_user_claims,
        the_logger=the_logger,
        audit=upload_storage.UploadAudit(
            added=functools.partial(
                the_audit.thread_upload_added,
                room_id,
                thread_id,
            ),
            rejected=functools.partial(
                the_audit.thread_upload_rejected,
                room_id,
                thread_id,
            ),
            hook_failed=functools.partial(
                the_audit.thread_upload_hook_failed,
                room_id,
                thread_id,
            ),
        ),
        store_failed_message=loggers.UPLOADS_POST_ROOM_THREAD_STORE_FAILED,
    )

    return fastapi.Response(status_code=204)
