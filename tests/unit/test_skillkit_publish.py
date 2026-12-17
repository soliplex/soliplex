import asyncio
import logging
import pathlib

import httpx
import pytest

from soliplex import loggers
from soliplex import main
from soliplex.config import routing as config_routing
from soliplex.skillkit import auth
from soliplex.skillkit import bundle
from soliplex.skillkit import cli

URL = "http://testserver"
EXAMPLE = (
    pathlib.Path(__file__).parents[2]
    / "skillkit"
    / "examples"
    / "aviation-weather"
)
INSTALLATION = """\
id: "skillkit-publish"
secrets:
  - secret_name: "URL_SAFE_TOKEN_SECRET"
    sources:
      - kind: "random_chars"
  - secret_name: "SESSION_MIDDLEWARE_TOKEN"
    sources:
      - kind: "random_chars"
environment:
  - name: "OLLAMA_BASE_URL"
    value: "http://localhost:11434"
agent_configs:
  - id: "default"
    model_name: "test"
room_paths:
  - "./rooms"
oidc_paths: []
filesystem_skills_paths: []
skillkit_path: "./store"
"""
ROOM = """\
id: "weather"
name: "Weather"
description: "Aviation weather"
agent:
  template_id: "default"
skills:
  skill_configs:
    - kind: "skillkit"
      name: "{name}"
      network_allow: {network}
"""


def _installation(root: pathlib.Path, skill: bundle.Bundle) -> pathlib.Path:
    (root / "rooms" / "weather").mkdir(parents=True)
    (root / "installation.yaml").write_text(INSTALLATION, encoding="utf-8")
    (root / "rooms" / "weather" / "room_config.yaml").write_text(
        ROOM.format(name=skill.name, network=list(skill.network)),
        encoding="utf-8",
    )
    return root / "installation.yaml"


@pytest.mark.asyncio
async def test_publish_to_room(tmp_path, monkeypatch, caplog):
    skill = bundle.load_bundle(EXAMPLE)
    installation_path = _installation(tmp_path / "installation", skill)
    build_dir = tmp_path / "build"
    build_dir.mkdir()
    monkeypatch.chdir(build_dir)
    credentials = tmp_path / "credentials.json"
    monkeypatch.setattr(auth, "credentials_path", lambda: credentials)
    # The app runs without authentication, so any token passes.
    auth.save(URL, auth.Credentials("none", "token", None, None))
    config_routing.register_default_routers()
    app = main.create_app(installation_path, no_auth_mode=True)

    async with app.router.lifespan_context(app) as state:
        # A server copies the lifespan state into each request scope.
        async def app_w_state(scope, receive, send):
            scope["state"] = dict(state)
            await app(scope, receive, send)

        monkeypatch.setattr(
            cli,
            "_client",
            lambda: httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_w_state)
            ),
        )
        room = state["the_installation"]._config.room_configs["weather"]
        skill_config = room.skills.skill_configs[skill.name]
        with caplog.at_level(
            logging.WARNING, logger=loggers.SKILLKIT_LOGGER_NAME
        ):
            assert skill_config._resolve().reason == "skill_missing"

        archive = f"{skill.name}-{skill.version}.zip"
        assert await asyncio.to_thread(cli.main, ["build", str(EXAMPLE)]) == 0
        assert (
            await asyncio.to_thread(
                cli.main, ["publish", archive, "--url", URL]
            )
            == 0
        )

        resolved = skill_config._resolve()

    assert resolved.skill is not None
    assert resolved.skill.version == skill.version
    assert [record.reason for record in caplog.records] == ["skill_missing"]
