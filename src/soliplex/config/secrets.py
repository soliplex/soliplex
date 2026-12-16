from __future__ import annotations  # forward refs in typing decls

import dataclasses
import pathlib
import typing

from soliplex import secrets

from . import exceptions as config_exc
from . import interpolation
from . import utils as config_utils

if typing.TYPE_CHECKING:  # avoid an import cycle at runtime
    from . import installation as config_installation

# Defined in 'interpolation'; re-exported here for existing importers.
SECRET_PREFIX = interpolation.SECRET_PREFIX
SECRET_PATTERN = interpolation.SECRET_PATTERN
SECRET_RE = interpolation.SECRET_RE

# ============================================================================
#   Secrets configuration types
# ============================================================================


class NotASecret(ValueError):
    def __init__(self, config_str):
        self.config_str = config_str
        super().__init__(
            f"Config '{config_str}' must be prefixed with 'secret:'"
        )


class SecretSourceKindMismatch(ValueError):
    def __init__(self, found_kind, expected_kind):
        self.found_kind = found_kind
        self.expected_kind = expected_kind
        super().__init__(
            "Secret source kind mismatch: "
            f"found '{found_kind}', expected '{expected_kind}'"
        )


def strip_secret_prefix(config_str: str) -> str:
    if not config_str.startswith(SECRET_PREFIX):
        raise NotASecret(config_str)

    return config_str[len(SECRET_PREFIX) :]


class _BaseSecretSource:
    @classmethod
    def _check_kind(cls, kind):
        if kind not in (None, cls.kind):
            raise SecretSourceKindMismatch(kind, cls.kind)

    @classmethod
    def from_yaml(cls, config_path: pathlib.Path, config_dict: dict):
        try:
            kind = config_dict.pop("kind", None)
            cls._check_kind(kind)
            config_dict["_config_path"] = config_path
            return cls(**config_dict)

        except Exception as exc:
            raise config_exc.FromYamlException(
                config_path,
                f"secret_source:{cls.kind}",
                config_dict,
            ) from exc

    @property
    def as_yaml(self) -> dict:
        return {
            "kind": self.kind,
            "secret_name": self.secret_name,
            **self.extra_arguments,
        }


@dataclasses.dataclass(kw_only=True)
class EnvVarSecretSource(_BaseSecretSource):
    kind: typing.ClassVar[str] = "env_var"
    secret_name: str
    env_var_name: str | None = None

    # Set in '_BaseSecretSource.from_yaml' above
    _config_path: pathlib.Path = None

    # Set by `InstallationConfig.__post_init__`, because the IC instance
    # does not exist yet when our `from_yaml` is called.
    _installation_config: config_installation.InstallationConfig = (
        config_utils.no_repr_no_compare_none()
    )

    def __post_init__(self):
        if self.env_var_name is None:
            self.env_var_name = self.secret_name

    @property
    def extra_arguments(self) -> dict[str, typing.Any]:
        return {"env_var_name": self.env_var_name}


@dataclasses.dataclass(kw_only=True)
class FilePathSecretSource(_BaseSecretSource):
    kind: typing.ClassVar[str] = "file_path"
    secret_name: str
    file_path: str

    # Set in '_BaseSecretSource.from_yaml' above
    _config_path: pathlib.Path = None

    # Set by `InstallationConfig.__post_init__`, because the IC instance
    # does not exist yet when our `from_yaml` is called.
    _installation_config: config_installation.InstallationConfig = (
        config_utils.no_repr_no_compare_none()
    )

    @property
    def extra_arguments(self) -> dict[str, typing.Any]:
        return {"file_path": self.file_path}


@dataclasses.dataclass(kw_only=True)
class SubprocessSecretSource(_BaseSecretSource):
    kind: typing.ClassVar[str] = "subprocess"
    secret_name: str
    command: str
    args: list[str] | tuple[str] = ()

    # Set in '_BaseSecretSource.from_yaml' above
    _config_path: pathlib.Path = None

    # Set by `InstallationConfig.__post_init__`, because the IC instance
    # does not exist yet when our `from_yaml` is called.
    _installation_config: config_installation.InstallationConfig = (
        config_utils.no_repr_no_compare_none()
    )

    @property
    def command_line(self) -> str:
        listed = [self.command, *self.args]
        return " ".join(listed)

    @property
    def extra_arguments(self) -> dict[str, typing.Any]:
        return {"command_line": self.command_line}

    @property
    def as_yaml(self) -> dict:
        return {
            "kind": self.kind,
            "secret_name": self.secret_name,
            "command": self.command,
            "args": list(self.args),
        }


@dataclasses.dataclass(kw_only=True)
class RandomCharsSecretSource(_BaseSecretSource):
    kind: typing.ClassVar[str] = "random_chars"
    secret_name: str
    n_chars: int = 32

    # Set in '_BaseSecretSource.from_yaml' above
    _config_path: pathlib.Path = None

    # Set by `InstallationConfig.__post_init__`, because the IC instance
    # does not exist yet when our `from_yaml` is called.
    _installation_config: config_installation.InstallationConfig = (
        config_utils.no_repr_no_compare_none()
    )

    @property
    def extra_arguments(self) -> dict[str, typing.Any]:
        return {"n_chars": self.n_chars}


SecretSource = (
    EnvVarSecretSource
    | FilePathSecretSource
    | SubprocessSecretSource
    | RandomCharsSecretSource
)


SecretSources = list[SecretSource]


# The two registries a secret source kind lives in. 'SecretConfig
# .from_yaml' parses a 'sources:' entry via the first; 'get_secret'
# resolves it via the second. Both are seeded here with the same four
# built-in kinds; 'meta.secret_sources' and 'meta.secret_getters' add to
# them (or, with a '$$CLEAR$$' marker, replace them wholesale).
SourceClassesByKind = {
    klass.kind: klass
    for klass in [
        EnvVarSecretSource,
        FilePathSecretSource,
        SubprocessSecretSource,
        RandomCharsSecretSource,
    ]
}

SECRET_GETTERS_BY_KIND = {
    EnvVarSecretSource.kind: secrets.get_env_var_secret,
    FilePathSecretSource.kind: secrets.get_file_path_secret,
    SubprocessSecretSource.kind: secrets.get_subprocess_secret,
    RandomCharsSecretSource.kind: secrets.get_random_chars_secret,
}


@dataclasses.dataclass(kw_only=True)
class SecretConfig:
    secret_name: str
    sources: SecretSources = None

    # Set in 'from_yaml' below
    _config_path: pathlib.Path = None

    # Set by `InstallationConfig.__post_init__`, because the IC instance
    # does not exist yet when our `from_yaml` is called.
    _installation_config: config_installation.InstallationConfig = (
        config_utils.no_repr_no_compare_none()
    )

    # Set by 'get_secret' below
    _resolved: str = None
    _resolved_by: SecretSource = config_utils.no_repr_no_compare_none()

    def __post_init__(self):
        if self.sources is None:
            self.sources = [EnvVarSecretSource(secret_name=self.secret_name)]

    @classmethod
    def from_yaml(cls, config_path: pathlib.Path, config: dict | str):
        if isinstance(config, str):
            config_dict = {
                "secret_name": config,
                "sources": [
                    {"kind": "env_var", "env_var_name": config},
                ],
            }
        else:
            config_dict = config

        config_dict["_config_path"] = config_path
        source_configs = config_dict.pop("sources", None)

        sources = []

        for source_config in source_configs:
            source_config["secret_name"] = config_dict["secret_name"]
            source_kind = source_config["kind"]
            source_klass = SourceClassesByKind[source_kind]
            source_inst = source_klass.from_yaml(config_path, source_config)
            sources.append(source_inst)

        config_dict["sources"] = sources

        return cls(**config_dict)

    @property
    def as_yaml(self) -> dict:
        return {
            "secret_name": self.secret_name,
            "sources": [source.as_yaml for source in self.sources],
        }

    @property
    def resolved(self) -> str | None:
        return self._resolved

    @property
    def resolved_by(self) -> SecretSource | None:
        """The source which resolved the secret, or 'None' if unresolved"""
        return self._resolved_by

    @property
    def is_ephemeral(self) -> bool:
        """True if the secret was resolved from a 'random_chars' source

        Such a value changes whenever the process restarts, and differs
        between processes.
        """
        return (
            self._resolved_by is not None
            and self._resolved_by.kind == RandomCharsSecretSource.kind
        )


def get_secret(secret_config: SecretConfig) -> str:
    excs = []
    sources = secret_config.sources
    while secret_config.resolved is None and sources:
        source, *sources = sources
        getter = SECRET_GETTERS_BY_KIND.get(source.kind)
        try:
            # Raised inside the 'try', so a kind whose getter is not
            # registered counts as one failed source rather than a bare
            # 'KeyError' aborting resolution: the chain falls through to
            # the next source, and the miss joins the reported group.
            if getter is None:
                raise secrets.NoGetterForSecretSourceKind(
                    secret_config.secret_name,
                    source.kind,
                )

            secret_config._resolved = getter(source)
            secret_config._resolved_by = source
        except secrets.SecretError as exc:
            excs.append(exc)

    if secret_config.resolved is None:
        raise secrets.SecretSourcesFailed(secret_config.secret_name, excs)

    return secret_config.resolved


def resolve_secrets(secret_configs: list[SecretConfig]) -> None:
    failed_names = []
    excs = []

    for secret_config in secret_configs:
        try:
            get_secret(secret_config)
        except secrets.SecretError as exc:
            failed_names.append(secret_config.secret_name)
            excs.append(exc)

    if failed_names:
        raise secrets.SecretsNotFound(",".join(failed_names), excs)
