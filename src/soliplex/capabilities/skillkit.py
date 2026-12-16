"""A published skillkit skill version as a pydantic-ai capability."""

import dataclasses
import typing

from pydantic_ai import capabilities as ai_capabilities
from pydantic_ai import exceptions as ai_exc
from pydantic_ai import tools as ai_tools
from pydantic_ai import toolsets as ai_toolsets

from soliplex.capabilities import filesystem as cap_fs
from soliplex.skillkit import bundle
from soliplex.skillkit import limits
from soliplex.skillkit import runner


class ResourceTooLarge(ai_exc.ModelRetry):
    def __init__(self, path: str):
        super().__init__(
            f"'{path}' has more than {limits.MAX_RESOURCE_BYTES} bytes"
        )


class ResourceNotText(ai_exc.ModelRetry):
    def __init__(self, path: str):
        super().__init__(f"'{path}' is not UTF-8 text")


@dataclasses.dataclass
class SkillkitCapability(ai_capabilities.AbstractCapability[typing.Any]):
    """The instructions, script tools and resources of one skill version.

    'skill' is None when no published version fits the room: the
    capability then offers nothing.
    """

    skill: bundle.Bundle | None = None

    def get_instructions(self) -> str | None:
        return None if self.skill is None else self.skill.instructions

    def get_toolset(self) -> ai_toolsets.AbstractToolset | None:
        if self.skill is None:
            return None
        tools = [self._script_tool(tool) for tool in self.skill.tools.values()]
        if (self.skill.path / bundle.RESOURCES_DIRNAME).is_dir():
            prefix = self.skill.name.replace("-", "_")
            tools.append(
                ai_tools.Tool(
                    self.read_resource, name=f"{prefix}_read_resource"
                )
            )
        return ai_toolsets.FunctionToolset(tools)

    def _script_tool(self, tool: bundle.Tool) -> ai_tools.Tool:
        skill = self.skill
        # Paranoid defence against a "can't get here" condition
        assert skill is not None

        async def run(**arguments: typing.Any) -> typing.Any:
            result = await runner.run_script(
                skill, tool.script, arguments, list(skill.network)
            )
            if result.error is not None:
                return {"error": result.error, "stdout": result.stdout}
            return result.value

        return ai_tools.Tool.from_schema(
            run,
            name=tool.name,
            description=tool.description,
            json_schema=tool.parameters_schema,
        )

    async def read_resource(self, path: str) -> str:
        """Read a resource file of the skill.

        ``path`` is relative to the skill and must point below
        ``resources/``, e.g. ``resources/stations.md``.
        """
        # Paranoid defence against a "can't get here" condition
        assert self.skill is not None
        target = cap_fs.confined(
            self.skill.path, bundle.RESOURCES_DIRNAME, path
        )
        if not target.is_file():
            raise cap_fs.NoSuchResource(path)
        if target.stat().st_size > limits.MAX_RESOURCE_BYTES:
            raise ResourceTooLarge(path)
        try:
            return target.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            raise ResourceNotText(path) from None
