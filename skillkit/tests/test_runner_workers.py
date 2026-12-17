import os
import subprocess

import pytest

from soliplex.skillkit import bundle
from soliplex.skillkit import http
from soliplex.skillkit import limits
from soliplex.skillkit import runner
from tests import _platform

pytestmark = _platform.requires_posix_pgrep

SKILL_MD = """\
---
name: demo-skill
description: A skill for tests.
version: 1.0.0
---
"""

LOOP = """\
from soliplex import http


async def main() -> int:
    \"\"\"Loop.\"\"\"
    await http.get("https://example.com/")
    while True:
        pass
"""


def _children():
    return subprocess.run(
        ["pgrep", "-P", str(os.getpid())],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()


@pytest.mark.asyncio
async def test_run_script_deadline_leaves_no_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(limits, "RUN_DEADLINE_SECS", 0.5)
    during = []

    async def get(self, url, params=None):
        during.extend(_children())
        return {}

    monkeypatch.setattr(http.HttpHost, "get", get)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    (tmp_path / "scripts" / "loop.py").write_text(LOOP, encoding="utf-8")
    skill = bundle.load_bundle(tmp_path)
    before = _children()

    result = await runner.run_script(skill, "loop", {}, [])

    assert result.error == "run took more than 0.5 s"
    assert set(during) - set(before)
    assert _children() == before
