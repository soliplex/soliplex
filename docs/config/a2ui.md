# A2UI Surfaces

A room's agent can show the user an [A2UI](https://a2ui.org/) surface: a
card, a list, a form, rendered by the client with its own widgets. Surfaces
and the user's actions travel over the existing AG-UI run endpoints, in the
shapes `@ag-ui/a2ui-middleware` uses, so an A2UI renderer written for AG-UI
reads them unchanged. The surfaces use A2UI protocol 1.0 and its basic
catalog.

A2UI is a plugin: the
[`soliplex-a2ui`](https://github.com/soliplex/soliplex-a2ui) package,
enabled through [metaconfig](meta.md).

## Enabling A2UI

Install `soliplex-a2ui` (0.2 or later) into the installation's environment,
and register its capability and its run-input fixup:

```yaml
meta:
  agent_capability_types:
    - "soliplex_a2ui.capability.A2UICapability"
  run_input_fixups:
    - func: "soliplex_a2ui.apply_user_action"
```

- `A2UICapability` lets a room's agent generate surfaces (see
  [Generated surfaces](#generated-surfaces)).
- `apply_user_action` turns a user action into a message for the agent
  (see [Wire format](#wire-format)). A room that only shows surfaces built
  by its own tools needs the fixup and not the capability.

## Wire format

- **Server to client.** A surface arrives as an `ACTIVITY_SNAPSHOT` event
  with `activityType: "a2ui-surface"`, `messageId:
  "a2ui-surface-<tool call id>"`, `replace: true`, and
  `content: {"a2ui_operations": [...]}` holding the surface's A2UI
  messages (`createSurface`, `updateComponents`, `updateDataModel`). The
  event is stored with the run's other events.
- **Client to server.** A user action starts the next run, with the action
  in `forwardedProps`:

  ```json
  {"a2uiAction": {"userAction": {
    "name": "bookMeeting",
    "surfaceId": "surface_call_1",
    "sourceComponentId": "submitButton",
    "timestamp": "2026-11-12T11:55:54.653Z",
    "context": {"title": "A2UI review"}
  }}}
  ```

  The `apply_user_action` fixup appends it to the run's messages as a user
  message whose content is `A2UI user action:` followed by the action as
  JSON, and whose `name` is `a2ui_action_context_` followed by a hash of
  the run id. A client can recognise action messages by that name and hide
  them. Any JSON object under `userAction` is forwarded, and its fields
  are not checked.

## Generated surfaces

With `A2UICapability` registered, a room's agent gets a
`generate_a2ui(description, data)` tool:

```yaml
agent:
  template_id: "default_chat"
  capabilities:
    - name: "A2UICapability"
```

- The agent describes the surface in words and passes the values it shows
  as `data`.
- A separate generating agent writes the components. Only it receives the
  catalog (about 29 KB), so the room agent's requests do not grow.
- The surface's data model is `data` exactly as the agent passed it, and
  components bind to it with `{"@path": ...}`.
- Every surface passes `a2ui-core`'s strict validation before it is shown:
  known components with valid properties, unique ids, a `root` component,
  resolvable child references, no cycles. It also passes two checks of
  `soliplex-a2ui`'s own: bindings and function calls use the 1.0 spelling
  (`@path`, `@call`), and no component has two parents. An invalid layout
  is retried. When the retries run out, nothing is shown and the agent is
  told why.
- The generating agent runs on the room agent's model, with its model
  settings, and counts towards the run's usage and usage limits.
- The capability adds instructions to the room agent's system prompt,
  which explain the `A2UI user action:` message. The room's own prompt
  says when to show a surface and how to answer an action.

`kwargs` accepts `max_retries` (default 3) and `model`, a pydantic-ai model
name to generate with instead of the room agent's model. A configured
`model` runs without the room agent's model settings.

A generated surface costs at least one extra model request with the
catalog, and takes noticeably longer than a text answer.

## Surfaces from a tool

A tool can build a surface itself and return it in `ToolReturn.metadata`:

```python
import pydantic_ai
import soliplex_a2ui


async def show_form(ctx: pydantic_ai.RunContext) -> pydantic_ai.ToolReturn:
    components = [...]  # A2UI 1.0 components, one of them 'root'
    operations = soliplex_a2ui.surface_operations(
        f"form_{ctx.tool_call_id}", components, {"name": ""}
    )
    return pydantic_ai.ToolReturn(
        return_value="Showed the form.",
        metadata=[soliplex_a2ui.surface_event(ctx.tool_call_id, operations)],
    )
```

`soliplex_a2ui.examples.name_form` is a complete example.

## Example installation

`soliplex-a2ui`'s `example/` directory is an installation with both
metaconfig entries and two rooms:

- `a2ui`: a tool-built name form, and the agent greeting the user by the
  submitted name.
- `a2ui_generate`: generated cards, tables and forms.

## Clients

The soliplex Flutter frontend draws a run's surfaces under the agent's
reply and sends their actions, in releases after 0.121.1
([soliplex/frontend#766](https://github.com/soliplex/frontend/pull/766)).
The `soliplex-a2ui` repository also has a single-page test client,
`harness/index.html`, which renders a room's surfaces with `@a2ui/lit`.
