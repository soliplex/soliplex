"""Maintain the upload directories

'sweep' removes files a crashed upload left behind:  staged uploads in
each '.soliplex-staging' directory (the server also sweeps those as it
starts), and '.soliplex-upload-*' partial files in the room / thread
directories, which nothing else removes.  Only files older than
'--max-age' are touched, so it is safe to run beside a live server.
"""

from __future__ import annotations

import pathlib
import typing

import typer

from soliplex import installation
from soliplex import util
from soliplex.cli import cli_util
from soliplex.cli import service_token
from soliplex.cli import types
from soliplex.config import installation as config_installation

UPLOADS_HELP = "Maintain the upload directories"

# Below this, an upload still being written could be removed.
MIN_MAX_AGE_SECONDS = 60

DEFAULT_MAX_AGE = "1h"

app = typer.Typer(
    name="uploads",
    help=UPLOADS_HELP,
    no_args_is_help=True,
)


class MaxAgeTooShort(typer.BadParameter):
    def __init__(self, seconds: int):
        self.seconds = seconds
        super().__init__(
            f"must be at least {MIN_MAX_AGE_SECONDS}s, so that no upload "
            f"still being written is removed: got {seconds}s",
            param_hint="'--max-age'",
        )


def stale_upload_files(
    the_installation: installation.Installation,
    max_age_seconds: float,
    *,
    now: float | None = None,
) -> list[pathlib.Path]:
    """Staged and partial uploads older than 'max_age_seconds'"""
    found = []

    for staging_dir in the_installation.upload_staging_dirs:
        found.extend(
            util.stale_staged_uploads(staging_dir, max_age_seconds, now=now)
        )

    uploads_roots = dict.fromkeys(
        root
        for root in (
            the_installation.rooms_upload_path,
            the_installation.threads_upload_path,
        )
        if root is not None
    )

    for uploads_root in uploads_roots:
        found.extend(
            util.stale_upload_partials(uploads_root, max_age_seconds, now=now)
        )

    return found


@app.command("sweep")
def sweep(
    installation_path: types.installation_path_type,
    max_age: typing.Annotated[
        int,
        typer.Option(
            "--max-age",
            parser=service_token.parse_duration,
            metavar="DURATION",
            help=(
                "Only remove files older than this:  an integer followed "
                "by s, m, h, d or w"
            ),
        ),
    ] = DEFAULT_MAX_AGE,
    dry_run: typing.Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="List the files which would be removed;  remove nothing",
        ),
    ] = False,
):
    """Remove staged and partial uploads left behind by a crash"""
    if max_age < MIN_MAX_AGE_SECONDS:
        raise MaxAgeTooShort(max_age)

    i_config = config_installation.load_installation(
        cli_util.installation_config_path(installation_path)
    )
    the_installation = installation.Installation(i_config)

    stale = stale_upload_files(the_installation, max_age)

    if dry_run:
        for path in stale:
            typer.echo(path)

        typer.echo(f"Would remove {len(stale)} file(s)", err=True)
        return

    removed, failed = util.remove_stale_uploads(stale)

    for path in removed:
        typer.echo(path)

    typer.echo(f"Removed {len(removed)} file(s)", err=True)

    if failed:
        for path in failed:
            typer.echo(f"Could not remove: {path}", err=True)

        raise typer.Exit(1)
