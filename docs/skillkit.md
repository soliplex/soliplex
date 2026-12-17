# Skillkit Skills

A skillkit skill is a versioned bundle of instructions, resources and
Python scripts. Its author publishes each version to a running Soliplex
server, and an admin enables the skill in rooms. Each script becomes a
tool the model can call. Scripts run in Monty (`pydantic-monty`), a
sandboxed Python interpreter, never as Python on the server host, and
they reach the network only through `soliplex.http`.

This page is for authors. Admins configure rooms through the
[`skillkit` skill kind](config/skills.md#skillkit).

The `soliplex-skillkit` package provides the `skillkit` command:

```bash
uv tool install soliplex-skillkit
```

`skillkit/examples/aviation-weather/` in the Soliplex repository is a
complete skill.

## Layout

```text
aviation-weather/
  SKILL.md
  resources/
    flight-categories.md
  scripts/
    metar.py
    taf.py
    _api.py
```

- `SKILL.md` (required): frontmatter, then instructions to the model.
- `resources/` (optional): UTF-8 text files of at most 256 KiB each, at
  any depth. The model reads them through the `<skill>_read_resource`
  tool.
- `scripts/*.py`: one tool per script. A script name is lowercase
  letters, digits and `_`, starting with a letter or with `_` and a
  letter. A script whose name starts with `_` is a helper module, not a
  tool.

Any other file, a subdirectory of `scripts/`, or a symlink fails the
check. A skill holds at most 256 files and 16 MiB in total.

## `SKILL.md`

```markdown
---
name: aviation-weather
description: >-
  Current observations (METAR), forecasts (TAF) and airport facts from the
  NOAA Aviation Weather Center (aviationweather.gov) for ICAO airport codes.
version: 1.2.0
network:
  - https://aviationweather.gov/api/data/
---

# Aviation weather

Use these tools when the user asks about ...
```

- `name`: lowercase letters, digits and single hyphens, at most 64
  characters.
- `description`: at most 1024 characters.
- `version`: `MAJOR.MINOR.PATCH`. Each part is `0` or digits without a
  leading zero. Versions compare as integers, so `1.10.0` is newer than
  `1.9.0`.
- `network` (optional): the URL prefixes open to the scripts. Each
  prefix is `https`, names a domain on port 443, and ends in `/`. A
  prefix holds no query, fragment, userinfo, `.` or `..` segment.

The body after the frontmatter is the skill's instructions to the model.

## Scripts

A tool script defines one top-level `main`, sync or `async`, with a
docstring and a type on every parameter:

```python
from _api import check_station
from _api import response_text

from soliplex import http

API = "https://aviationweather.gov/api/data/metar"


async def main(stations: list[str], hours: int = 1) -> list[str]:
    """Latest raw METAR observations for ICAO airport codes."""
    ids = ",".join(check_station(s) for s in stations)
    resp = await http.get(API, {"ids": ids, "format": "raw", "hours": hours})
    return [line for line in response_text(resp).splitlines() if line]
```

- The tool is named after the skill and the script, with `-` turned into
  `_`: `scripts/metar.py` of `aviation-weather` is
  `aviation_weather_metar`. The docstring is the tool's description.
- Parameter types are `str`, `int`, `float`, `bool`, `list[T]`,
  `dict[str, T]` and `T | None`, nested. A default must be a literal of
  its parameter's type. `main` takes no positional-only parameters, no
  `*args` and no `**kwargs`.
- The return value must encode as JSON, in at most 64 KiB.
- A script imports helper names without a leading underscore from its
  helper modules, as `from _api import check_station`.
- Top-level code defines names only. It calls no helper and no
  `http.get`.

Scripts run in Monty, which implements a subset of Python and its
standard library. `skillkit check` type-checks every script and helper
against that subset and against the `soliplex.http` stubs.

A script that raises, or breaks a limit, returns
`{"error": ..., "stdout": ...}` to the model. A script that succeeds
returns its value, and its stdout is dropped.

## `soliplex.http`

```python
from soliplex import http

resp = await http.get(url, params={"ids": "KORD", "hours": 2})
resp["status"], resp["url"], resp["content_type"], resp["text"]
```

`http.get` is the only host function. It fetches a URL under one of the
skill's `network` prefixes and returns the status, the URL, the content
type and the body as text. It refuses:

- a URL outside the prefixes
- a URL with a query string (query values go in `params`, as `str`,
  `int`, `float` or `bool`)
- a host with any address that is not global, such as a private,
  loopback or link-local address
- a response with a content encoding other than `identity`
- a response body over 2 MiB

Redirects are returned, not followed. Requests carry no credentials, and
there is no `POST`.

In a room, a version is used only when each of its `network` prefixes
lies under a prefix in the room's `network_allow`. The room skips any
other version, so a new version needing more network waits for an admin
to grant it.

## Limits

The same limits apply to `skillkit run` and to the server.

| Limit | Value |
| --- | --- |
| Run time | 60 s |
| Sandbox execution time, not counting `http.get` | 5 s |
| Heap | 64 MiB |
| Recursion depth | 200 |
| `http.get` calls per run | 20 |
| `http.get` timeout | 10 s |
| `http.get` response body | 2 MiB |
| stdout | 64 KiB |
| Return value | 64 KiB of JSON |
| Resource file | 256 KiB of UTF-8 |

A sleep returns at once.

## The `skillkit` CLI

```bash
skillkit check aviation-weather/
```

Checks the layout, the frontmatter and every script, as the server does
on upload. Prints `aviation-weather 1.2.0: ok`, or each
failure on stderr and exits `1`.

```bash
skillkit run aviation-weather/ metar '{"stations": ["KORD"]}'
```

Runs one script's `main` locally in Monty with the JSON object as its
arguments, under the limits above. `http.get` makes real requests,
allowed by the skill's own `network`. Prints the script's stdout, then
the return value as JSON, or the error on stderr with exit status `1`.

```bash
skillkit build aviation-weather/
```

Checks the skill, then writes `aviation-weather-1.2.0.zip` to the current
directory, which must be outside the skill.

```bash
skillkit login --url https://soliplex.example.com
```

Signs in through the server's identity provider with the OAuth device
authorization grant. It asks for a provider when the server offers
several, then prints a URL and a code to enter in a browser. The
provider's `client_id` must name a public client that allows the device
grant. Tokens are saved
in `$XDG_CONFIG_HOME/soliplex-skillkit/credentials.json` (default
`~/.config`), or `%APPDATA%\soliplex-skillkit\credentials.json` on
Windows, keyed by server URL.

```bash
skillkit publish aviation-weather-1.2.0.zip --url https://soliplex.example.com
```

Uploads the archive to `POST /api/v1/skills` and prints
`aviation-weather 1.2.0: published`. It refreshes an expiring access
token and never prompts. When the session has expired it exits with
`session expired, run: skillkit login --url <server>`. The server
refuses an upload with:

- `403` when the user is not a skill author, or another author owns the
  skill name
- `413` when the archive is over 20 MiB
- `409` when the version is already published
- `422` when the skill fails a check, listing each failure

## Publishing

An admin makes a user a skill author with
[`soliplex-cli skill-authors add`](server/cli.md#skill-authors-add). The
first author to publish a skill name owns it. Later versions of that name
come from the same author or from an admin.

A published version never changes. A fix ships as a new version, and
there is no way to withdraw one. Rooms without a pin use the newest
version that fits their `network_allow` from the next request on.
