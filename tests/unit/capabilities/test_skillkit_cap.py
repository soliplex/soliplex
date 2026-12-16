import pytest
from pydantic_ai import Agent
from pydantic_ai import ModelRetry
from pydantic_ai.messages import ModelResponse
from pydantic_ai.messages import TextPart
from pydantic_ai.messages import ToolCallPart
from pydantic_ai.models.function import FunctionModel

from soliplex.capabilities import skillkit as cap_skillkit
from soliplex.skillkit import bundle
from soliplex.skillkit import limits

SKILL_MD = """\
---
name: demo-skill
description: A skill for tests.
version: 1.0.0
---
Use the demo tools.
"""

TOOL = '''\
def main(x: int, label: str = "n") -> dict:
    """Double x."""
    print("doubling")
    if x < 0:
        raise ValueError("negative")
    return {label: 2 * x}
'''


def _skill(root, resources=None):
    (root / "scripts").mkdir(parents=True)
    (root / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")
    (root / "scripts" / "double.py").write_text(TOOL, encoding="utf-8")
    if resources is not None:
        (root / "resources").mkdir()
        for name, data in resources.items():
            (root / "resources" / name).write_bytes(data)
    return bundle.load_bundle(root)


def _capability(skill):
    return cap_skillkit.SkillkitCapability(
        id="demo-skill",
        description="A skill for tests.",
        defer_loading=True,
        skill=skill,
    )


def _tools(capability):
    toolset = capability.get_toolset()
    return {name: tool for name, tool in toolset.tools.items()}


def test_capability_without_version():
    capability = _capability(None)

    assert capability.get_instructions() is None
    assert capability.get_toolset() is None


def test_capability_instructions_and_tools(tmp_path):
    capability = _capability(_skill(tmp_path))

    assert capability.get_instructions() == "Use the demo tools."
    tools = _tools(capability)
    assert list(tools) == ["demo_skill_double"]
    definition = tools["demo_skill_double"].tool_def
    assert definition.description == "Double x."
    assert definition.parameters_json_schema["required"] == ["x"]


def test_capability_read_resource_tool(tmp_path):
    capability = _capability(_skill(tmp_path, {"notes.md": b"hi"}))

    assert list(_tools(capability)) == [
        "demo_skill_double",
        "demo_skill_read_resource",
    ]


@pytest.mark.anyio
async def test_read_resource(tmp_path):
    capability = _capability(_skill(tmp_path, {"notes.md": b"hi"}))

    assert await capability.read_resource("resources/notes.md") == "hi"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "path, message",
    [
        ("resources/missing.md", "No such resource"),
        ("scripts/double.py", "not under 'resources/'"),
        ("../../etc/passwd", "not under 'resources/'"),
        ("resources/a\x00b.md", "not under 'resources/'"),
        ("resources/big.md", f"more than {limits.MAX_RESOURCE_BYTES} bytes"),
        ("resources/binary.md", "not UTF-8 text"),
    ],
)
async def test_read_resource_refused(tmp_path, path, message):
    skill = _skill(tmp_path, {"notes.md": b"hi"})
    # Written after loading, so the bundle checks never saw them.
    (tmp_path / "resources" / "big.md").write_bytes(
        b"x" * (limits.MAX_RESOURCE_BYTES + 1)
    )
    (tmp_path / "resources" / "binary.md").write_bytes(b"\xff")

    with pytest.raises(ModelRetry, match=message):
        await _capability(skill).read_resource(path)


def _agent_run(capability, calls):
    requests = []

    def model_function(messages, info):
        requests.append(messages)
        if len(requests) <= len(calls):
            name, args = calls[len(requests) - 1]
            return ModelResponse(parts=[ToolCallPart(name, args)])
        return ModelResponse(parts=[TextPart("done")])

    return Agent(FunctionModel(model_function), capabilities=[capability]), (
        requests
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "args, expected, w_stdout",
    [
        ({"x": 2}, "{'n': 4}", False),
        (
            {"x": -1},
            "'error': 'ValueError: negative', 'stdout': 'doubling\\n'",
            True,
        ),
        (
            {"x": "2"},
            "argument 'x': Input should be a valid integer",
            False,
        ),
    ],
)
async def test_agent_calls_script_tool(tmp_path, args, expected, w_stdout):
    capability = _capability(_skill(tmp_path))
    agent, requests = _agent_run(
        capability,
        [
            ("load_capability", {"id": "demo-skill"}),
            ("demo_skill_double", args),
        ],
    )

    result = await agent.run("Double it")

    assert result.output == "done"
    assert expected in str(requests[-1])
    assert ("doubling" in str(requests[-1])) is w_stdout
