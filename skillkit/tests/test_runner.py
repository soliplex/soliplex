import json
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


EXAMPLE_RESPONSES = {
    "metar": "METAR KSFO 170956Z 33004KT 10SM CLR 09/08 A3024\n",
    "taf": json.dumps(
        [
            {
                "rawTAF": "TAF KSFO ...",
                "fcsts": [
                    {"timeFrom": 1, "visib": "6+", "clouds": []},
                    {
                        "fcstChange": "FM",
                        "timeFrom": 2,
                        "visib": 4,
                        "clouds": [{"cover": "BKN", "base": 1000}],
                    },
                ],
            }
        ]
    ),
    "airport": json.dumps(
        [{"name": "SAN FRANCISCO INTL ", "elev": 3, "runways": []}]
    ),
}


@pytest.mark.asyncio
async def test_run_script_example_briefing(monkeypatch):
    async def get(self, url, params=None):
        endpoint = url.rsplit("/", 1)[1]
        return {
            "status": 200,
            "url": url,
            "content_type": "",
            "text": EXAMPLE_RESPONSES[endpoint],
        }

    monkeypatch.setattr(runner.http.HttpHost, "get", get)
    skill = bundle.load_bundle(EXAMPLE)

    result = await runner.run_script(
        skill, "briefing", {"station": "ksfo"}, list(skill.network)
    )

    assert result.error is None
    assert result.value["name"] == "SAN FRANCISCO INTL"
    assert result.value["forecast"]["worst_category"] == "MVFR"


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


def _main(body, signature="def main() -> int:"):
    return f'{signature}\n    """Do."""\n' + body


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "signature",
    [
        "def main(x: int, label: str = 'n') -> dict:",
        "async def main(x: int, label: str = 'n') -> dict:",
    ],
)
async def test_run_script_returns_value_and_stdout(tmp_path, signature):
    body = '    print("hi", x)\n    return {label: _h.add_one(x)}\n'
    skill = _bundle(
        tmp_path,
        {
            "_h.py": HELPER,
            "tool.py": "import _h\n\n\n" + _main(body, signature),
        },
    )

    result = await runner.run_script(skill, "tool", {"x": 1}, [])

    assert result == runner.RunResult(value={"n": 2}, stdout="hi 1\n")


@pytest.mark.asyncio
async def test_run_script_runs_lazy_helper_import(tmp_path):
    body = "    import _h\n\n    return _h.add_one(1)\n"
    skill = _bundle(tmp_path, {"_h.py": HELPER, "tool.py": _main(body)})

    result = await runner.run_script(skill, "tool", {}, [])

    assert result == runner.RunResult(value=2)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "args, error",
    [
        ({}, "argument 'x': Field required"),
        ({"x": "1"}, "argument 'x': Input should be a valid integer"),
        ({"x": 1, "y": 2}, "argument 'y': Extra inputs are not permitted"),
    ],
)
async def test_run_script_refuses_arguments(tmp_path, args, error):
    skill = _bundle(
        tmp_path,
        {"tool.py": _main("    return x\n", "def main(x: int) -> int:")},
    )

    result = await runner.run_script(skill, "tool", args, [])

    assert result == runner.RunResult(error=error)


@pytest.mark.asyncio
async def test_run_script_refuses_unknown_script(tmp_path):
    skill = _bundle(tmp_path, {"_h.py": HELPER})

    result = await runner.run_script(skill, "_h", {}, [])

    assert result == runner.RunResult(error="no script '_h'")


@pytest.mark.asyncio
async def test_run_script_returns_error_and_stdout(tmp_path):
    body = '    print("before")\n    raise ValueError("no\\nluck")\n'
    skill = _bundle(tmp_path, {"tool.py": _main(body)})

    result = await runner.run_script(skill, "tool", {}, [])

    assert result == runner.RunResult(
        error="ValueError: no luck", stdout="before\n"
    )


@pytest.mark.asyncio
async def test_run_script_refuses_writes_to_scripts(tmp_path):
    body = '    open("_h.py", "w").write("X = 1")\n    return 1\n'
    skill = _bundle(tmp_path, {"_h.py": HELPER, "tool.py": _main(body)})

    result = await runner.run_script(skill, "tool", {}, [])

    assert str(result.error).startswith("PermissionError: ")
    assert (skill.path / "scripts" / "_h.py").read_text() == HELPER


@pytest.mark.asyncio
async def test_run_script_feed_time_limit(tmp_path, monkeypatch):
    monkeypatch.setitem(runner.LIMITS, "max_feed_duration_secs", 0.2)
    body = "    while True:\n        pass\n"
    skill = _bundle(tmp_path, {"tool.py": _main(body)})

    result = await runner.run_script(skill, "tool", {}, [])

    assert str(result.error).startswith("TimeoutError: feed time limit")


@pytest.mark.asyncio
async def test_run_script_memory_limit(tmp_path):
    body = f"    return len(b'x' * {2 * limits.MAX_HEAP_BYTES})\n"
    skill = _bundle(tmp_path, {"tool.py": _main(body)})

    result = await runner.run_script(skill, "tool", {}, [])

    assert str(result.error).startswith("MemoryError: memory limit exceeded")


@pytest.mark.asyncio
async def test_run_script_stdout_limit(tmp_path):
    body = f'    print("x" * {limits.MAX_STDOUT_BYTES})\n    return 1\n'
    skill = _bundle(tmp_path, {"tool.py": _main(body)})

    result = await runner.run_script(skill, "tool", {}, [])

    assert str(result.error).startswith("MemoryError")


@pytest.mark.asyncio
async def test_run_script_http_uses_network(tmp_path):
    body = '    await http.get("https://example.com/")\n    return 1\n'
    script = "from soliplex import http\n\n\n" + _main(
        body, "async def main() -> int:"
    )
    skill = _bundle(tmp_path, {"tool.py": script})

    result = await runner.run_script(
        skill, "tool", {}, ["https://example.org/"]
    )

    assert result == runner.RunResult(
        error="PermissionError: url 'https://example.com/': not under the "
        "skill's network"
    )


@pytest.mark.asyncio
async def test_run_script_host_call_cap(tmp_path):
    body = (
        "    errors = []\n"
        f"    for _ in range({limits.MAX_HOST_CALLS + 1}):\n"
        "        try:\n"
        '            await http.get("https://example.com/")\n'
        "        except PermissionError as exc:\n"
        "            errors.append(str(exc))\n"
        "    return errors[-2:]\n"
    )
    script = "from soliplex import http\n\n\n" + _main(
        body, "async def main() -> list:"
    )
    skill = _bundle(tmp_path, {"tool.py": script})

    result = await runner.run_script(skill, "tool", {}, [])

    assert result.value == [
        "url 'https://example.com/': not under the skill's network",
        f"url 'https://example.com/': more than {limits.MAX_HOST_CALLS} "
        "calls in one run",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body, error",
    [
        (
            f"    return 'x' * {limits.MAX_RETURN_BYTES}\n",
            f"return value: more than {limits.MAX_RETURN_BYTES} bytes of JSON",
        ),
        (
            "    return {1, 2}\n",
            "return value: Object of type set is not JSON serializable",
        ),
        (
            "    return float('nan')\n",
            "return value: Out of range float values are not JSON compliant: "
            "nan",
        ),
    ],
)
async def test_run_script_refuses_return_value(tmp_path, body, error):
    skill = _bundle(tmp_path, {"tool.py": _main(body)})

    result = await runner.run_script(skill, "tool", {}, [])

    assert result == runner.RunResult(error=error)


@pytest.mark.asyncio
async def test_run_script_return_value_at_limit(tmp_path):
    body = f"    return 'x' * {limits.MAX_RETURN_BYTES - 2}\n"
    skill = _bundle(tmp_path, {"tool.py": _main(body)})

    result = await runner.run_script(skill, "tool", {}, [])

    assert result.value == "x" * (limits.MAX_RETURN_BYTES - 2)


@pytest.mark.asyncio
async def test_run_script_deadline_then_normal_run(tmp_path, monkeypatch):
    monkeypatch.setattr(limits, "RUN_DEADLINE_SECS", 0.5)
    body = '    print("start")\n    while True:\n        pass\n'
    skill = _bundle(
        tmp_path, {"loop.py": _main(body), "ok.py": _main("    return 1\n")}
    )

    result = await runner.run_script(skill, "loop", {}, [])

    assert result == runner.RunResult(
        error="run took more than 0.5 s", stdout="start\n"
    )
    monkeypatch.undo()
    assert await runner.run_script(skill, "ok", {}, []) == runner.RunResult(
        value=1
    )
