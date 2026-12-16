import os

import pytest

from soliplex.skillkit import bundle
from tests import _platform

pytestmark = _platform.requires_posix_symlinks

SKILL_MD = """\
---
name: demo-skill
description: A skill for tests.
version: 1.0.0
---
"""


def test_load_bundle_refuses_symlinks_and_fifos(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("secret", encoding="utf-8")
    root = tmp_path / "skill"
    (root / "resources").mkdir(parents=True)
    (root / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    (root / "resources" / "linked.md").symlink_to(outside / "secret.md")
    (root / "resources" / "dir").symlink_to(outside)
    os.mkfifo(root / "resources" / "pipe.md")

    with pytest.raises(bundle.BundleError) as exc_info:
        bundle.load_bundle(root)

    allowed = (
        "not allowed (allowed: SKILL.md, resources/**, scripts/*.py, "
        "as regular files)"
    )
    assert exc_info.value.failures == [
        f"resources/dir: {allowed}",
        f"resources/linked.md: {allowed}",
        f"resources/pipe.md: {allowed}",
    ]
