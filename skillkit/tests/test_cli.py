import pathlib

import pytest

from soliplex.skillkit import cli

EXAMPLE = pathlib.Path(__file__).parents[1] / "examples" / "aviation-weather"


def test_check_passes(capsys):
    assert cli.main(["check", str(EXAMPLE)]) == 0

    out, err = capsys.readouterr()
    assert out == "aviation-weather 1.2.0: ok\n"
    assert err == ""


def test_check_fails(tmp_path, capsys):
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")

    assert cli.main(["check", str(tmp_path)]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert err.splitlines() == [
        "notes.txt: not allowed (allowed: SKILL.md, resources/**, "
        "scripts/*.py, as regular files)",
        "SKILL.md: missing",
    ]


def test_check_type_checks_scripts(tmp_path, capsys):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Demo.\nversion: 1.0.0\n---\n",
        encoding="utf-8",
    )
    (tmp_path / "scripts" / "tool.py").write_text(
        'def main() -> int:\n    """Do."""\n    return "a"\n',
        encoding="utf-8",
    )

    assert cli.main(["check", str(tmp_path)]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    [failure] = err.splitlines()
    assert failure.startswith("scripts/tool.py:3:")
    assert "error[invalid-return-type]" in failure


def test_command_required(capsys):
    with pytest.raises(SystemExit) as exc_info:
        cli.main([])

    assert exc_info.value.code == 2
    assert "usage: skillkit" in capsys.readouterr().err
