from __future__ import annotations

import os
import pathlib

import typer

from soliplex import installation
from soliplex import util
from soliplex.cli import types
from soliplex.cli.audit import _common as audit_common
from soliplex.config import upload_hooks as config_upload_hooks


def _nearest_existing(path: pathlib.Path) -> pathlib.Path:
    """'path', or its nearest ancestor which exists"""
    for candidate in (path, *path.parents):
        if candidate.exists():
            return candidate

    return path.anchor  # pragma: NO COVER  the root always exists


def _upload_hook_notes(
    the_installation: installation.Installation,
) -> list[dict]:
    """Report each hook whose failure lets an upload through

    'on_error: allow' is a legitimate choice, so these are notes, not
    findings.
    """
    hooks_config = the_installation._config.upload_hooks

    if hooks_config is None:
        return []

    return [
        {"hook": hook_config.name, "stage": str(hook_config.stage)}
        for hook_config in hooks_config.hooks
        if hook_config.on_error == config_upload_hooks.UploadHookOnError.ALLOW
        and hook_config.stage == config_upload_hooks.UploadHookStage.PRE_STORE
    ]


def _pre_store_hooks_configured(
    the_installation: installation.Installation,
) -> bool:
    hooks_config = the_installation._config.upload_hooks
    return hooks_config is not None and any(
        hook_config.stage == config_upload_hooks.UploadHookStage.PRE_STORE
        for hook_config in hooks_config.hooks
    )


def _unchecked_upload_kinds(
    the_installation: installation.Installation,
) -> list[str]:
    """Report each kind of upload no 'pre_store' hook checks

    Only once some hook is configured:  without any, no upload is
    checked, and that is the default.  A kind whose upload directory is
    not configured takes no uploads, so is not reported.
    """
    if not _pre_store_hooks_configured(the_installation):
        return []

    hooks_config = the_installation._config.upload_hooks
    upload_paths = {
        config_upload_hooks.UploadKind.ROOM: (
            the_installation.rooms_upload_path
        ),
        config_upload_hooks.UploadKind.THREAD: (
            the_installation.threads_upload_path
        ),
    }

    return [
        str(kind)
        for kind, upload_path in upload_paths.items()
        if upload_path is not None
        and not hooks_config.hooks_for(
            config_upload_hooks.UploadHookStage.PRE_STORE,
            kind,
        )
    ]


def _staging_inside_upload_dirs(
    the_installation: installation.Installation,
) -> list[dict]:
    """Report a configured staging directory inside a room / thread dir

    Staged files there are listed, served, and mounted into the sandbox
    before any hook has checked them.  A hidden directory directly below
    an upload directory (as the default is) is none of those.
    """
    staging_path = the_installation.upload_staging_path

    if staging_path is None:
        return []

    staging_dir = pathlib.Path(os.path.abspath(staging_path))
    warnings = []

    for uploads_root in dict.fromkeys(
        (
            the_installation.rooms_upload_path,
            the_installation.threads_upload_path,
        )
    ):
        if uploads_root is None:
            continue

        root = pathlib.Path(os.path.abspath(uploads_root))

        if not staging_dir.is_relative_to(root) or staging_dir == root:
            continue

        first = staging_dir.relative_to(root).parts[0]

        if util.is_hidden_upload_name(first):
            continue

        warnings.append(
            {
                "staging_path": str(staging_dir),
                "upload_dir": str(root / first),
            }
        )

    return warnings


def _invalid_upload_hook_timeouts(
    the_installation: installation.Installation,
) -> dict:
    """Report each 'pre_store' hook timeout the overall timeout overrides"""
    hooks_config = the_installation._config.upload_hooks

    if hooks_config is None:
        return {}

    findings = [
        {
            "hook": hook_config.name,
            "timeout": hook_config.timeout,
            "overall_timeout": hooks_config.timeout,
        }
        for hook_config in hooks_config.hooks
        if hook_config.stage == config_upload_hooks.UploadHookStage.PRE_STORE
        and hook_config.timeout is not None
        and hook_config.timeout > hooks_config.timeout
    ]

    if findings:
        return {"upload_hook_timeouts": findings}

    return {}


def _upload_staging_cross_device(
    the_installation: installation.Installation,
) -> dict:
    """Report each upload directory staged on another filesystem

    Moving a checked upload into place is then a copy, not an atomic
    rename.  Directories which do not exist yet are compared through their
    nearest existing ancestors.
    """
    findings = []

    for uploads_root in (
        the_installation.rooms_upload_path,
        the_installation.threads_upload_path,
    ):
        if uploads_root is None:
            continue

        staging_dir = util.upload_staging_dir(
            uploads_root,
            the_installation.upload_staging_path,
        )
        root_dev = os.stat(_nearest_existing(uploads_root)).st_dev
        staging_dev = os.stat(_nearest_existing(staging_dir)).st_dev

        if root_dev != staging_dev:
            findings.append(
                {
                    "uploads_path": str(uploads_root),
                    "staging_path": str(staging_dir),
                }
            )

    if findings:
        return {"upload_staging_cross_device": findings}

    return {}


def _audit_uploads_section(
    ctx: typer.Context,
    installation_path: types.installation_path_type,
) -> dict:  # pragma NO COVER UI ONLY
    """Print the upload hooks / staging section"""
    quiet = ctx.obj["quiet"]
    the_installation = audit_common._get_installation(ctx, installation_path)
    tc_line, tc_rule, tc_print, _ = audit_common._quiet_console_funcs(quiet)

    tc_line()
    tc_rule("Upload hooks and staging")
    tc_line()

    hooks_config = the_installation._config.upload_hooks

    if hooks_config is None or not hooks_config.hooks:
        tc_print("No upload hooks configured")
    else:
        tc_print(f"Overall 'pre_store' timeout: {hooks_config.timeout}s")

        for hook_config in hooks_config.hooks:
            applies_to = ", ".join(
                str(kind) for kind in hook_config.applies_to
            )
            tc_print(
                f"- {hook_config.name}: {hook_config.stage} "
                f"({applies_to}), on_error: {hook_config.on_error}"
            )

    for note in _upload_hook_notes(the_installation):
        tc_print()
        tc_print(
            f"NOTE: upload hook '{note['hook']}' has 'on_error: allow':  "
            "uploads are stored if it fails"
        )

    for kind in _unchecked_upload_kinds(the_installation):
        tc_print()
        tc_print(
            f"WARNING: no 'pre_store' upload hook applies to {kind} "
            "uploads:  they are stored unchecked"
        )

    if _pre_store_hooks_configured(the_installation):
        tc_print()
        tc_print(
            "WARNING: files attached to AG-UI chat messages are sent to "
            "the model and saved with the run, unchecked by upload hooks"
        )

    for warning in _staging_inside_upload_dirs(the_installation):
        tc_print()
        tc_print(
            f"WARNING: upload staging '{warning['staging_path']}' is "
            f"inside the upload directory '{warning['upload_dir']}':  "
            "files there are listed, served, and mounted into the "
            "sandbox before the hooks check them"
        )

    timeout_errors = _invalid_upload_hook_timeouts(the_installation)

    for finding in timeout_errors.get("upload_hook_timeouts", ()):
        tc_print()
        tc_print(
            f"ERROR: upload hook '{finding['hook']}' timeout "
            f"({finding['timeout']}s) exceeds the overall timeout "
            f"({finding['overall_timeout']}s), and can never apply"
        )

    device_errors = _upload_staging_cross_device(the_installation)

    for finding in device_errors.get("upload_staging_cross_device", ()):
        tc_print()
        tc_print(
            f"ERROR: upload staging '{finding['staging_path']}' is not on "
            f"the filesystem of '{finding['uploads_path']}':  checked "
            "uploads are copied into place, not renamed"
        )

    errors = timeout_errors | device_errors

    if not errors:
        tc_print()
        tc_print("OK")

    return errors


def audit_uploads(
    ctx: typer.Context,
    installation_path: types.installation_path_type,
):  # pragma NO COVER command
    """Check the upload hooks and upload staging configuration"""
    quiet = ctx.obj["quiet"]
    errors = _audit_uploads_section(ctx, installation_path)
    audit_common._emit_errors(errors, quiet)
