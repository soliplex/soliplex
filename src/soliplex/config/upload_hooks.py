"""Configure upload hooks: installation-supplied checks on uploaded files

A hook is an async callable, named by its dotted name, which every file
uploaded to a room or a thread passes through.  'pre_store' hooks run on
the staged file before it is moved into place, and may reject it;
'post_store' hooks run once it is stored, and cannot.

See 'soliplex.upload_hooks' for the hook interface, and
'docs/config/installation.md' ("Upload hooks") for the YAML.
"""

from __future__ import annotations  # forward refs in typing decls

import dataclasses
import enum
import inspect
import typing

from soliplex.config import installation as config_installation
from soliplex.config import interpolation as config_interp

from . import _utils

DEFAULT_UPLOAD_HOOKS_TIMEOUT = 300.0


class UploadHookStage(enum.StrEnum):
    PRE_STORE = "pre_store"
    POST_STORE = "post_store"


class UploadHookOnError(enum.StrEnum):
    REJECT = "reject"
    ALLOW = "allow"


class UploadKind(enum.StrEnum):
    ROOM = "room"
    THREAD = "thread"


ALL_UPLOAD_KINDS = (UploadKind.ROOM, UploadKind.THREAD)


class UploadHookNotCallable(TypeError):
    def __init__(self, name, hook):
        self.name = name
        self.hook = hook
        super().__init__(f"Upload hook {name!r} is not callable: {hook!r}")


class UploadHookTimeoutNotPositive(ValueError):
    def __init__(self, name, timeout):
        self.name = name
        self.timeout = timeout
        super().__init__(
            f"Upload hook timeout must be positive ({name!r}): {timeout!r}"
        )


class UploadHookAppliesToEmpty(ValueError):
    def __init__(self, name):
        self.name = name
        super().__init__(f"Upload hook {name!r} applies to no uploads")


class DuplicateUploadHookName(ValueError):
    def __init__(self, name):
        self.name = name
        super().__init__(f"Duplicate upload hook name: {name!r}")


def _check_timeout(name, timeout):
    if timeout is not None and not timeout > 0:
        raise UploadHookTimeoutNotPositive(name, timeout)


@dataclasses.dataclass(kw_only=True)
class UploadHookConfig:
    """One configured upload hook

    'name'
        identifies the hook in logs, audit records and errors.

    'hook'
        the hook callable, from its dotted name in the YAML.

    'stage'
        'pre_store' (default) or 'post_store'.

    'applies_to'
        which uploads the hook sees:  'room', 'thread', or both (default).

    'timeout'
        seconds the hook may take on one upload;  'None' (default) leaves
        it bounded only by 'UploadHooksConfig.timeout'.

    'on_error'
        what a failing (raising, timing out, or misbehaving) hook means
        for the upload:  'reject' (default) or 'allow'.

    'extra_params'
        keyword arguments passed to the hook, after resolving 'secret:'
        and 'env:' markers in their values.
    """

    name: str
    hook: typing.Callable = config_interp.no_interpolation_field()
    stage: UploadHookStage = UploadHookStage.PRE_STORE
    applies_to: tuple[UploadKind, ...] = ALL_UPLOAD_KINDS
    timeout: float | None = None
    on_error: UploadHookOnError = UploadHookOnError.REJECT
    extra_params: dict[str, typing.Any] = config_interp.both_embedded_field(
        shape=config_interp.ValueShape.MAPPING,
        default_factory=dict,
    )

    # Set by 'InstallationConfig.__post_init__'
    _installation_config: config_installation.InstallationConfig = (
        _utils._no_repr_no_compare_none()
    )

    def __post_init__(self):
        if not callable(self.hook):
            raise UploadHookNotCallable(self.name, self.hook)

        self.stage = UploadHookStage(self.stage)
        self.on_error = UploadHookOnError(self.on_error)
        self.applies_to = tuple(
            UploadKind(kind) for kind in dict.fromkeys(self.applies_to)
        )

        if not self.applies_to:
            raise UploadHookAppliesToEmpty(self.name)

        _check_timeout(self.name, self.timeout)

    @classmethod
    def from_yaml(cls, yaml_config: dict):
        yaml_config = dict(yaml_config)
        yaml_config["hook"] = _utils._from_dotted_name(yaml_config["hook"])

        if "applies_to" in yaml_config:
            applies_to = yaml_config["applies_to"]

            if isinstance(applies_to, str):
                applies_to = [applies_to]

            yaml_config["applies_to"] = tuple(applies_to)

        return cls(**yaml_config)

    @property
    def as_yaml(self) -> dict:
        result = {
            "name": self.name,
            "hook": _utils._dotted_name(self.hook),
            "stage": str(self.stage),
            "applies_to": [str(kind) for kind in self.applies_to],
            "on_error": str(self.on_error),
        }

        if self.timeout is not None:
            result["timeout"] = self.timeout

        if self.extra_params:
            result["extra_params"] = self.extra_params

        return result

    @property
    def needs_iconfig(self) -> bool:
        """Does the hook take the installation config as a keyword?"""
        argspec = inspect.getfullargspec(self.hook)
        return "installation_config" in argspec.kwonlyargs

    @property
    def resolved_extra_params(self) -> dict[str, typing.Any]:
        return config_interp.resolve_field(self, "extra_params")

    def applies(self, stage: UploadHookStage, kind: UploadKind) -> bool:
        return self.stage == stage and kind in self.applies_to


@dataclasses.dataclass(kw_only=True)
class UploadHooksConfig:
    """The installation's upload hooks

    'timeout'
        seconds all the 'pre_store' hooks together may take on one upload.
        Past it, the upload is refused whatever the running hook's
        'on_error' says.

    'hooks'
        the hooks, run in this order.
    """

    timeout: float = DEFAULT_UPLOAD_HOOKS_TIMEOUT
    hooks: list[UploadHookConfig] = _utils._default_list_field()

    def __post_init__(self):
        _check_timeout("<all>", self.timeout)

        seen = set()

        for hook_config in self.hooks:
            if hook_config.name in seen:
                raise DuplicateUploadHookName(hook_config.name)

            seen.add(hook_config.name)

    @classmethod
    def from_yaml(cls, yaml_config: dict):
        yaml_config = dict(yaml_config)
        yaml_config["hooks"] = [
            UploadHookConfig.from_yaml(hook_yaml)
            for hook_yaml in yaml_config.get("hooks", ())
        ]
        return cls(**yaml_config)

    @property
    def as_yaml(self) -> dict:
        return {
            "timeout": self.timeout,
            "hooks": [hook_config.as_yaml for hook_config in self.hooks],
        }

    def hooks_for(
        self,
        stage: UploadHookStage,
        kind: UploadKind,
    ) -> list[UploadHookConfig]:
        """The hooks to run, in order, for one stage of one kind of upload"""
        return [
            hook_config
            for hook_config in self.hooks
            if hook_config.applies(stage, kind)
        ]
