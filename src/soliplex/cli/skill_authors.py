from __future__ import annotations

import asyncio
import json
import pathlib
import typing

import typer

from soliplex import authz
from soliplex.cli import cli_util
from soliplex.cli import types

the_console = cli_util.the_console


app = typer.Typer(
    name="skill-authors",
    help="Manage skillkit skill authors",
    no_args_is_help=True,
)


@app.callback()
def _skill_authors_callback(
    cli_log_config: pathlib.Path | None = cli_util.CLI_LOG_CONFIG_OPTION,
):
    cli_util._configure_cli_logging(cli_log_config)


_EMAIL_ARGUMENT = typing.Annotated[
    str | None,
    typer.Argument(
        metavar="EMAIL",
        help=(
            "Email address of the author (the common case). Mutually "
            "exclusive with '--preferred-username' / '--json-path'."
        ),
    ),
]
_PREFERRED_USERNAME_OPTION = typer.Option(
    None,
    "--preferred-username",
    help="Match the author by OIDC preferred_username claim.",
)
_JSON_PATH_OPTION = typer.Option(
    None,
    "--json-path",
    help="Match any user token matched by this RFC 9535 JSONPath query.",
)


def _dump(json_paths: list[str]) -> None:
    authors = [cli_util._discriminator_display(path) for path in json_paths]
    print(json.dumps({"skill_authors": authors}))


async def _list(the_installation, command):
    async with cli_util._skill_author_policy(
        the_installation, command
    ) as policy:
        return await policy.list_skill_author_discriminators()


async def _add(the_installation, command, json_path):
    async with cli_util._skill_author_policy(
        the_installation, command
    ) as policy:
        await policy.add_skill_author_discriminator(json_path)
        return await policy.list_skill_author_discriminators()


async def _remove(the_installation, command, json_path):
    async with cli_util._skill_author_policy(
        the_installation, command
    ) as policy:
        await policy.remove_skill_author_discriminator(json_path)
        return await policy.list_skill_author_discriminators()


@app.command("list")
def list_skill_authors(installation_path: types.installation_path_type):
    """Show the skill authors in the installation's authz database."""
    the_installation = cli_util.get_installation(installation_path)

    _dump(asyncio.run(_list(the_installation, "skill-authors list")))


@app.command("add")
def add_skill_author(
    installation_path: types.installation_path_type,
    email: _EMAIL_ARGUMENT = None,
    preferred_username: str | None = _PREFERRED_USERNAME_OPTION,
    json_path: str | None = _JSON_PATH_OPTION,
):
    """Allow a user to publish skillkit skills.

    Exactly one discriminator must be supplied: the positional EMAIL,
    '--preferred-username', or '--json-path'.
    """
    the_installation, resolved = cli_util._check_discriminator_args(
        installation_path, email, preferred_username, json_path
    )
    cli_util._refuse_null_match(resolved)

    try:
        json_paths = asyncio.run(
            _add(the_installation, "skill-authors add", resolved)
        )
    except authz.SkillAuthorExists:
        described = cli_util._describe_discriminator(resolved)
        the_console.rule(f"{described} is already a skill author")
        the_console.print("Nothing to do.")
        raise typer.Exit(1) from None

    _dump(json_paths)


@app.command("delete")
def delete_skill_author(
    installation_path: types.installation_path_type,
    email: _EMAIL_ARGUMENT = None,
    preferred_username: str | None = _PREFERRED_USERNAME_OPTION,
    json_path: str | None = _JSON_PATH_OPTION,
    allow_invalid_json_path: bool = typer.Option(
        False,
        "--allow-invalid-json-path",
        help=(
            "Skip JSONPath compile-validation of '--json-path' so an "
            "entry whose stored 'json_path' no longer compiles can still "
            "be matched and removed."
        ),
    ),
):
    """Remove a skill author.

    The skills the author owns become unowned, and only admins publish
    them afterwards.
    """
    the_installation, resolved = cli_util._check_discriminator_args(
        installation_path,
        email,
        preferred_username,
        json_path,
        allow_invalid_json_path=allow_invalid_json_path,
    )

    try:
        json_paths = asyncio.run(
            _remove(the_installation, "skill-authors delete", resolved)
        )
    except authz.NoSuchSkillAuthor:
        described = cli_util._describe_discriminator(resolved)
        the_console.rule(f"{described} is not a skill author")
        the_console.print("Nothing to do.")
        raise typer.Exit(1) from None

    _dump(json_paths)
