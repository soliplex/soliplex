import pathlib

import pydantic
import pytest

from soliplex.skillkit import bundle
from soliplex.skillkit import limits

EXAMPLE = pathlib.Path(__file__).parents[1] / "examples" / "aviation-weather"

SKILL_MD = """\
---
name: demo-skill
description: A skill for tests.
version: 1.0.0
---

# Demo

Use the tools.
"""

SCRIPT = '''\
def main(city: str) -> str:
    """Echo a city."""
    return city
'''


def _write(root, files):
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8", newline="")
    return root


def _skill(tmp_path, files=None, skill_md=SKILL_MD):
    root = tmp_path / "skill"
    root.mkdir()
    return _write(root, {"SKILL.md": skill_md, **(files or {})})


def _failures(path):
    with pytest.raises(bundle.BundleError) as exc_info:
        bundle.load_bundle(path)

    assert str(exc_info.value) == "\n".join(exc_info.value.failures)
    return exc_info.value.failures


def _frontmatter(**fields):
    lines = [f"{key}: {value}" for key, value in fields.items()]
    return "---\n" + "\n".join(lines) + "\n---\n\nBody.\n"


VALID_FIELDS = {
    "name": "demo-skill",
    "description": "A skill for tests.",
    "version": "1.0.0",
}


def _script(signature, body="return None"):
    return f'def main({signature}):\n    """Do it."""\n    {body}\n'


def test_load_bundle_example():
    found = bundle.load_bundle(EXAMPLE)

    assert found.path == EXAMPLE
    assert found.name == "aviation-weather"
    assert found.version == "1.2.0"
    assert found.network == ("https://aviationweather.gov/api/data/",)
    assert found.description.startswith("Current observations (METAR)")
    assert found.instructions.startswith("# Aviation weather")
    assert {script: tool.name for script, tool in found.tools.items()} == {
        "airport": "aviation_weather_airport",
        "briefing": "aviation_weather_briefing",
        "metar": "aviation_weather_metar",
        "taf": "aviation_weather_taf",
    }
    metar = found.tools["metar"]
    assert metar.script == "metar"
    assert metar.is_async
    assert metar.description.startswith("Latest METAR observations")


def test_load_bundle_minimal(tmp_path):
    root = _skill(tmp_path)

    found = bundle.load_bundle(root)

    assert found.name == "demo-skill"
    assert found.description == "A skill for tests."
    assert found.version == "1.0.0"
    assert found.network == ()
    assert found.instructions == "# Demo\n\nUse the tools."
    assert found.tools == {}


def test_load_bundle_crlf_frontmatter(tmp_path):
    root = _skill(tmp_path, skill_md=SKILL_MD.replace("\n", "\r\n"))

    assert bundle.load_bundle(root).name == "demo-skill"


def test_load_bundle_resources_and_scripts(tmp_path):
    root = _skill(
        tmp_path,
        {
            "resources/notes.md": "Notes.",
            "resources/deep/nested/table.csv": "a,b\n",
            "scripts/echo_city.py": SCRIPT,
            "scripts/_helper.py": "VALUE = 1\n",
        },
    )

    found = bundle.load_bundle(root)

    tool = found.tools["echo_city"]
    assert tool.name == "demo_skill_echo_city"
    assert tool.description == "Echo a city."
    assert not tool.is_async
    assert list(found.tools) == ["echo_city"]


def test_load_bundle_not_a_directory(tmp_path):
    missing = tmp_path / "missing"

    assert _failures(missing) == [f"{missing}: not a directory"]


def test_load_bundle_no_skill_md(tmp_path):
    root = tmp_path / "skill"
    root.mkdir()

    assert _failures(root) == ["SKILL.md: missing"]


@pytest.mark.parametrize(
    "rel",
    [
        "notes.txt",
        "scripts/README.md",
        "scripts/Upper.py",
        "scripts/__init__.py",
        "resources",
    ],
)
def test_load_bundle_file_not_allowed(tmp_path, rel):
    root = _skill(tmp_path, {rel: "x = 1\n"})

    assert _failures(root) == [
        f"{rel}: not allowed (allowed: SKILL.md, resources/**, "
        "scripts/*.py, as regular files)"
    ]


def test_load_bundle_directory_not_allowed(tmp_path):
    root = _skill(tmp_path, {"scripts/sub/tool.py": SCRIPT})
    (root / "docs").mkdir()

    assert _failures(root) == [
        "docs: not allowed (allowed: SKILL.md, resources/**, "
        "scripts/*.py, as regular files)",
        "scripts/sub: not allowed (allowed: SKILL.md, resources/**, "
        "scripts/*.py, as regular files)",
        "scripts/sub/tool.py: not allowed (allowed: SKILL.md, "
        "resources/**, scripts/*.py, as regular files)",
    ]


def test_load_bundle_too_many_files(tmp_path, monkeypatch):
    monkeypatch.setattr(limits, "MAX_ARCHIVE_FILES", 2)
    root = _skill(tmp_path, {"resources/a.md": "a", "resources/b.md": "b"})

    assert _failures(root) == ["3 files: more than 2"]


def test_load_bundle_too_many_bytes(tmp_path, monkeypatch):
    root = _skill(tmp_path, {"resources/a.md": "a" * 100})
    size = len(SKILL_MD) + 100
    monkeypatch.setattr(limits, "MAX_UNPACKED_BYTES", size - 1)

    assert _failures(root) == [f"{size} bytes: more than {size - 1}"]


def test_load_bundle_resource_too_large(tmp_path):
    big = "a" * (limits.MAX_RESOURCE_BYTES + 1)
    root = _skill(tmp_path, {"resources/big.md": big})

    assert _failures(root) == [
        f"resources/big.md: more than {limits.MAX_RESOURCE_BYTES} bytes"
    ]


def test_load_bundle_resource_not_utf8(tmp_path):
    root = _skill(tmp_path, {"resources/logo.png": b"\x89PNG\xff"})

    assert _failures(root) == ["resources/logo.png: not UTF-8 text"]


def test_load_bundle_skill_md_not_utf8(tmp_path):
    root = _skill(tmp_path)
    (root / "SKILL.md").write_bytes(b"\xff---\n")

    assert _failures(root) == ["SKILL.md: not UTF-8 text"]


@pytest.mark.parametrize(
    "skill_md, failure",
    [
        ("", "SKILL.md: must start with '---' frontmatter"),
        ("# No frontmatter\n", "SKILL.md: must start with '---' frontmatter"),
        ("---\nname: x\n", "SKILL.md: frontmatter has no closing '---'"),
        ("---\n- a\n---\n", "SKILL.md: frontmatter must be a mapping"),
        ("---\n\n---\n", "SKILL.md: frontmatter must be a mapping"),
    ],
)
def test_load_bundle_frontmatter_shape(tmp_path, skill_md, failure):
    root = _skill(tmp_path, skill_md=skill_md)

    assert _failures(root) == [failure]


@pytest.mark.parametrize(
    "yaml_text, problem",
    [
        ("name: [", "expected the node content"),
        ("name: \x07", "unacceptable character #x0007"),
        ("description: 2026-02-30", "month"),
    ],
)
def test_load_bundle_frontmatter_not_yaml(tmp_path, yaml_text, problem):
    root = _skill(tmp_path, skill_md=f"---\n{yaml_text}\n---\n")

    [failure] = _failures(root)
    assert failure.startswith("SKILL.md: invalid YAML: ")
    assert problem in failure
    assert "\n" not in failure


@pytest.mark.parametrize(
    "fields, failure",
    [
        ({"name": "Demo"}, "name: Value error, must be lowercase letters"),
        ({"name": "a--b"}, "name: Value error, must be lowercase letters"),
        ({"name": "a" * 65}, "name: Value error, must be lowercase letters"),
        ({"name": "123"}, "name: Input should be a valid string"),
        ({"description": "''"}, "description: String should have at least"),
        ({"description": "a" * 1025}, "description: String should have at"),
        ({"version": "'1.0'"}, "version: Value error, must be MAJOR.MINOR"),
        ({"version": "1.02.0"}, "version: Value error, must be MAJOR.MINOR"),
        ({"version": "1.٢.0"}, "version: Value error, must be MAJOR.MINOR"),
        ({"version": "1.2"}, "version: Input should be a valid string"),
        ({"network": "https://a.example/"}, "network: Input should be"),
        ({"network": "[ftp://a.example/]"}, "network.0: Value error, "),
        ({"extra": "1"}, "extra: Extra inputs are not permitted"),
    ],
)
def test_load_bundle_frontmatter_fields(tmp_path, fields, failure):
    root = _skill(tmp_path, skill_md=_frontmatter(**(VALID_FIELDS | fields)))

    [found] = _failures(root)
    assert found.startswith(f"SKILL.md: {failure}")


def test_load_bundle_frontmatter_missing_fields(tmp_path):
    root = _skill(tmp_path, skill_md=_frontmatter(name="demo"))

    assert _failures(root) == [
        "SKILL.md: description: Field required",
        "SKILL.md: version: Field required",
    ]


def test_load_bundle_version_zeroes(tmp_path):
    fields = VALID_FIELDS | {"version": "0.10.0"}
    root = _skill(tmp_path, skill_md=_frontmatter(**fields))

    assert bundle.load_bundle(root).version == "0.10.0"


def test_load_bundle_network_normalised(tmp_path):
    fields = VALID_FIELDS | {"network": "['HTTPS://API.Example:443/v1/']"}
    root = _skill(tmp_path, skill_md=_frontmatter(**fields))

    assert bundle.load_bundle(root).network == ("https://api.example/v1/",)


def test_load_bundle_collects_every_failure(tmp_path):
    root = _skill(
        tmp_path,
        {
            "notes.txt": "x",
            "scripts/broken.py": "def main(:\n",
        },
        skill_md=_frontmatter(name="demo", description="d"),
    )

    assert _failures(root) == [
        "notes.txt: not allowed (allowed: SKILL.md, resources/**, "
        "scripts/*.py, as regular files)",
        "SKILL.md: version: Field required",
        "scripts/broken.py: line 1: invalid syntax",
    ]


def test_load_bundle_helper_syntax_error(tmp_path):
    root = _skill(tmp_path, {"scripts/_helper.py": "def f(:\n"})

    assert _failures(root) == ["scripts/_helper.py: line 1: invalid syntax"]


def test_load_bundle_script_not_utf8(tmp_path):
    root = _skill(tmp_path, {"scripts/tool.py": b"\xff"})

    assert _failures(root) == ["scripts/tool.py: not UTF-8 text"]


@pytest.mark.parametrize(
    "source, failure",
    [
        ("x = 1\n", "define exactly one top-level main()"),
        (_script("") + _script(""), "define exactly one top-level main()"),
        ("def main():\n    return 1\n", "main() needs a docstring"),
        (_script("a: int, /"), "main() takes no positional-only parameters"),
        (_script("a: int = 1, /"), "main() takes no positional-only"),
        (_script("*args: int"), "main() takes no '*args'"),
        (_script("**kwargs: int"), "main() takes no '**kwargs'"),
        (_script("city"), "main() parameter 'city' needs a type"),
        (_script("a: tuple[int]"), "main() parameter 'a': unsupported type"),
        (_script("a: list"), "main() parameter 'a': unsupported type"),
        (_script("a: dict[int, str]"), "main() parameter 'a': unsupported"),
        (_script("a: int | str"), "main() parameter 'a': unsupported type"),
        (_script("a: None | int"), "main() parameter 'a': unsupported type"),
        (_script("a: 'int'"), "main() parameter 'a': unsupported type"),
        (_script("a: int = x"), "main() parameter 'a': default must be a"),
        (_script("a: int = -x"), "main() parameter 'a': default must be a"),
        (_script("a: list[int] = {[]: 1}"), "main() parameter 'a': default"),
        (_script("a: int = '1'"), "main() parameter 'a': default '1' is not"),
        (_script("a: int = True"), "main() parameter 'a': default True is"),
        (_script("a: list[int] = (1,)"), "main() parameter 'a': default (1,)"),
        (_script("*, a: str = 1"), "main() parameter 'a': default 1 is not"),
    ],
)
def test_load_bundle_script_main(tmp_path, source, failure):
    root = _skill(tmp_path, {"scripts/tool.py": source})

    [found] = _failures(root)
    assert found.startswith(f"scripts/tool.py: {failure}")


ARGUMENTS_SOURCE = _script(
    "name: str, count: int, ratio: float, flag: bool, tags: list[str], "
    "scores: dict[str, int], note: str | None = None, *, "
    "limit: int = 10, matrix: list[list[float | None]] = [[1.0, None]]",
)


@pytest.fixture
def arguments_tool(tmp_path):
    root = _skill(tmp_path, {"scripts/tool.py": ARGUMENTS_SOURCE})
    return bundle.load_bundle(root).tools["tool"]


VALID_ARGUMENTS = {
    "name": "n",
    "count": 1,
    "ratio": 0.5,
    "flag": True,
    "tags": ["a"],
    "scores": {"a": 1},
}


def test_tool_arguments_valid(arguments_tool):
    validated = arguments_tool.arguments.validate_python(VALID_ARGUMENTS)

    assert validated == VALID_ARGUMENTS


def test_tool_arguments_optional(arguments_tool):
    given = VALID_ARGUMENTS | {
        "note": None,
        "limit": 3,
        "matrix": [[None, 2.5]],
        "ratio": 1,
    }

    validated = arguments_tool.arguments.validate_python(given)

    assert validated == given


@pytest.mark.parametrize(
    "change, loc, message",
    [
        ({"count": "1"}, ("count",), "Input should be a valid integer"),
        ({"name": 1}, ("name",), "Input should be a valid string"),
        ({"count": 1.0}, ("count",), "Input should be a valid integer"),
        ({"count": True}, ("count",), "Input should be a valid integer"),
        ({"flag": 1}, ("flag",), "Input should be a valid boolean"),
        ({"tags": ("a",)}, ("tags",), "Input should be a valid list"),
        ({"scores": {"a": "1"}}, ("scores", "a"), "Input should be a valid"),
        ({"extra": 1}, ("extra",), "Extra inputs are not permitted"),
    ],
)
def test_tool_arguments_refused(arguments_tool, change, loc, message):
    with pytest.raises(pydantic.ValidationError) as exc_info:
        arguments_tool.arguments.validate_python(VALID_ARGUMENTS | change)

    [error] = exc_info.value.errors()
    assert error["loc"] == loc
    assert error["msg"].startswith(message)


def test_tool_arguments_missing(arguments_tool):
    given = dict(VALID_ARGUMENTS)
    del given["count"]

    with pytest.raises(pydantic.ValidationError) as exc_info:
        arguments_tool.arguments.validate_python(given)

    [error] = exc_info.value.errors()
    assert error["loc"] == ("count",)
    assert error["msg"] == "Field required"


def test_tool_arguments_json(arguments_tool):
    with pytest.raises(pydantic.ValidationError):
        arguments_tool.arguments.validate_json('{"count": "1"}')


def test_tool_parameters_schema(arguments_tool):
    schema = arguments_tool.parameters_schema

    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert schema["required"] == [
        "name",
        "count",
        "ratio",
        "flag",
        "tags",
        "scores",
    ]
    properties = schema["properties"]
    assert properties["count"]["type"] == "integer"
    assert properties["ratio"]["type"] == "number"
    assert properties["flag"]["type"] == "boolean"
    assert properties["tags"] == {
        "items": {"type": "string"},
        "title": "Tags",
        "type": "array",
    }
    assert properties["scores"]["additionalProperties"] == {"type": "integer"}
    assert properties["note"]["anyOf"] == [
        {"type": "string"},
        {"type": "null"},
    ]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("https://example.com/", "https://example.com/"),
        ("HTTPS://Example.COM/Api/", "https://example.com/Api/"),
        ("https://example.com:443/a/b/", "https://example.com/a/b/"),
        ("https://bücher.example/", "https://xn--bcher-kva.example/"),
        ("https://example.com/a%20b/", "https://example.com/a%20b/"),
    ],
)
def test_parse_prefix(text, expected):
    assert bundle.parse_prefix(text) == expected


@pytest.mark.parametrize(
    "text, reason",
    [
        ("http://example.com/", "must use https"),
        ("example.com/", "must use https"),
        ("https://user@example.com/", "must not contain userinfo"),
        ("https://u:p@example.com/", "must not contain userinfo"),
        ("https://example.com:8443/", "port must be 443"),
        ("https://example.com:x/", "port must be 443"),
        ("https:///path/", "must name a host"),
        ("https://a..b/", "host is not a valid domain name"),
        ("https://8.8.8.8/", "host must be a domain name"),
        ("https://[::1/", "is not a valid URL"),
        ("https://[2001:db8::1]/", "host must be a domain name"),
        ("https://example.com", "path must end in '/'"),
        ("https://example.com/api", "path must end in '/'"),
        ("https://example.com/?a=1", "must not contain a query"),
        ("https://example.com/?", "must not contain a query"),
        ("https://example.com/#top", "must not contain a fragment"),
        ("https://example.com/a/%2e%2e/", "path must not encode '.' or '/'"),
        ("https://example.com/a%2Fb/", "path must not encode '.' or '/'"),
        ("https://example.com/a/../", "path must not contain '.' or '..'"),
        ("https://example.com/./", "path must not contain '.' or '..'"),
        ("https://example.com/a\\b/", "must not contain backslashes"),
        (
            "https://example.com/a b/",
            "must not contain whitespace or control characters",
        ),
        (
            "https://example.com/\n/",
            "must not contain whitespace or control characters",
        ),
        (
            "https://example.com/\x00/",
            "must not contain whitespace or control characters",
        ),
    ],
)
def test_parse_prefix_refused(text, reason):
    with pytest.raises(bundle.InvalidPrefix) as exc_info:
        bundle.parse_prefix(text)

    assert exc_info.value.url == text
    assert exc_info.value.reason == reason
    assert str(exc_info.value) == f"prefix {text!r}: {reason}"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("https://Example.COM/api/data", "https://example.com/api/data"),
        ("https://example.com:443/a/", "https://example.com/a/"),
        ("https://example.com", "https://example.com/"),
    ],
)
def test_parse_url(text, expected):
    assert bundle.parse_url(text) == expected


@pytest.mark.parametrize(
    "text, reason",
    [
        ("http://example.com/a", "must use https"),
        ("https://example.com/a?b=1", "must not contain a query"),
        ("https://example.com/a/../b", "path must not contain '.' or '..'"),
    ],
)
def test_parse_url_refused(text, reason):
    with pytest.raises(bundle.InvalidUrl) as exc_info:
        bundle.parse_url(text)

    assert not isinstance(exc_info.value, bundle.InvalidPrefix)
    assert exc_info.value.reason == reason
    assert str(exc_info.value) == f"url {text!r}: {reason}"
