"""The 'skillkit' command."""

import argparse
import asyncio
import json
import pathlib
import sys
import zipfile

from soliplex.skillkit import bundle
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="skillkit",
        description="Check, run and build skillkit skills.",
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
    args = parser.parse_args(argv)
    return args.command(args)
