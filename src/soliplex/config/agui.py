from __future__ import annotations  # forward refs in typing decls

import dataclasses
import enum
import typing

if typing.TYPE_CHECKING:  # avoid an import cycle at runtime
    import fastapi
    from ag_ui import core as agui_core

    from soliplex import agents

# ============================================================================
#   AGUI feature configuration types
# ============================================================================


class AGUI_FeatureSource(enum.StrEnum):
    CLIENT = "client"
    SERVER = "server"
    EITHER = "either"


@dataclasses.dataclass(kw_only=True)
class AGUI_Feature:
    """Registration of schema and semantics defining a Soliplex AGUI feature

    Features define a contract between the Soliplex client and the Soliplex
    server, describing the schema of a portion of the AG-UI protocol's
    'state' mapping.
    """

    name: str
    """Key within the AG-UI state in which the feature's data is stored"""

    model_klass: type
    """Pydantic model class defining schema for the feature's data"""

    source: AGUI_FeatureSource = AGUI_FeatureSource.EITHER
    """Parties allowed to write to the feature's data in the AG-UI 'state'"""

    @property
    def description(self) -> str:
        schema = self.model_klass.model_json_schema()
        if "description" not in schema:
            return self.model_klass.__name__
        else:
            return schema["description"]

    @property
    def as_yaml(self):
        return {
            "name": self.name,
            "description": self.description,
            "source": str(self.source),
        }

    @property
    def json_schema(self):
        return self.model_klass.model_json_schema()


AGUI_FEATURES_BY_NAME = {
    agui_feature.name: agui_feature
    for agui_feature in [
        # Add features here as needed
    ]
}


class RunInputFixup(typing.Protocol):
    """Functions used to fix up an :class:`agui_core.RunAgentInput` instance

    Fixups must *not* mutate the ``thread_id`` or ``run_id`` of the instance.

    Fixups raise :class:`fastapi.HTTPException` to reject a run.
    """

    def __call__(
        self,
        *,
        run_input: agui_core.RunAgentInput,
        request: fastapi.Request,
        agent_deps: agents.AgentDependencies,
    ) -> agui_core.RunAgentInput: ...


# Fixups registered via metaconfig 'run_input_fixups' group
RUN_INPUT_FIXUPS: list[RunInputFixup] = []
