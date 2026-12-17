# AI Skills

Soliplex loads instruction-only [Agent Skills](https://agentskills.io/)
as native Pydantic AI capabilities.

See:

- [Agent Skills specification](https://agentskills.io/specification)

Filesystem-based skills are loaded from directories containing a
`SKILL.md` specification file.

## Configuring Filesystem Skill Search Paths

At the installation level, define the directories to be searched for
`SKILL.md` spec files using the
[`filesystem_skills_paths` entry](installation.md#filesystem-skill-paths)
in the installation configuration file.

Discovered filesystem skills can be queried using the
`InstallationConfig.available_filesystem_skill_configs` attribute.

## Selecting Available Skills

All discovered skills are enabled by default. To restrict an installation
to selected skills, use the
[`skill_configs` stanza](installation.md#selecting-skill-configurations)
in the installation configuration file.

## Configuring Room-Specific Skills

Soliplex also provides native capability configuration types for RAG and
sandbox execution. Because these capabilities require
room-specific parameters, they are defined using the
[`skill_configs` stanza](rooms.md#skill-configuration)
of the room configuration's `skills` entry.

### `bwrap_sandbox`

```yaml
skills:
  skill_configs:
    - kind: "bwrap_sandbox"
      environment: "pandas-only"
      execution_timeout_seconds: 60.0
      max_output_chars: 20000
```

- `environment` (optional, default `bare`) -- the sandbox environment every
  execution in this room runs in, named after a subdirectory of the
  installation's
  [`environments_path`](installation.md#sandbox-configuration). The model
  does not select it.

- `execution_timeout_seconds` (optional, default `30.0`) -- how long one
  execution may run before it is cut off.

- `max_output_chars` (optional, default `10000`) -- how much of each of an
  execution's output streams reaches the model. Output past it is truncated.
  Where the model is told to put the rest depends on the installation's
  [`workdirs_path`](installation.md#sandbox-configuration): a file under
  `/sandbox/work` when that workspace persists, and a printed summary when
  it does not.

- `volumes` (optional) -- extra host directories to mount, keyed by the name
  they take under `/sandbox/volumes`:

  ```yaml
      volumes:
        reference:
          host_path: /srv/reference
          writable: false
  ```

### `skillkit`

A [skillkit skill](../skillkit.md) is a versioned bundle of instructions,
resources and Python scripts, published by its author to the installation's
[skillkit store](installation.md#skillkit-store). Its scripts run in a
Monty sandbox and reach the network only through `soliplex.http`.

```yaml
skills:
  skill_configs:
    - kind: "skillkit"
      name: "aviation-weather"
      version: "1.2.0"
      network_allow:
        - "https://aviationweather.gov/api/data/"
      defer_loading: true
```

- `name` (required) -- the skill's name in the store.

- `version` (optional) -- pins the room to one published version.

- `network_allow` (optional, default empty) -- the URL prefixes granted
  by the room. A version is used only when each prefix in its `network`
  list lies under one of these.

- `defer_loading` (optional, default `true`) -- see
  [Deferred Loading](rooms.md#deferred-loading).

The room loads whether or not the skill is in the store. Each request
picks a version:

- Without a pin, the highest version whose `network` lies inside
  `network_allow`. A newly published version takes effect on the next
  request, with no reload.
- With a pin, that version, or none when it is missing or its `network`
  goes beyond `network_allow`.

A higher version skipped for its `network`, and a skill left with no
version, are logged as warnings on the `soliplex.skillkit` logger. With no
version the skill contributes no tools and no instructions.
[`soliplex-cli audit rooms`](../server/cli.md#audit-rooms) reports both
cases and exits `1`.

The model gets the body of the version's `SKILL.md` as instructions, one
tool per script, and a `<skill>_read_resource` tool when the version has
resources.

A room enabling a skillkit skill keeps its other tools. Text from the
skill, or from an API it is granted, can steer every other tool in the
same room.

Users publish skills once an admin adds them with
[`soliplex-cli skill-authors add`](../server/cli.md#skill-authors-add).
