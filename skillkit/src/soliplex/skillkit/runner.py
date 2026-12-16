"""Monty sessions for skill scripts."""

import ast
import asyncio
import dataclasses
import json
import typing

import pydantic
import pydantic_monty

from soliplex.skillkit import bundle
from soliplex.skillkit import http
from soliplex.skillkit import limits

LIMITS: pydantic_monty.ResourceLimits = {
    "max_feed_duration_secs": limits.FEED_DURATION_SECS,
    "max_memory": limits.MAX_HEAP_BYTES,
    "max_suspensions": limits.MAX_SUSPENSIONS,
    "max_recursion_depth": limits.MAX_RECURSION_DEPTH,
    "max_total_sleep_secs": limits.MAX_SLEEP_SECS,
}
OS_POLICY: pydantic_monty.OSPolicy = {"sleep": "zero"}
_ARGUMENTS = "__soliplex_arguments__"


@dataclasses.dataclass(frozen=True)
class RunResult:
    """The value a script's 'main' returned, or the error ending its run."""

    value: typing.Any = None
    error: str | None = None
    stdout: str = ""


class _NotCallable(RuntimeError):
    def __init__(self):
        super().__init__(
            "helpers and 'http' are not callable at the top level"
        )


def _not_callable(*args: object, **kwargs: object) -> None:
    raise _NotCallable


async def check_bundle(skill: bundle.Bundle) -> None:
    """Type-check every script and helper of 'skill' in Monty."""
    scripts = sorted((skill.path / bundle.SCRIPTS_DIRNAME).glob("*.py"))
    sources = {path.name: path.read_text(encoding="utf-8") for path in scripts}
    modules = _check_modules(sources)
    failures: list[str] = []
    try:
        async with asyncio.timeout(limits.RUN_DEADLINE_SECS):
            async with _pool() as pool:
                for name, source in sources.items():
                    failures += await _check_script(
                        pool, name, source, modules
                    )
    except TimeoutError:
        failures.append(
            f"{bundle.SCRIPTS_DIRNAME}: type check took more than "
            f"{limits.RUN_DEADLINE_SECS} s"
        )
    if failures:
        raise bundle.BundleError(failures)


async def run_script(
    skill: bundle.Bundle,
    script: str,
    arguments: dict[str, typing.Any],
    network: list[str],
) -> RunResult:
    """Call 'main' of 'script' with 'arguments' in a worker of its own."""
    tool = skill.tools.get(script)
    if tool is None:
        return RunResult(error=f"no script {script!r}")
    try:
        tool.arguments.validate_python(arguments)
    except pydantic.ValidationError as exc:
        return RunResult(
            error="; ".join(
                f"argument {'.'.join(map(str, error['loc']))!r}: "
                f"{error['msg']}"
                for error in exc.errors()
            )
        )
    scripts = skill.path / bundle.SCRIPTS_DIRNAME
    source = (scripts / f"{script}.py").read_text(encoding="utf-8")
    call = f"main(**{_ARGUMENTS})"
    if tool.is_async:
        call = f"await {call}"
    host = http.HttpHost(network=network)
    modules = {
        "soliplex": pydantic_monty.ExternalModule(
            {"http": pydantic_monty.ExternalModule({"get": host.get})}
        )
    }
    stdout = pydantic_monty.CollectString(max_bytes=limits.MAX_STDOUT_BYTES)
    try:
        with pydantic_monty.MountDir(
            host_path=scripts, virtual_path="/scripts", mode="read-only"
        ) as mount:
            async with (
                asyncio.timeout(limits.RUN_DEADLINE_SECS),
                _pool() as pool,
                pool.checkout(
                    script_name=f"{script}.py",
                    limits=LIMITS,
                    os_policy=OS_POLICY,
                    external_modules=modules,
                ) as session,
            ):
                await session.feed_run(
                    source, mount=mount, print_callback=stdout
                )
                value = await session.feed_run(
                    call,
                    inputs={_ARGUMENTS: arguments},
                    mount=mount,
                    print_callback=stdout,
                )
    except TimeoutError:
        error = f"run took more than {limits.RUN_DEADLINE_SECS} s"
    except pydantic_monty.MontyError as exc:
        error = " ".join(str(exc).splitlines())
    else:
        error = _return_value_error(value)
    if error is not None:
        return RunResult(error=error, stdout=stdout.output)
    return RunResult(value=value, stdout=stdout.output)


def _return_value_error(value: typing.Any) -> str | None:
    try:
        encoded = json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as exc:
        return f"return value: {exc}"
    if len(encoded) > limits.MAX_RETURN_BYTES:
        return (
            f"return value: more than {limits.MAX_RETURN_BYTES} bytes of JSON"
        )
    return None


def _pool() -> pydantic_monty.AsyncMonty:
    return pydantic_monty.AsyncMonty(
        request_timeout=limits.TURN_TIMEOUT_SECS, max_checkouts_per_worker=1
    )


def _check_modules(
    sources: dict[str, str],
) -> dict[str, pydantic_monty.ExternalModule]:
    # The checker does not see mounted files, so each helper is a module
    # whose stubs are its source and whose names cannot be called.
    soliplex_http = pydantic_monty.ExternalModule(
        {"get": _not_callable}, stubs=http.STUBS
    )
    modules = {
        "soliplex": pydantic_monty.ExternalModule(
            {"http": soliplex_http}, stubs=""
        )
    }
    for name, source in sources.items():
        if name.startswith("_"):
            modules[name.removesuffix(".py")] = pydantic_monty.ExternalModule(
                dict.fromkeys(_top_level_names(source), _not_callable),
                stubs=source,
            )
    return modules


def _top_level_names(source: str) -> list[str]:
    names = []
    for node in ast.parse(source).body:
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                names.append(node.name)
            case ast.Assign(targets=targets):
                names += [
                    name.id
                    for target in targets
                    for name in ast.walk(target)
                    if isinstance(name, ast.Name)
                    and isinstance(name.ctx, ast.Store)
                ]
            case ast.AnnAssign(target=ast.Name(id=name)):
                names.append(name)
    return names


async def _check_script(
    pool: pydantic_monty.AsyncMonty,
    name: str,
    source: str,
    modules: dict[str, pydantic_monty.ExternalModule],
) -> list[str]:
    try:
        async with pool.checkout(
            script_name=name,
            limits=LIMITS,
            type_check=True,
            type_check_format="concise",
            os_policy=OS_POLICY,
            external_modules=modules,
        ) as session:
            await session.feed_run(
                source,
                print_callback=pydantic_monty.CollectString(
                    max_bytes=limits.MAX_STDOUT_BYTES
                ),
            )
    except pydantic_monty.MontyTypingError as exc:
        return [
            f"{bundle.SCRIPTS_DIRNAME}/{line}"
            for line in str(exc).splitlines()
            if line
        ]
    except pydantic_monty.MontyError as exc:
        message = " ".join(str(exc).splitlines())
        return [f"{bundle.SCRIPTS_DIRNAME}/{name}: {message}"]
    return []
