import pathlib
import zipfile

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


def _skill(root, script):
    (root / "scripts").mkdir(parents=True)
    (root / "SKILL.md").write_text(
        "---\nname: demo\ndescription: Demo.\nversion: 1.0.0\n---\n",
        encoding="utf-8",
    )
    (root / "scripts" / "tool.py").write_text(script, encoding="utf-8")
    return root


TOOL = (
    "def main(x: int = 1) -> dict:\n"
    '    """Do."""\n'
    '    print("x is", x)\n'
    "    if x < 0:\n"
    '        raise ValueError("negative")\n'
    '    return {"double": 2 * x}\n'
)


def test_check_type_checks_scripts(tmp_path, capsys):
    _skill(tmp_path, 'def main() -> int:\n    """Do."""\n    return "a"\n')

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


def test_run_prints_stdout_and_value(tmp_path, capsys):
    _skill(tmp_path, TOOL)

    assert cli.main(["run", str(tmp_path), "tool", '{"x": 2}']) == 0

    assert capsys.readouterr() == ('x is 2\n{\n  "double": 4\n}\n', "")


def test_run_without_arguments(tmp_path, capsys):
    _skill(tmp_path, TOOL)

    assert cli.main(["run", str(tmp_path), "tool"]) == 0

    assert capsys.readouterr().out.startswith("x is 1\n")


def test_run_prints_stdout_and_error(tmp_path, capsys):
    _skill(tmp_path, TOOL)

    assert cli.main(["run", str(tmp_path), "tool", '{"x": -1}']) == 1

    assert capsys.readouterr() == ("x is -1\n", "ValueError: negative\n")


@pytest.mark.parametrize("arguments", ["{", "[1]"])
def test_run_refuses_arguments_not_an_object(tmp_path, capsys, arguments):
    _skill(tmp_path, TOOL)

    assert cli.main(["run", str(tmp_path), "tool", arguments]) == 1

    assert capsys.readouterr() == ("", "arguments: not a JSON object\n")


def test_run_checks_the_skill(tmp_path, capsys):
    _skill(tmp_path, 'def main() -> int:\n    """Do."""\n    return "a"\n')

    assert cli.main(["run", str(tmp_path), "tool"]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert "error[invalid-return-type]" in err


def test_build_writes_archive(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    assert cli.main(["build", str(EXAMPLE)]) == 0

    assert capsys.readouterr() == ("aviation-weather-1.2.0.zip\n", "")
    with zipfile.ZipFile(tmp_path / "aviation-weather-1.2.0.zip") as archive:
        names = archive.namelist()
        skill_md = archive.read("SKILL.md")
    assert names == sorted(
        path.relative_to(EXAMPLE).as_posix()
        for path in EXAMPLE.rglob("*")
        if path.is_file()
    )
    assert skill_md == (EXAMPLE / "SKILL.md").read_bytes()


def test_build_refuses_target_in_skill_directory(
    tmp_path, monkeypatch, capsys
):
    _skill(tmp_path, TOOL)
    monkeypatch.chdir(tmp_path / "scripts")

    assert cli.main(["build", ".."]) == 1

    assert capsys.readouterr() == (
        "",
        "demo-1.0.0.zip: inside the skill directory, run build from "
        "elsewhere\n",
    )
    assert not (tmp_path / "scripts" / "demo-1.0.0.zip").exists()


def test_build_refuses_failing_skill(tmp_path, monkeypatch, capsys):
    _skill(tmp_path / "skill", "def main() -> int:\n    return 1\n")
    monkeypatch.chdir(tmp_path)

    assert cli.main(["build", "skill"]) == 1

    assert capsys.readouterr().err == (
        "scripts/tool.py: main() needs a docstring\n"
    )
    assert not (tmp_path / "demo-1.0.0.zip").exists()
