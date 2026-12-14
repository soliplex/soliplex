# ============================================================================
#   Exceptions raised during YAML config processing
# ============================================================================


class FromYamlException(ValueError):
    def __init__(self, _config_path, kind: str, config_dict: dict):
        self._config_path = _config_path
        self.kind = kind
        self.config_dict = config_dict

        if config_dict is not None and "_installation_config" in config_dict:
            elide_ic = {"_installation_config": "<elided>"}
            tb_config = config_dict | elide_ic
        else:
            tb_config = config_dict

        super().__init__(
            f"Error in YAML configuration: {_config_path}; "
            f"Kind: {kind}; "
            f"Config: {tb_config}; "
        )


class NoConfigPath(ValueError):
    def __init__(self):
        super().__init__("No '_config_path' set")


class PathNotLocal(ValueError):
    def __init__(self, config_dir, path):
        self.config_dir = config_dir
        self.path = path
        super().__init__(
            f"Path {path!r} resolves outside config directory: {config_dir}"
        )


class NoSuchConfig(ValueError):
    def __init__(self, _config_path):
        self._config_path = _config_path
        super().__init__(f"Config path is not a YAML file: {_config_path}")


class NotADict(ValueError):
    def __init__(self, found):
        self.found = found
        super().__init__(f"YAML did not parse as a dict: {found}")


class ReservedDunderRoomID(ValueError):
    def __init__(self, room_id):
        self.room_id = room_id
        super().__init__(f"Reserved 'dunder' room ID: {room_id!r}")


class HiddenRoomID(ValueError):
    def __init__(self, room_id):
        self.room_id = room_id
        super().__init__(
            f"Room ID may not start with '.': {room_id!r} "
            "(reserved for upload staging)"
        )


class RemovedUploadPathConfig(ValueError):
    def __init__(self):
        super().__init__(
            "'upload_path' is no longer supported; set "
            "'rooms_upload_path' and/or 'threads_upload_path' instead."
        )
