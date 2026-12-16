import pathlib

import pytest

from soliplex.skillkit import bundle
from soliplex.skillkit import limits
from soliplex.skillkit import runner

EXAMPLE = pathlib.Path(__file__).parents[1] / "examples" / "aviation-weather"

SKILL_MD = """\
---
name: demo-skill
description: A skill for tests.
version: 1.0.0
---
"""

HELPER = """\
from soliplex import http

LIMIT = 3
TIMEOUT: float = 1.5


class Station:
    code: str


def add_one(x: int) -> int:
    return x + 1


async def fetch() -> str:
    resp = await http.get("https://example.com/")
    return resp["text"]
"""


def _bundle(tmp_path, scripts):
    root = tmp_path / "skill"
    (root / "scripts").mkdir(parents=True)
    (root / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    for name, source in scripts.items():
        (root / "scripts" / name).write_text(source, encoding="utf-8")
    return bundle.load_bundle(root)


async def _failures(skill):
    with pytest.raises(bundle.BundleError) as exc_info:
        await runner.check_bundle(skill)

    return exc_info.value.failures


@pytest.mark.asyncio
async def test_check_bundle_example():
    await runner.check_bundle(bundle.load_bundle(EXAMPLE))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "script",
    [
        "import _h\n\n\nasync def main() -> int:\n"
        '    """Add."""\n    return _h.add_one(_h.LIMIT)\n',
        "from _h import LIMIT, TIMEOUT, Station, add_one, fetch\n\n\n"
        "async def main() -> str:\n"
        '    """Fetch."""\n'
        "    station: Station | None = None\n"
        "    return str((add_one(LIMIT), TIMEOUT, station)) + await fetch()\n",
    ],
)
async def test_check_bundle_imports_helper(tmp_path, script):
    skill = _bundle(tmp_path, {"_h.py": HELPER, "tool.py": script})

    await runner.check_bundle(skill)


@pytest.mark.asyncio
async def test_check_bundle_refuses_wrong_helper_argument(tmp_path):
    script = (
        "from _h import add_one\n\n\ndef main() -> int:\n"
        '    """Add."""\n    return add_one("a")\n'
    )
    skill = _bundle(tmp_path, {"_h.py": HELPER, "tool.py": script})

    [failure] = await _failures(skill)

    assert failure.startswith("scripts/tool.py:6:")
    assert "error[invalid-argument-type]" in failure


@pytest.mark.asyncio
async def test_check_bundle_refuses_wrong_http_argument(tmp_path):
    script = (
        "from soliplex import http\n\n\nasync def main() -> int:\n"
        '    """Get."""\n    resp = await http.get(1)\n'
        '    return resp["status"]\n'
    )
    skill = _bundle(tmp_path, {"tool.py": script})

    [failure] = await _failures(skill)

    assert failure.startswith("scripts/tool.py:6:")
    assert "error[invalid-argument-type]" in failure


@pytest.mark.asyncio
async def test_check_bundle_refuses_error_in_helper(tmp_path):
    helper = 'def broken() -> int:\n    return "a"\n'
    skill = _bundle(tmp_path, {"_h.py": helper})

    [failure] = await _failures(skill)

    assert failure.startswith("scripts/_h.py:2:")
    assert "error[invalid-return-type]" in failure


@pytest.mark.asyncio
async def test_check_bundle_does_not_share_definitions(tmp_path):
    first = (
        "def shared() -> int:\n    return 1\n\n\n"
        'def main() -> int:\n    """One."""\n    return shared()\n'
    )
    second = 'def main() -> int:\n    """Two."""\n    return shared()\n'
    skill = _bundle(tmp_path, {"a.py": first, "b.py": second})

    [failure] = await _failures(skill)

    assert failure.startswith("scripts/b.py:3:")
    assert "error[unresolved-reference]" in failure


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "top_level",
    [
        "from _h import add_one\n\nX = add_one(1)\n",
        'from soliplex import http\n\nX = http.get("https://example.com/")\n',
    ],
)
async def test_check_bundle_refuses_top_level_calls(tmp_path, top_level):
    script = (
        top_level + '\n\ndef main() -> int:\n    """Do."""\n    return 1\n'
    )
    skill = _bundle(tmp_path, {"_h.py": HELPER, "tool.py": script})

    assert await _failures(skill) == [
        "scripts/tool.py: RuntimeError: helpers and 'http' are not "
        "callable at the top level"
    ]


@pytest.mark.asyncio
async def test_check_bundle_reports_every_script(tmp_path):
    bad = 'def main() -> int:\n    """Bad."""\n    return "a"\n'
    skill = _bundle(tmp_path, {"a.py": bad, "b.py": bad})

    failures = await _failures(skill)

    assert [failure.split(":")[0] for failure in failures] == [
        "scripts/a.py",
        "scripts/b.py",
    ]


@pytest.mark.asyncio
async def test_check_bundle_deadline(tmp_path, monkeypatch):
    monkeypatch.setattr(limits, "RUN_DEADLINE_SECS", 0)
    skill = _bundle(tmp_path, {"_h.py": HELPER})

    assert await _failures(skill) == ["scripts: type check took more than 0 s"]


@pytest.mark.asyncio
async def test_check_bundle_deadline_stops_running_feed(tmp_path, monkeypatch):
    monkeypatch.setattr(limits, "RUN_DEADLINE_SECS", 1)
    script = (
        "while True:\n    pass\n\n\n"
        'def main() -> int:\n    """Do."""\n    return 1\n'
    )
    skill = _bundle(tmp_path, {"tool.py": script})

    assert await _failures(skill) == ["scripts: type check took more than 1 s"]


@pytest.mark.asyncio
async def test_check_bundle_keeps_stdout(tmp_path, capfd):
    script = (
        'print("hello")\n\n\ndef main() -> int:\n    """Do."""\n    return 1\n'
    )
    skill = _bundle(tmp_path, {"tool.py": script})

    await runner.check_bundle(skill)

    assert capfd.readouterr() == ("", "")


@pytest.mark.asyncio
async def test_check_bundle_refuses_stdout_over_limit(tmp_path):
    script = (
        f'print("x" * {limits.MAX_STDOUT_BYTES})\n\n\n'
        'def main() -> int:\n    """Do."""\n    return 1\n'
    )
    skill = _bundle(tmp_path, {"tool.py": script})

    [failure] = await _failures(skill)

    assert failure.startswith("scripts/tool.py: MemoryError")


@pytest.mark.asyncio
async def test_check_bundle_joins_error_lines(tmp_path):
    script = 'raise ValueError("first\\nsecond")\n'
    skill = _bundle(tmp_path, {"_h.py": script})

    assert await _failures(skill) == [
        "scripts/_h.py: ValueError: first second"
    ]


@pytest.mark.asyncio
async def test_check_bundle_helper_exports(tmp_path):
    helper = "LOW, HIGH = 1, 2\n[FIRST, *REST] = [1, 2, 3]\n"
    script = (
        "from _h import FIRST, HIGH, LOW, REST\n\n\n"
        'def main() -> str:\n    """Do."""\n'
        "    return str((FIRST, HIGH, LOW, REST))\n"
    )
    skill = _bundle(tmp_path, {"_h.py": helper, "tool.py": script})

    await runner.check_bundle(skill)


def test_top_level_names_skips_loaded_names():
    source = "TABLE = {}\nTABLE[KEY] = 1\nA, B.c = 1, 2\n"

    assert runner._top_level_names(source) == ["TABLE", "A"]
