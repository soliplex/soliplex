"""The 'skillkit' command."""

import argparse
import asyncio
import pathlib
import sys

from soliplex.skillkit import bundle
from soliplex.skillkit import runner


def _check(args: argparse.Namespace) -> int:
    try:
        skill = bundle.load_bundle(args.directory)
        asyncio.run(runner.check_bundle(skill))
    except bundle.BundleError as exc:
        for failure in exc.failures:
            print(failure, file=sys.stderr)
        return 1
    print(f"{skill.name} {skill.version}: ok")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="skillkit",
        description="Check skillkit skills.",
    )
    commands = parser.add_subparsers(required=True)
    check = commands.add_parser("check", help="check a skill directory")
    check.add_argument("directory", type=pathlib.Path)
    check.set_defaults(command=_check)
    args = parser.parse_args(argv)
    return args.command(args)
