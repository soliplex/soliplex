"""Test-only skillkit store contents."""

TOOL = 'def main() -> int:\n    """Do."""\n    return 1\n'


def publish_dir(root, version, network=(), name="demo"):
    path = root / name / version
    (path / "scripts").mkdir(parents=True)
    prefixes = "".join(f"\n  - {prefix}" for prefix in network)
    (path / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Demo {version}.\n"
        f"version: {version}\nnetwork:{prefixes or ' []'}\n---\n",
        encoding="utf-8",
    )
    (path / "scripts" / "tool.py").write_text(TOOL, encoding="utf-8")
