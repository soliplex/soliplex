import json
from unittest import mock

import sqlalchemy

from soliplex import authz
from soliplex.authz import schema as authz_schema
from soliplex.cli import main as cli_main
from soliplex.cli import skill_authors as cli_skill_authors

ALICE_EMAIL = "alice@example.com"
ALICE_EMAIL_JP = authz.token_field_json_path("email", ALICE_EMAIL)
BOB_PU_JP = authz.token_field_json_path("preferred_username", "bob")
STALE_JP = "$[?stale_filter_func($.email)]"


def _seed(scratch, *json_paths):
    session = scratch.session()
    with session:
        for json_path in json_paths:
            session.add(authz_schema.SkillAuthor(json_path=json_path))
        session.commit()
    session.bind.dispose()


def _read(scratch):
    session = scratch.session()
    with session:
        found = {
            author.json_path
            for author in session.query(authz_schema.SkillAuthor)
        }
    session.bind.dispose()
    return found


def _invoke(cli_runner, scratch, subcommand, *rest, **kwargs):
    return cli_runner.invoke(
        cli_skill_authors.app,
        [subcommand, str(scratch.path), *rest],
        **kwargs,
    )


def test_registered_with_soliplex_cli():
    apps = [
        group.typer_instance for group in cli_main.the_cli.registered_groups
    ]

    assert cli_skill_authors.app in apps


@mock.patch("soliplex.cli.cli_util._configure_cli_logging")
def test_cli_log_config(
    configure_logging, scratch_installation, cli_runner, tmp_path
):
    cfg = tmp_path / "audit-logging.yaml"
    cfg.write_text("version: 1\n")

    result = cli_runner.invoke(
        cli_skill_authors.app,
        ["--cli-log-config", str(cfg), "list", str(scratch_installation.path)],
    )

    assert result.exit_code == 0
    assert configure_logging.call_args_list[0] == mock.call(cfg)


def test_list(scratch_installation, cli_runner):
    _seed(scratch_installation, ALICE_EMAIL_JP, BOB_PU_JP)

    result = _invoke(cli_runner, scratch_installation, "list")

    assert result.exit_code == 0
    assert json.loads(result.output) == {
        "skill_authors": [ALICE_EMAIL, BOB_PU_JP]
    }


def test_add(scratch_installation, cli_runner):
    result = _invoke(cli_runner, scratch_installation, "add", ALICE_EMAIL)

    assert result.exit_code == 0
    assert json.loads(result.output) == {"skill_authors": [ALICE_EMAIL]}
    assert _read(scratch_installation) == {ALICE_EMAIL_JP}


def test_add_preferred_username(scratch_installation, cli_runner):
    result = _invoke(
        cli_runner, scratch_installation, "add", "--preferred-username", "bob"
    )

    assert result.exit_code == 0
    assert _read(scratch_installation) == {BOB_PU_JP}


def test_add_duplicate_rejected(scratch_installation, cli_runner):
    _seed(scratch_installation, ALICE_EMAIL_JP)

    result = _invoke(cli_runner, scratch_installation, "add", ALICE_EMAIL)

    assert result.exit_code == 1
    assert "email=alice@example.com is already a skill author" in (
        result.output
    )
    assert _read(scratch_installation) == {ALICE_EMAIL_JP}


def test_add_refuses_json_path_matching_null(scratch_installation, cli_runner):
    result = _invoke(
        cli_runner, scratch_installation, "add", "--json-path", "$"
    )

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert _read(scratch_installation) == set()


def test_add_requires_one_discriminator(scratch_installation, cli_runner):
    result = _invoke(cli_runner, scratch_installation, "add")

    assert result.exit_code == 1
    assert _read(scratch_installation) == set()


def test_delete(scratch_installation, cli_runner):
    _seed(scratch_installation, ALICE_EMAIL_JP, BOB_PU_JP)

    result = _invoke(cli_runner, scratch_installation, "delete", ALICE_EMAIL)

    assert result.exit_code == 0
    assert json.loads(result.output) == {"skill_authors": [BOB_PU_JP]}
    assert _read(scratch_installation) == {BOB_PU_JP}


def test_delete_leaves_owned_skills_unowned(scratch_installation, cli_runner):
    _seed(scratch_installation, ALICE_EMAIL_JP)
    session = scratch_installation.session()
    with session:
        author = session.query(authz_schema.SkillAuthor).one()
        session.add(
            authz_schema.SkillkitSkill(name="demo", owner_id=author.id_)
        )
        session.commit()
    session.bind.dispose()

    result = _invoke(cli_runner, scratch_installation, "delete", ALICE_EMAIL)

    assert result.exit_code == 0
    session = scratch_installation.session()
    with session:
        skill = session.query(authz_schema.SkillkitSkill).one()
        assert skill.owner_id is None
    session.bind.dispose()


def test_delete_no_match(scratch_installation, cli_runner):
    _seed(scratch_installation, BOB_PU_JP)

    result = _invoke(cli_runner, scratch_installation, "delete", ALICE_EMAIL)

    assert result.exit_code == 1
    assert "email=alice@example.com is not a skill author" in result.output
    assert _read(scratch_installation) == {BOB_PU_JP}


def test_delete_json_path_matching_null(scratch_installation, cli_runner):
    _seed(scratch_installation, ALICE_EMAIL_JP)
    session = scratch_installation.session()
    with session:
        session.execute(
            sqlalchemy.text("UPDATE skill_authors SET json_path = '$.role'")
        )
        session.commit()
    session.bind.dispose()

    result = _invoke(
        cli_runner, scratch_installation, "delete", "--json-path", "$.role"
    )

    assert result.exit_code == 0
    assert _read(scratch_installation) == set()


def test_delete_stale_json_path(scratch_installation, cli_runner):
    _seed(scratch_installation, ALICE_EMAIL_JP)
    session = scratch_installation.session()
    with session:
        session.execute(
            sqlalchemy.text(
                "UPDATE skill_authors SET json_path = :stale "
                "WHERE json_path = :placeholder"
            ),
            {"stale": STALE_JP, "placeholder": ALICE_EMAIL_JP},
        )
        session.commit()
    session.bind.dispose()

    rejected = _invoke(
        cli_runner, scratch_installation, "delete", "--json-path", STALE_JP
    )
    allowed = _invoke(
        cli_runner,
        scratch_installation,
        "delete",
        "--json-path",
        STALE_JP,
        "--allow-invalid-json-path",
    )

    assert rejected.exit_code == 1
    assert allowed.exit_code == 0
    assert _read(scratch_installation) == set()
