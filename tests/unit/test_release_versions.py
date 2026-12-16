"""'soliplex' and 'soliplex-skillkit' release with one version."""

import pathlib
import tomllib

from packaging import requirements

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _project(path):
    with path.open("rb") as f:
        return tomllib.load(f)["project"]


def test_soliplex_pins_its_own_skillkit_version():
    soliplex = _project(ROOT / "pyproject.toml")
    skillkit = _project(ROOT / "skillkit" / "pyproject.toml")
    pins = [
        req
        for req in map(requirements.Requirement, soliplex["dependencies"])
        if req.name == "soliplex-skillkit"
    ]

    assert skillkit["version"] == soliplex["version"]
    assert [str(req.specifier) for req in pins] == [f"=={soliplex['version']}"]
