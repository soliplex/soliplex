"""The 'skillkit' command."""

import argparse
import asyncio
import json
import pathlib
import sys
import zipfile

import httpx

from soliplex.skillkit import auth
from soliplex.skillkit import bundle
from soliplex.skillkit import limits
from soliplex.skillkit import runner


def _load(directory: pathlib.Path) -> bundle.Bundle | None:
    """Return the checked skill in 'directory', or print its failures."""
    try:
        skill = bundle.load_bundle(directory)
        asyncio.run(runner.check_bundle(skill))
    except bundle.BundleError as exc:
        for failure in exc.failures:
            print(failure, file=sys.stderr)
        return None
    return skill


def _check(args: argparse.Namespace) -> int:
    skill = _load(args.directory)
    if skill is None:
        return 1
    print(f"{skill.name} {skill.version}: ok")
    return 0


def _run(args: argparse.Namespace) -> int:
    skill = _load(args.directory)
    if skill is None:
        return 1
    try:
        arguments = json.loads(args.arguments)
    except json.JSONDecodeError:
        arguments = None
    if not isinstance(arguments, dict):
        print("arguments: not a JSON object", file=sys.stderr)
        return 1
    result = asyncio.run(
        runner.run_script(skill, args.script, arguments, list(skill.network))
    )
    sys.stdout.write(result.stdout)
    if result.error is not None:
        print(result.error, file=sys.stderr)
        return 1
    print(json.dumps(result.value, indent=2))
    return 0


def _build(args: argparse.Namespace) -> int:
    skill = _load(args.directory)
    if skill is None:
        return 1
    target = pathlib.Path(f"{skill.name}-{skill.version}.zip")
    if target.resolve().is_relative_to(skill.path.resolve()):
        print(
            f"{target}: inside the skill directory, run build from elsewhere",
            file=sys.stderr,
        )
        return 1
    files = sorted(
        (path for path in skill.path.rglob("*") if path.is_file()),
        key=lambda path: path.as_posix(),
    )
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, path.relative_to(skill.path).as_posix())
    print(target)
    return 0


def _client() -> httpx.AsyncClient:
    # The upload waits for the server's check of the skill.
    return httpx.AsyncClient(
        timeout=httpx.Timeout(30, read=2 * limits.RUN_DEADLINE_SECS)
    )


async def _sign_in(url: str) -> None:
    async with _client() as client:
        await auth.login(client, url)


def _login(args: argparse.Namespace) -> int:
    url = args.url.rstrip("/")
    try:
        asyncio.run(_sign_in(url))
    except (OSError, auth.Failure, httpx.HTTPError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"logged in to {url}")
    return 0


async def _upload(url: str, data: bytes) -> httpx.Response:
    async with _client() as client:
        token = await auth.access_token(client, url)
        return await client.post(
            f"{url}/api/v1/skills",
            content=data,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/zip",
            },
        )


def _details(response: httpx.Response) -> list[str]:
    """Return the 'detail' of a refused upload, one line per failure."""
    try:
        detail = response.json()["detail"]
    except (json.JSONDecodeError, KeyError):
        return [f"{response.url}: HTTP {response.status_code}"]
    return detail if isinstance(detail, list) else [detail]


def _publish(args: argparse.Namespace) -> int:
    url = args.url.rstrip("/")
    try:
        response = asyncio.run(_upload(url, args.archive.read_bytes()))
    except (OSError, auth.Failure, httpx.HTTPError) as exc:
        print(exc, file=sys.stderr)
        return 1
    if response.status_code == 401:
        print(auth.LoginRequired(url, "session expired"), file=sys.stderr)
        return 1
    if not response.is_success:
        for line in _details(response):
            print(line, file=sys.stderr)
        return 1
    published = response.json()
    print(f"{published['name']} {published['version']}: published")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="skillkit",
        description="Check, run, build and publish skillkit skills.",
    )
    commands = parser.add_subparsers(required=True)
    check = commands.add_parser("check", help="check a skill directory")
    check.add_argument("directory", type=pathlib.Path)
    check.set_defaults(command=_check)
    run = commands.add_parser("run", help="run one script of a skill")
    run.add_argument("directory", type=pathlib.Path)
    run.add_argument("script")
    run.add_argument("arguments", nargs="?", default="{}")
    run.set_defaults(command=_run)
    build = commands.add_parser("build", help="zip a checked skill")
    build.add_argument("directory", type=pathlib.Path)
    build.set_defaults(command=_build)
    login = commands.add_parser("login", help="sign in to a server")
    login.add_argument("--url", required=True, help="the server origin")
    login.set_defaults(command=_login)
    publish = commands.add_parser("publish", help="publish a built skill")
    publish.add_argument("archive", type=pathlib.Path)
    publish.add_argument("--url", required=True, help="the server origin")
    publish.set_defaults(command=_publish)
    args = parser.parse_args(argv)
    return args.command(args)
