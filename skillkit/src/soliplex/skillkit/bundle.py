"""Static checks of a skillkit skill directory. Nothing in it is executed."""

import ast
import dataclasses
import ipaddress
import pathlib
import re
import stat
import types
import typing
import urllib.parse

import pydantic
import yaml

from soliplex.skillkit import limits

SKILL_FILENAME = "SKILL.md"
RESOURCES_DIRNAME = "resources"
SCRIPTS_DIRNAME = "scripts"

_NAME_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_NAME_MAX_LENGTH = 64
VERSION_PATTERN = re.compile(r"^(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}$")
_SCRIPT_PATTERN = re.compile(r"^_?[a-z][a-z0-9_]*\.py$")
_NOT_ALLOWED = (
    "not allowed (allowed: SKILL.md, resources/**, scripts/*.py, "
    "as regular files)"
)
_SCALAR_TYPES = {"str": str, "int": int, "float": float, "bool": bool}
_STRICT = pydantic.ConfigDict(strict=True)


class BundleError(ValueError):
    """A skill directory failing one or more checks."""

    def __init__(self, failures: list[str]):
        self.failures = failures
        super().__init__("\n".join(failures))


class InvalidUrl(ValueError):
    kind = "url"

    def __init__(self, url: str, reason: str):
        self.url = url
        self.reason = reason
        super().__init__(f"{self.kind} {url!r}: {reason}")


class InvalidPrefix(InvalidUrl):
    kind = "prefix"


class InvalidName(ValueError):
    def __init__(self):
        super().__init__(
            "must be lowercase letters, digits and single hyphens, "
            f"at most {_NAME_MAX_LENGTH} characters"
        )


class InvalidVersion(ValueError):
    def __init__(self):
        super().__init__(
            "must be MAJOR.MINOR.PATCH, each part 0 or digits without a "
            "leading zero"
        )


class UnsupportedAnnotation(ValueError):
    pass


def parse_prefix(text: str) -> str:
    """Return the network prefix 'text' in normalised form."""
    host, path = _split_url(text, InvalidPrefix)
    if not path.endswith("/"):
        raise InvalidPrefix(text, "path must end in '/'")
    return f"https://{host}{path}"


def parse_url(text: str) -> str:
    """Return the URL 'text' in the normalised form of 'parse_prefix'."""
    host, path = _split_url(text, InvalidUrl)
    return f"https://{host}{path or '/'}"


def _split_url(text: str, error: type[InvalidUrl]) -> tuple[str, str]:
    if "\\" in text:
        raise error(text, "must not contain backslashes")
    if any(char.isspace() or not char.isprintable() for char in text):
        raise error(text, "must not contain whitespace or control characters")
    if "?" in text:
        raise error(text, "must not contain a query")
    if "#" in text:
        raise error(text, "must not contain a fragment")
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError:
        raise error(text, "is not a valid URL") from None
    if parts.scheme != "https":
        raise error(text, "must use https")
    if parts.username is not None:
        raise error(text, "must not contain userinfo")
    try:
        port = parts.port
    except ValueError:
        raise error(text, "port must be 443") from None
    if port not in (None, 443):
        raise error(text, "port must be 443")
    if not parts.hostname:
        raise error(text, "must name a host")
    try:
        ipaddress.ip_address(parts.hostname)
    except ValueError:
        pass
    else:
        raise error(text, "host must be a domain name")
    try:
        host = parts.hostname.encode("idna").decode("ascii")
    except UnicodeError:
        raise error(text, "host is not a valid domain name") from None
    path = parts.path
    if "%2e" in path.lower() or "%2f" in path.lower():
        raise error(text, "path must not encode '.' or '/'")
    if {".", ".."} & set(path.split("/")):
        raise error(text, "path must not contain '.' or '..'")
    return host, path


def _check_name(value: str) -> str:
    if len(value) > _NAME_MAX_LENGTH or not _NAME_PATTERN.fullmatch(value):
        raise InvalidName
    return value


def _check_version(value: str) -> str:
    if not VERSION_PATTERN.fullmatch(value):
        raise InvalidVersion
    return value


Name = typing.Annotated[str, pydantic.AfterValidator(_check_name)]
Version = typing.Annotated[str, pydantic.AfterValidator(_check_version)]
Prefix = typing.Annotated[str, pydantic.AfterValidator(parse_prefix)]


class _Frontmatter(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(strict=True, extra="forbid")

    name: Name
    description: typing.Annotated[
        str, pydantic.Field(min_length=1, max_length=1024)
    ]
    version: Version
    network: list[Prefix] = []


@dataclasses.dataclass(frozen=True)
class Tool:
    """One script's 'main', as the model calls it."""

    name: str
    script: str
    description: str
    is_async: bool
    arguments: pydantic.TypeAdapter[typing.Any]

    @property
    def parameters_schema(self) -> dict[str, typing.Any]:
        return self.arguments.json_schema()


@dataclasses.dataclass(frozen=True)
class Bundle:
    path: pathlib.Path
    name: str
    description: str
    version: str
    network: tuple[str, ...]
    instructions: str
    tools: dict[str, Tool]


@dataclasses.dataclass(frozen=True)
class _Main:
    description: str
    is_async: bool
    arguments: pydantic.TypeAdapter[typing.Any]


def load_bundle(path: pathlib.Path) -> Bundle:
    """Check the skill directory at 'path', raising every failure at once."""
    if not path.is_dir():
        raise BundleError([f"{path}: not a directory"])
    failures: list[str] = []
    files = _check_tree(path, failures)
    frontmatter, instructions = _read_skill_md(path, files, failures)
    mains: dict[str, _Main] = {}
    for rel in files:
        if rel.parts[0] == SCRIPTS_DIRNAME:
            main = _read_script(path, rel, failures)
            if main is not None:
                mains[rel.stem] = main
    if failures or frontmatter is None:
        raise BundleError(failures)
    prefix = frontmatter.name.replace("-", "_")
    return Bundle(
        path=path,
        name=frontmatter.name,
        description=frontmatter.description,
        version=frontmatter.version,
        network=tuple(frontmatter.network),
        instructions=instructions,
        tools={
            script: Tool(
                name=f"{prefix}_{script}",
                script=script,
                description=main.description,
                is_async=main.is_async,
                arguments=main.arguments,
            )
            for script, main in mains.items()
        },
    )


def _is_allowed_file(rel: pathlib.PurePath) -> bool:
    match rel.parts:
        case (name,):
            return name == SKILL_FILENAME
        case (top, _, *_) if top == RESOURCES_DIRNAME:
            return True
        case (top, name) if top == SCRIPTS_DIRNAME:
            return _SCRIPT_PATTERN.fullmatch(name) is not None
    return False


def _is_allowed_dir(rel: pathlib.PurePath) -> bool:
    return rel.parts[0] == RESOURCES_DIRNAME or rel.parts == (SCRIPTS_DIRNAME,)


def _check_tree(root: pathlib.Path, failures: list[str]) -> list[pathlib.Path]:
    """Return the allowed files under 'root', recording every other entry."""
    files = []
    total_bytes = 0
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode) and _is_allowed_dir(rel):
            continue
        if not (stat.S_ISREG(mode) and _is_allowed_file(rel)):
            failures.append(f"{rel.as_posix()}: {_NOT_ALLOWED}")
            continue
        files.append(rel)
        size = path.stat().st_size
        total_bytes += size
        if rel.parts[0] == RESOURCES_DIRNAME:
            if size > limits.MAX_RESOURCE_BYTES:
                failures.append(
                    f"{rel.as_posix()}: more than "
                    f"{limits.MAX_RESOURCE_BYTES} bytes"
                )
            else:
                _read_text(root, rel, failures)
    if len(files) > limits.MAX_ARCHIVE_FILES:
        failures.append(
            f"{len(files)} files: more than {limits.MAX_ARCHIVE_FILES}"
        )
    if total_bytes > limits.MAX_UNPACKED_BYTES:
        failures.append(
            f"{total_bytes} bytes: more than {limits.MAX_UNPACKED_BYTES}"
        )
    return files


def _read_text(
    root: pathlib.Path, rel: pathlib.Path, failures: list[str]
) -> str | None:
    try:
        return (root / rel).read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        failures.append(f"{rel.as_posix()}: not UTF-8 text")
        return None


def _read_skill_md(
    root: pathlib.Path, files: list[pathlib.Path], failures: list[str]
) -> tuple[_Frontmatter | None, str]:
    rel = pathlib.Path(SKILL_FILENAME)
    if rel not in files:
        failures.append(f"{SKILL_FILENAME}: missing")
        return None, ""
    text = _read_text(root, rel, failures)
    if text is None:
        return None, ""
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        failures.append(f"{SKILL_FILENAME}: must start with '---' frontmatter")
        return None, ""
    try:
        end = lines.index("---", 1)
    except ValueError:
        failures.append(f"{SKILL_FILENAME}: frontmatter has no closing '---'")
        return None, ""
    try:
        meta = yaml.safe_load("\n".join(lines[1:end]))
    except (yaml.YAMLError, ValueError) as exc:
        problem = " ".join(str(exc).split())
        failures.append(f"{SKILL_FILENAME}: invalid YAML: {problem}")
        return None, ""
    if not isinstance(meta, dict):
        failures.append(f"{SKILL_FILENAME}: frontmatter must be a mapping")
        return None, ""
    try:
        frontmatter = _Frontmatter.model_validate(meta)
    except pydantic.ValidationError as exc:
        failures.extend(
            f"{SKILL_FILENAME}: {'.'.join(map(str, error['loc']))}: "
            f"{error['msg']}"
            for error in exc.errors()
        )
        return None, ""
    return frontmatter, "\n".join(lines[end + 1 :]).strip()


def _read_script(
    root: pathlib.Path, rel: pathlib.Path, failures: list[str]
) -> _Main | None:
    """Parse one script and, unless it is a helper, read its 'main'."""
    source = _read_text(root, rel, failures)
    if source is None:
        return None
    label = rel.as_posix()
    try:
        tree = ast.parse(source, filename=label)
    except SyntaxError as exc:
        failures.append(f"{label}: line {exc.lineno}: {exc.msg}")
        return None
    if rel.name.startswith("_"):
        return None
    mains = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and node.name == "main"
    ]
    if len(mains) != 1:
        failures.append(f"{label}: define exactly one top-level main()")
        return None
    [main] = mains
    description = ast.get_docstring(main) or ""
    errors = [] if description else ["main() needs a docstring"]
    errors += _main_errors(main)
    fields = _main_fields(main, errors)
    if errors:
        failures.extend(f"{label}: {error}" for error in errors)
        return None
    arguments = typing.TypedDict(rel.stem, fields)  # type: ignore
    return _Main(
        description=description,
        is_async=isinstance(main, ast.AsyncFunctionDef),
        arguments=pydantic.TypeAdapter(
            pydantic.with_config(
                pydantic.ConfigDict(strict=True, extra="forbid")
            )(arguments)
        ),
    )


def _main_errors(main: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    errors = []
    if main.args.posonlyargs:
        errors.append("main() takes no positional-only parameters")
    if main.args.vararg is not None:
        errors.append(f"main() takes no '*{main.args.vararg.arg}'")
    if main.args.kwarg is not None:
        errors.append(f"main() takes no '**{main.args.kwarg.arg}'")
    return errors


def _main_fields(
    main: ast.FunctionDef | ast.AsyncFunctionDef, errors: list[str]
) -> dict[str, typing.Any]:
    """Return the argument types of 'main', recording what fails the subset."""
    args = main.args
    positional = [*args.posonlyargs, *args.args]
    defaults = [None] * (len(positional) - len(args.defaults)) + args.defaults
    params = [
        *zip(positional, defaults, strict=True),
        *zip(args.kwonlyargs, args.kw_defaults, strict=True),
    ]
    fields: dict[str, typing.Any] = {}
    for arg, default in params:
        where = f"main() parameter '{arg.arg}'"
        if arg.annotation is None:
            errors.append(f"{where} needs a type")
            continue
        written = ast.unparse(arg.annotation)
        try:
            annotation = _annotation_type(arg.annotation)
        except UnsupportedAnnotation:
            errors.append(f"{where}: unsupported type '{written}'")
            continue
        if default is None:
            fields[arg.arg] = annotation
            continue
        try:
            value = ast.literal_eval(default)
        except (ValueError, TypeError):
            errors.append(f"{where}: default must be a literal")
            continue
        try:
            pydantic.TypeAdapter(annotation, config=_STRICT).validate_python(
                value
            )
        except pydantic.ValidationError:
            errors.append(
                f"{where}: default {ast.unparse(default)} is not a valid "
                f"'{written}'"
            )
            continue
        fields[arg.arg] = typing.NotRequired[annotation]
    return fields


def _annotation_type(node: ast.expr) -> typing.Any:
    """Return the type an annotation names, within the supported subset."""
    match node:
        case ast.Name(id=name) if name in _SCALAR_TYPES:
            return _SCALAR_TYPES[name]
        case ast.Subscript(value=ast.Name(id="list"), slice=item):
            return types.GenericAlias(list, _annotation_type(item))
        case ast.Subscript(
            value=ast.Name(id="dict"),
            slice=ast.Tuple(elts=[ast.Name(id="str"), item]),
        ):
            return types.GenericAlias(dict, (str, _annotation_type(item)))
        case ast.BinOp(left=item, op=ast.BitOr(), right=ast.Constant(None)):
            return _annotation_type(item) | None
    raise UnsupportedAnnotation
