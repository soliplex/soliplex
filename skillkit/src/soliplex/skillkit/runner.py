"""Monty sessions for skill scripts."""

import ast
import asyncio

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
            async with pydantic_monty.AsyncMonty(
                request_timeout=limits.TURN_TIMEOUT_SECS,
                max_checkouts_per_worker=1,
            ) as pool:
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
