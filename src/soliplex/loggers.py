from __future__ import annotations

import enum
import logging
import typing

# from soliplex import authn

SOLIPLEX_LOGGER_NAME = "soliplex"

AGUI_GET_THREADS = "get agui threads"
AGUI_GET_ROOM = "get room agui"
AGUI_GET_ROOM_THREAD = "get room agui thread"
AGUI_GET_ROOM_THREAD_RUN = "get room agui thread run"
AGUI_GET_ROOM_THREAD_RUN_USAGE = "get room agui thread run usage"
AGUI_POST_ROOM = "post room agui"
AGUI_POST_ROOM_THREAD = "post room agui thread"
AGUI_POST_ROOM_THREAD_META = "post room agui thread meta"
AGUI_DELETE_ROOM_THREAD = "delete room agui thread"
AGUI_POST_ROOM_THREAD_RUN = "post room agui thread run"
AGUI_POST_ROOM_THREAD_RUN_META = "post room agui thread run meta"
AGUI_GET_ROOM_THREAD_RUN_FEEDBACK = "get room agui thread run feedback"
AGUI_POST_ROOM_THREAD_RUN_FEEDBACK = "post room agui thread run feedback"
AGUI_POST_RECENT_FEEDBACK = "post recent agui feedback"
AGUI_POST_RECENT_ROOM_FEEDBACK = "post recent room agui feedback"
AGUI_POST_RECENT_USER_FEEDBACK = "post recent room user feedback"
AGUI_POST_REVIEW_RECENT_FEEDBACK = "post review recent agui feedback"
AGUI_POST_RESOLVE_RECENT_FEEDBACK = "post resolve recent agui feedback"
AGUI_POST_ROOM_THREAD_LABELS = "post room agui thread labels"

LABELS_LOGGER_NAME = "soliplex.labels"
LABELS_GET = "get labels"
LABELS_POST = "post label"
LABELS_POST_LABEL = "post label update"
LABELS_DELETE_LABEL = "delete label"

# Structured attributes go to the record's 'extra', which the console
# handler does not render, so these carry the host in the message text
# itself: an operator reading a terminal has to be told what to go and
# check. A base URL is configuration, not user input.
CONTEXT_TOKENIZE_UNREADABLE = "unreadable /tokenize body from provider at %s"
INSTALLATION_CONFIG_WARNING = (
    "%s while loading the installation configuration: %s"
)

UPLOADS_GET_ROOM = "uploads get room"
UPLOADS_GET_ROOM_FILE = "uploads get room file"
UPLOADS_GET_ROOM_THREAD = "uploads get room thread"
UPLOADS_GET_ROOM_THREAD_FILE = "uploads get room thread file"
UPLOADS_POST_ROOM = "uploads post room"
UPLOADS_DELETE_ROOM_FILE = "uploads delete room file"
UPLOADS_POST_ROOM_THREAD = "uploads post room thread"
UPLOADS_POST_ROOM_STORE_FAILED = "uploads post room store failed"
UPLOADS_POST_ROOM_THREAD_STORE_FAILED = "uploads post room thread store failed"
UPLOADS_PARTIAL_NOT_REMOVED = "partial upload file not removed: %s"
UPLOADS_PROMOTE_CROSS_DEVICE = (
    "upload staging is on another filesystem than %s: copying it in"
)
UPLOADS_STAGING_SWEPT = "removed %d stale staged upload(s) from %s"
UPLOADS_STAGING_SWEEP_FAILED = "could not sweep upload staging directory %s"
UPLOADS_HOOK_REJECTED = "upload rejected by hook"
UPLOADS_HOOK_FAILED = "upload hook failed"
UPLOADS_HOOK_FAILURE_ALLOWED = "upload hook failed: upload allowed"
UPLOADS_HOOKS_DEADLINE_EXCEEDED = "upload hooks exceeded their overall timeout"
UPLOADS_POST_STORE_HOOK_FAILED = "upload post-store hook failed"

WORKDIRS_GET_ROOM_THREAD = "workdirs get room thread"
WORKDIRS_GET_ROOM_THREAD_FILE = "workdirs get room thread file"

AUTHN_BAD_REQUEST = "authn bad request"
AUTHN_CONSENT_CANCELLED = "unlisted frontend origin: sign-in cancelled"
AUTHN_CONSENT_CONFIRMED = "unlisted frontend origin: sign-in confirmed"
AUTHN_CONSENT_INVALID = "unlisted frontend origin: invalid confirmation"
AUTHN_CONSENT_REQUESTED = "unlisted frontend origin: confirmation requested"
AUTHN_CONSENT_TEMPLATE_FAILED = "consent template failed to render"
AUTHN_NO_RETURN_TO = "no return_to stored in session"
AUTHN_UNLISTED_ORIGIN_DENIED = "unlisted frontend origin denied"
AUTHN_LOGGER_NAME = "soliplex.authn"
AUTHN_UNKNOWN_AUTHSYSTEM = "unknown auth system"
AUTHN_NO_AUTH_MODE = "system in no-auth mode"

AUTHN_JWT_NOT_SET = "JWT not set"
AUTHN_JWT_VALID = "JWT validation succeeded"
AUTHN_JWT_INVALID = "JWT validation failed"

AUTHN_JWT_PARSE_INVALID_ISS = "jwt-parse-inv-iss"
AUTHN_JWT_PARSE_INVALID_SIG = "jwt-parse-inv-sig"
AUTHN_JWT_PARSE_REQUIRED_CLAIM = "jwt-parse-req-claim"
AUTHN_JWT_PARSE_EXPIRED_SIG = "jwt-parse-exp-sig"
AUTHN_JWT_PARSE_OTHER = "jwt-parse-other"

AUTHN_JWT_BIND_AZP = "jwt-bind-azp"
AUTHN_JWT_BIND_CLIENT_ID = "jwt-bind-client-id"
AUTHN_JWT_BIND_CLIENT_MISMATCH = "jwt-bind-client-mismatch"
AUTHN_JWT_BIND_CLAIM = "jwt-bind-claim"

AUTHN_GET_LOGIN = "get login"
AUTHN_GET_LOGIN_SYSTEM = "get login system"
AUTHN_GET_AUTH_SYSTEM = "get auth system"
AUTHN_GET_USER_INFO = "get user info"
AUTHN_GET_USER_CLAIMS = "get user claims"
AUTHN_GET_USER_CLAIMS_FAILED = "get user claims failed"
AUTHN_COOKIE_NOT_SET = "authn cookie not set"
AUTHN_COOKIE_INVALID = "authn cookie invalid"
AUTHN_COOKIE_BAD_SIGNATURE = "authn cookie bad signature"
AUTHN_COOKIE_BAD_ENVELOPE = "authn cookie bad envelope"
AUTHN_COOKIE_EXPIRED = "authn cookie expired"
AUTHN_COOKIE_UNKNOWN_IDP = "authn cookie unknown idp"
AUTHN_COOKIE_TOO_LARGE = "authn cookie too large"
AUTHN_COOKIE_TEMPLATE_FAILED = "authn cookie error template failed"
AUTHN_COOKIE_LOGOUT = "authn cookie logout"
AUTHN_SERVICE_TOKEN_INVALID = "service token invalid"
AUTHN_SERVICE_TOKEN_BAD_SIGNATURE = "service token bad signature"
AUTHN_SERVICE_TOKEN_BAD_ENVELOPE = "service token bad envelope"
AUTHN_SERVICE_TOKEN_EXPIRED = "service token expired"

AUTHZ_LOGGER_NAME = "soliplex.authz"
AUTHZ_FILTERING_ROOMS = "filtering rooms for user"
AUTHZ_NOT_FILTERING_ROOMS = "no authz policy, not filtering rooms"
AUTHZ_ADMIN_ACCESS_REQUIRED = "admin access required"
AUTHZ_GET_ROOM_POLICY = "get room policy"
AUTHZ_POST_ROOM_POLICY = "post room policy"
AUTHZ_DELETE_ROOM_POLICY = "delete room policy"
AUTHZ_GET_INSTALLATION_AUTHZ = "get installation authz"
AUTHZ_GET_USER_AUTHZ = "get user authz"
AUTHZ_GET_JSONPATH_FUNCTIONS = "get jsonpath functions"
AUTHZ_ROOM_ALLOW_WRITE_REQUIRED = "room allow write required"
AUTHZ_STALE_ADMIN_ENTRY = "stale admin entry json_path skipped"
AUTHZ_STALE_ACL_ENTRY = "stale ACL entry json_path"

INST_GET_INSTALLATION_INFO = "get installation info"

INST_GET_INSTALLATION = "get installation"
INST_GET_INSTALLATION_VERSIONS = "get installation versions"
INST_SUBPROCESS_PIP = "subprocess pip failed"
INST_GET_INSTALLATION_PROVIDERS = "get installation providers"
INST_GET_INSTALLATION_GIT_METADATA = "get installation git metadata"
INST_GET_INSTALLATION_IDENTITY = "get installation identity"
INST_NO_INSTALLATION_IDENTITY = "installation identity not configured"
INST_POST_RELOAD_ROOMS = "installation reload rooms"
INST_RELOAD_ROOMS_MULTI_WRITER = (
    "room configs reload unsupported with multiple workers: restart"
    " the server to reload"
)

LOG_INGEST_INGEST_LOGS = "ingest logs"
LOG_INGEST_PAYLOAD_TOO_BIG = "payload too big"

QUIZ_GET_QUIZ = "get quiz"
QUIZ_UNKNOWN_QUIZ_ID = "unknown quiz id"
QUIZ_POST_QUIZ_QUESTION = "post quiz question"
QUIZ_UNKNOWN_QUESTION_UUID = "unknown question UUID"

ROOM_GET_ROOMS = "get rooms"
ROOM_GET_ROOM = "get room"
ROOM_GET_ROOM_BG_IMAGE = "get room bg image"
ROOM_BG_IMAGE_NOT_LOCAL = "room bg image not local"
ROOM_GET_ROOM_MCP_TOKEN = "get room mcp token"
ROOM_GET_ROOM_DOCUMENTS = "get room documents"
ROOM_GET_CHUNK_VISUALIZATION = "get chunk_visualization"
ROOM_GET_SEARCH = "get search"
ROOM_UNKNOWN_ROOM_ID = "unknown room id"
ROOM_CHUNK_IMAGES_NOT_AVAILALBE = "chunk images not available"
ROOM_UNKNOWN_CHUNK_ID = "unknown chunk id"
ROOM_GET_DOCUMENT_FILE = "get document file"
ROOM_GET_DOCUMENT_BOXES = "get document boxes"
ROOM_GET_DOCUMENT_TEXT = "get document text"
ROOM_UNKNOWN_DOCUMENT_ID = "unknown document id"
ROOM_DOCUMENT_ORIGINAL_NOT_STORED = "document original not stored"
ROOM_DOCUMENT_NOT_PDF = "document original not a PDF"
ROOM_DOCUMENT_BOXES_NOT_AVAILABLE = "document boxes not available"
ROOM_DOCUMENT_TEXT_NOT_AVAILABLE = "document text not available"
ROOM_INVALID_CHUNK_IDS = "invalid chunk ids"
ROOM_INVALID_CONTEXT_REFS = "invalid context refs"

STATS_GET_ROOMS_STATS = "get rooms stats"
STATS_GET_ROOM_STATS = "get room stats"

SOLIPLEX_AUDIT_LOGGER_NAME = "soliplex-audit"
SOLIPLEX_AUDIT_LOGGER_SCOPE_EXTRA = "audit-scope"
SOLIPLEX_AUDIT_LOGGER_OUTCOME_EXTRA = "outcome"

# Outcome values folded into every audit record's 'outcome' field, so a
# reviewer can split successful operations from denied / failed ones.
AUDIT_OUTCOME_SUCCESS = "success"
AUDIT_OUTCOME_DENIED = "denied"
AUDIT_OUTCOME_ERROR = "error"

# admin-users audit events
AUDIT_ADMIN_ACCESS = "admin access"
AUDIT_ADMIN_USERS_LISTED = "admin users listed"
AUDIT_ADMIN_USER_ADDED = "admin user added"
AUDIT_ADMIN_USER_REMOVED = "admin user removed"
AUDIT_ADMIN_USERS_CLEARED = "admin users cleared"

# admin-gate context: the 'AUDIT_ADMIN_ACCESS' record carries 'resource' /
# 'action' fields naming the privileged operation the check gated, so a
# reviewer can tell a denied admin check on (say) a room-policy update apart
# from one on an installation-config read. 'action' follows the same
# field-vocabulary style as the rag-access 'action' values below.
AUDIT_ACTION_READ = "read"
AUDIT_ACTION_CREATE = "create"
AUDIT_ACTION_UPDATE = "update"
AUDIT_ACTION_DELETE = "delete"
AUDIT_ACTION_ACCESS = "access"
AUDIT_RESOURCE_ROOM_POLICY = "room-policy"
AUDIT_RESOURCE_INSTALLATION_AUTHZ = "installation-authz"
AUDIT_RESOURCE_JSONPATH_FUNCTIONS = "jsonpath-functions"
AUDIT_RESOURCE_INSTALLATION = "installation"
AUDIT_RESOURCE_INSTALLATION_VERSIONS = "installation-versions"
AUDIT_RESOURCE_INSTALLATION_PROVIDERS = "installation-providers"
AUDIT_RESOURCE_INSTALLATION_GIT_METADATA = "installation-git-metadata"
AUDIT_RESOURCE_INSTALLATION_ROOMS = "installation-rooms"
AUDIT_RESOURCE_ROOM_UPLOAD = "room-upload"
AUDIT_RESOURCE_LABEL_CATALOGUE = "label-catalogue"

# room-authz audit events
AUDIT_ROOM_POLICY_READ = "room policy read"
AUDIT_ROOM_POLICIES_LISTED = "room policies listed"
AUDIT_ROOM_POLICY_UPDATED = "room policy updated"
AUDIT_ROOM_POLICY_DELETED = "room policy deleted"
AUDIT_ROOM_ACL_ENTRY_ADDED = "room acl entry added"
AUDIT_ROOM_ACL_ENTRY_REMOVED = "room acl entry removed"
AUDIT_ROOM_ACL_CLEARED = "room acl cleared"
AUDIT_ROOM_DEFAULT_SET = "room default set"

# installation-config audit events
AUDIT_INSTALLATION_READ = "installation read"
AUDIT_INSTALLATION_VERSIONS_READ = "installation versions read"
AUDIT_INSTALLATION_PROVIDERS_READ = "installation providers read"
AUDIT_INSTALLATION_GIT_METADATA_READ = "installation git metadata read"
AUDIT_INSTALLATION_ROOMS_RELOADED = "installation rooms reloaded"

# server-lifecycle audit events
AUDIT_SERVER_STARTING = "server starting"
AUDIT_SERVER_STARTED = "server started"
AUDIT_SERVER_STOPPING = "server stopping"

# rag-access audit events
AUDIT_RAG_ACCESS = "rag access"

# rag-access 'action' values: the kind of protected-data read, carried as a
# field so both access paths share one vocabulary. The run-mediated path
# records 'rag-retrieval'; the direct helper endpoints record 'search' /
# 'chunk-viz' / 'doc-list'.
AUDIT_RAG_ACTION_RETRIEVAL = "rag-retrieval"
AUDIT_RAG_ACTION_SEARCH = "search"
AUDIT_RAG_ACTION_CHUNK_VIZ = "chunk-viz"
AUDIT_RAG_ACTION_DOC_LIST = "doc-list"
AUDIT_RAG_ACTION_DOC_FILE = "doc-file"
AUDIT_RAG_ACTION_DOC_BOXES = "doc-boxes"
AUDIT_RAG_ACTION_DOC_TEXT = "doc-text"

# sandbox-exec audit events (data change): the room agent's sandbox skill
# executes code against the thread's writable working directory, or reads
# an image out of a mount.
AUDIT_SANDBOX_EXEC = "sandbox exec"

# sandbox-exec 'action' values: which tool made the record.
AUDIT_SANDBOX_ACTION_RUN = "run"
AUDIT_SANDBOX_ACTION_RUN_PYTHON = "run-python"
AUDIT_SANDBOX_ACTION_READ_IMAGE = "read-image"

# sandbox-exec 'reason' values for a non-zero exit: the sandbox cut the
# execution off, or the code itself ended badly.
AUDIT_SANDBOX_REASON_TIMEOUT = "timeout"
AUDIT_SANDBOX_REASON_EXIT_CODE = "exit-code"

# room-upload audit events: an admin / privileged user adds shared reference
# material to a room, changing what the room's agent and members can access.
AUDIT_ROOM_UPLOAD_ADDED = "room upload added"
AUDIT_ROOM_UPLOAD_DELETED = "room upload deleted"
AUDIT_ROOM_UPLOAD_REJECTED = "room upload rejected"
AUDIT_ROOM_UPLOAD_HOOK_FAILED = "room upload hook failed"

# thread-upload audit events: a user adds a file to one of their threads.
AUDIT_THREAD_UPLOAD_ADDED = "thread upload added"
AUDIT_THREAD_UPLOAD_REJECTED = "thread upload rejected"
AUDIT_THREAD_UPLOAD_HOOK_FAILED = "thread upload hook failed"

# '*_upload_hook_failed' 'resolution' values: what became of the upload
# after its hook failed ('on_error', or the overall timeout, decides).
AUDIT_UPLOAD_HOOK_RESOLUTION_REJECTED = "rejected"
AUDIT_UPLOAD_HOOK_RESOLUTION_ALLOWED = "allowed"

# room-access audit events. 'AUDIT_ROOM_ACCESS' is the single "a principal
# accessed room X" event, emitted across every entry path: the authenticated
# web/MCP paths (an ACL grant/deny adjudicated by 'check_room_access') and the
# 'soliplex-cli ask' command (which skips per-room ACL enforcement -- trusted
# operator -- but stays auditable like the other privileged CLI commands). The
# 'outcome' plus the actor claims distinguish an adjudicated allow/deny from a
# trusted CLI invocation. 'AUDIT_ROOM_AGENT_RUN' is the CLI-specific run
# outcome, recorded *after* the run so a crash mid-run still leaves the access
# record behind.
AUDIT_ROOM_ACCESS = "room access"
AUDIT_ROOM_AGENT_RUN = "room agent run"


class _StructuredFieldsAdapter(logging.LoggerAdapter):
    """LoggerAdapter that folds caller keyword fields into 'extra'."""

    # Keyword arguments the stdlib logging machinery consumes itself; any
    # other keyword passed to a log call is a structured field destined for
    # the record's 'extra' rather than the logger.
    _LOG_KWARGS = frozenset({"exc_info", "stack_info", "stacklevel", "extra"})

    def process(self, msg, kwargs):
        """Fold caller-supplied keyword fields into the record's 'extra'.

        A plain 'LoggerAdapter' forwards unrecognized keyword arguments
        straight to 'Logger._log', which rejects them. Capturing them here
        instead lets call sites pass structured audit fields by keyword --
        'the_logger.exception(loggers.ROOM_UNKNOWN_ROOM_ID, room_id=...)'
        attaches 'room_id' to the record rather than crashing. The adapter's
        own bound extras form the base; explicit 'extra=' and keyword fields
        layer over them (matching the 'merge_extra=True' ctor semantics).
        """
        fields = {
            key: kwargs.pop(key)
            for key in list(kwargs)
            if key not in self._LOG_KWARGS
        }
        kwargs["extra"] = {**self.extra, **kwargs.get("extra", {}), **fields}
        return msg, kwargs


class LogWrapper(_StructuredFieldsAdapter):
    """Context wrapper for capturing extra logging values"""

    def __init__(self, logger_name, the_installation, **extra):
        self.logger_name = logger_name
        self.installation = the_installation
        logger = logging.getLogger(logger_name)
        try:
            super().__init__(logger, extra=extra, merge_extra=True)
        except TypeError:  # pragma: NO COVER Python < 3.13
            super().__init__(logger, extra=extra)

    def bind(self, logger_name=None, **extra) -> LogWrapper:
        if logger_name is None:
            logger_name = self.logger_name

        extras = self.extra | extra

        return LogWrapper(logger_name, self.installation, **extras)


class UpdateLevelsEmpty(ValueError):
    def __init__(self):
        super().__init__("'update_levels' is empty")


class UpdateLevelsInvalidKeyTypes(ValueError):
    def __init__(self, key_types: set[type]):
        self.key_types = key_types
        super().__init__(
            f"Key types: ({key_types}) must be only 'str' or only 'int'"
        )


class UpdateLevelsInvalidValueTypes(ValueError):
    def __init__(self, key_types: set[type], value_types: set[type]):
        self.key_types = key_types
        self.value_types = value_types
        super().__init__(
            f"Value types ({value_types}) must match key types ({key_types})"
        )


class UpdateLevels(logging.Filter):
    """Map log records from a given level a new level

    Args:
        'update_levels' is a map from integer log levels to new levels

    Returns:
        Existing log record, mutated in place if level is remapped.
    """

    def __init__(self, update_levels: dict[int, int] | dict[str, str]):
        super().__init__()

        if not update_levels:
            raise UpdateLevelsEmpty()

        key_types = set(type(key) for key in update_levels.keys())

        if key_types not in ({str}, {int}):
            raise UpdateLevelsInvalidKeyTypes(key_types)

        value_types = set(type(value) for value in update_levels.values())

        if key_types != value_types:
            raise UpdateLevelsInvalidValueTypes(key_types, value_types)

        if key_types == {int}:
            self._update_levels = update_levels

        else:  # key_types == {str}:
            self._update_levels = {
                logging.getLevelName(key): logging.getLevelName(value)
                for key, value in update_levels.items()
            }

    def filter(self, log_record: logging.LogRecord) -> logging.LogRecord:
        before = log_record.levelno
        after = self._update_levels.get(before, before)

        if after != before:
            log_record.levelno = after
            log_record.levelname = logging.getLevelName(after)

        return log_record


class AuditLogScopes(enum.StrEnum):
    PROCESS_LIFETIME = "process-lifetime"
    ROOM_AUTHZ = "room-authz"
    ADMIN_USERS = "admin-users"
    INSTALLATION_CONFIG = "installation-config"
    RAG_ACCESS = "rag-access"
    SANDBOX_EXEC = "sandbox-exec"
    ROOM_UPLOAD = "room-upload"
    THREAD_UPLOAD = "thread-upload"
    ROOM_ACCESS = "room-access"


class AuditLogWrapper(_StructuredFieldsAdapter):
    """Context wrapper for capturing audit-related logging values.

    Subclasses bind a fixed 'AuditLogScopes' and expose one named method per
    auditable action (the API that "spells out required / optional values").
    Each action records its 'outcome' so a reviewer can split successful
    operations from denied (authorization refused) or failed (validation /
    not-found) ones. Successes log at INFO; denials and failures at ERROR.
    """

    def __init__(self, *, scope: AuditLogScopes | None = None, **extra):
        extra_w_scope = {
            SOLIPLEX_AUDIT_LOGGER_SCOPE_EXTRA: scope,
        } | extra

        logger = logging.getLogger(SOLIPLEX_AUDIT_LOGGER_NAME)
        try:
            super().__init__(logger, extra=extra_w_scope, merge_extra=True)
        except TypeError:  # pragma: NO COVER Python < 3.13
            super().__init__(logger, extra=extra_w_scope)

    def _succeeded(self, message: str, **fields):
        self.info(message, outcome=AUDIT_OUTCOME_SUCCESS, **fields)

    def _denied(self, message: str, **fields):
        self.error(message, outcome=AUDIT_OUTCOME_DENIED, **fields)

    def _failed(self, message: str, **fields):
        self.error(message, outcome=AUDIT_OUTCOME_ERROR, **fields)


class ProcessLifetimeAuditLog(AuditLogWrapper):
    """Record process lifetime audit events

    Each method corresponds to an event type.
    """

    def __init__(self, **extra):
        super().__init__(scope=AuditLogScopes.PROCESS_LIFETIME, **extra)

    def server_starting(self):
        self._succeeded(AUDIT_SERVER_STARTING)

    def server_started(self):
        self._succeeded(AUDIT_SERVER_STARTED)

    def server_stopping(self):
        self._succeeded(AUDIT_SERVER_STOPPING)


class RoomAuthzAuditLog(AuditLogWrapper):
    """Record room authorization audit events

    Each method corresponds to an event type, with variants for outcomes.
    """

    def __init__(self, claims: dict[str, typing.Any], **extra):
        extra_with_claims = {"claims": claims} | extra
        super().__init__(scope=AuditLogScopes.ROOM_AUTHZ, **extra_with_claims)

    # security-object reads
    def room_policy_read(self, room_id: str):
        self._succeeded(AUDIT_ROOM_POLICY_READ, room_id=room_id)

    def room_policies_listed(self):
        self._succeeded(AUDIT_ROOM_POLICIES_LISTED)

    # policy modification
    def room_policy_updated(self, room_id: str):
        self._succeeded(AUDIT_ROOM_POLICY_UPDATED, room_id=room_id)

    def room_policy_update_failed(self, room_id: str, reason: str):
        self._failed(AUDIT_ROOM_POLICY_UPDATED, room_id=room_id, reason=reason)

    def room_default_set(self, room_id: str, allow_deny: str):
        self._succeeded(
            AUDIT_ROOM_DEFAULT_SET, room_id=room_id, allow_deny=allow_deny
        )

    # policy / security-object deletion
    def room_policy_deleted(self, room_id: str):
        self._succeeded(AUDIT_ROOM_POLICY_DELETED, room_id=room_id)

    def room_policy_delete_failed(self, room_id: str, reason: str):
        self._failed(AUDIT_ROOM_POLICY_DELETED, room_id=room_id, reason=reason)

    # room-access grant
    def acl_entry_added(self, room_id: str, entry: str):
        self._succeeded(
            AUDIT_ROOM_ACL_ENTRY_ADDED, room_id=room_id, entry=entry
        )

    def acl_entry_add_failed(self, room_id: str, entry: str, reason: str):
        self._failed(
            AUDIT_ROOM_ACL_ENTRY_ADDED,
            room_id=room_id,
            entry=entry,
            reason=reason,
        )

    # room-access revoke
    def acl_entry_removed(self, room_id: str, entry: str):
        self._succeeded(
            AUDIT_ROOM_ACL_ENTRY_REMOVED, room_id=room_id, entry=entry
        )

    def acl_entry_remove_failed(self, room_id: str, entry: str, reason: str):
        self._failed(
            AUDIT_ROOM_ACL_ENTRY_REMOVED,
            room_id=room_id,
            entry=entry,
            reason=reason,
        )

    # policy / security-object deletion
    def acl_cleared(self, room_id: str):
        self._succeeded(AUDIT_ROOM_ACL_CLEARED, room_id=room_id)


class AdminUsersAuditLog(AuditLogWrapper):
    """Record admin users audit events

    Each method corresponds to an event type, with variants for outcomes.
    """

    def __init__(self, claims: dict[str, typing.Any], **extra):
        extra_with_claims = {"claims": claims} | extra
        super().__init__(scope=AuditLogScopes.ADMIN_USERS, **extra_with_claims)

    # privilege gate ('resource' / 'action' name the operation it gates)
    def admin_access_allowed(self, *, resource: str, action: str):
        self._succeeded(AUDIT_ADMIN_ACCESS, resource=resource, action=action)

    def admin_access_denied(self, *, resource: str, action: str):
        self._denied(AUDIT_ADMIN_ACCESS, resource=resource, action=action)

    # security-object read
    def admin_users_listed(self):
        self._succeeded(AUDIT_ADMIN_USERS_LISTED)

    # privilege grant
    def admin_user_added(self, discriminator: str):
        self._succeeded(AUDIT_ADMIN_USER_ADDED, discriminator=discriminator)

    def admin_user_add_failed(self, discriminator: str, reason: str):
        self._failed(
            AUDIT_ADMIN_USER_ADDED, discriminator=discriminator, reason=reason
        )

    # privilege revoke
    def admin_user_removed(self, discriminator: str):
        self._succeeded(AUDIT_ADMIN_USER_REMOVED, discriminator=discriminator)

    def admin_user_remove_failed(self, discriminator: str, reason: str):
        self._failed(
            AUDIT_ADMIN_USER_REMOVED,
            discriminator=discriminator,
            reason=reason,
        )

    def admin_users_cleared(self):
        self._succeeded(AUDIT_ADMIN_USERS_CLEARED)


class InstallationConfigAuditLog(AuditLogWrapper):
    """Record installation configuratino audit events

    Each method corresponds to an access type.
    """

    def __init__(self, claims: dict[str, typing.Any], **extra):
        extra_with_claims = {"claims": claims} | extra
        super().__init__(
            scope=AuditLogScopes.INSTALLATION_CONFIG, **extra_with_claims
        )

    # privileged-config reads
    def installation_read(self):
        self._succeeded(AUDIT_INSTALLATION_READ)

    def installation_versions_read(self):
        self._succeeded(AUDIT_INSTALLATION_VERSIONS_READ)

    def installation_providers_read(self):
        self._succeeded(AUDIT_INSTALLATION_PROVIDERS_READ)

    def installation_git_metadata_read(self):
        self._succeeded(AUDIT_INSTALLATION_GIT_METADATA_READ)

    def rooms_reloaded(self, added, removed, changed):
        self._succeeded(
            AUDIT_INSTALLATION_ROOMS_RELOADED,
            rooms_added=added,
            rooms_removed=removed,
            rooms_changed=changed,
        )


class RAGAccessAuditLog(AuditLogWrapper):
    """Record knowledge-base accesses made while answering a request

    Each method corresponds to an access type (the 'action' field).

    The 'retrieval' acation covers the run-mediated path: Soliplex sees only
    the rendered tool result, not a tool-error signal, so every observed
    skill access is recorded as a success.

    The direct helper API endpoints (`views.rooms`) have their own action
    methods ('search' / 'chunk-viz' / 'doc-list') with failure variants, where
    the HTTP outcome authoritatively distinguishes a refused or absent access.

    Room-level agent tool access will use the same action methods, but log
    failure variants based on exceptions raised.

    Action method parameters:

    - 'db_path' names the LanceDB the access targeted
    - 'selector' is the query / document reference / chunk ids used
    - 'result_refs' are the identifiers returned (not their content);
      empty when the read matched nothing.
    """

    def __init__(self, claims: dict[str, typing.Any], **extra):
        extra_with_claims = {"claims": claims} | extra
        super().__init__(scope=AuditLogScopes.RAG_ACCESS, **extra_with_claims)

    def retrieval(
        self,
        db_path: str,
        tool: str,
        selector: typing.Any,
        result_refs: typing.Any,
    ):
        self._succeeded(
            AUDIT_RAG_ACCESS,
            action=AUDIT_RAG_ACTION_RETRIEVAL,
            db_path=db_path,
            tool=tool,
            selector=selector,
            result_refs=result_refs,
        )

    def retrieval_failed(
        self,
        db_path: str,
        tool: str,
        selector: typing.Any,
        reason: str,
    ):
        self._failed(
            AUDIT_RAG_ACCESS,
            action=AUDIT_RAG_ACTION_RETRIEVAL,
            db_path=db_path,
            tool=tool,
            selector=selector,
            reason=reason,
        )

    def search(
        self, db_path: str, selector: typing.Any, result_refs: typing.Any
    ):
        self._succeeded(
            AUDIT_RAG_ACCESS,
            action=AUDIT_RAG_ACTION_SEARCH,
            db_path=db_path,
            selector=selector,
            result_refs=result_refs,
        )

    def search_failed(
        self, db_path: str | None, selector: typing.Any, reason: str
    ):
        self._failed(
            AUDIT_RAG_ACCESS,
            action=AUDIT_RAG_ACTION_SEARCH,
            db_path=db_path,
            selector=selector,
            reason=reason,
        )

    def doc_list(self, db_path: str, result_refs: typing.Any):
        self._succeeded(
            AUDIT_RAG_ACCESS,
            action=AUDIT_RAG_ACTION_DOC_LIST,
            db_path=db_path,
            result_refs=result_refs,
        )

    def chunk_viz(
        self, db_path: str, selector: typing.Any, result_refs: typing.Any
    ):
        self._succeeded(
            AUDIT_RAG_ACCESS,
            action=AUDIT_RAG_ACTION_CHUNK_VIZ,
            db_path=db_path,
            selector=selector,
            result_refs=result_refs,
        )

    def chunk_viz_failed(
        self, db_path: str | None, selector: typing.Any, reason: str
    ):
        self._failed(
            AUDIT_RAG_ACCESS,
            action=AUDIT_RAG_ACTION_CHUNK_VIZ,
            db_path=db_path,
            selector=selector,
            reason=reason,
        )

    def doc_file(
        self, db_path: str, selector: typing.Any, result_refs: typing.Any
    ):
        self._succeeded(
            AUDIT_RAG_ACCESS,
            action=AUDIT_RAG_ACTION_DOC_FILE,
            db_path=db_path,
            selector=selector,
            result_refs=result_refs,
        )

    def doc_file_failed(
        self, db_path: str | None, selector: typing.Any, reason: str
    ):
        self._failed(
            AUDIT_RAG_ACCESS,
            action=AUDIT_RAG_ACTION_DOC_FILE,
            db_path=db_path,
            selector=selector,
            reason=reason,
        )

    def doc_boxes(
        self, db_path: str, selector: typing.Any, result_refs: typing.Any
    ):
        self._succeeded(
            AUDIT_RAG_ACCESS,
            action=AUDIT_RAG_ACTION_DOC_BOXES,
            db_path=db_path,
            selector=selector,
            result_refs=result_refs,
        )

    def doc_boxes_failed(
        self, db_path: str | None, selector: typing.Any, reason: str
    ):
        self._failed(
            AUDIT_RAG_ACCESS,
            action=AUDIT_RAG_ACTION_DOC_BOXES,
            db_path=db_path,
            selector=selector,
            reason=reason,
        )

    def doc_text(
        self, db_path: str, selector: typing.Any, result_refs: typing.Any
    ):
        self._succeeded(
            AUDIT_RAG_ACCESS,
            action=AUDIT_RAG_ACTION_DOC_TEXT,
            db_path=db_path,
            selector=selector,
            result_refs=result_refs,
        )

    def doc_text_failed(
        self, db_path: str | None, selector: typing.Any, reason: str
    ):
        self._failed(
            AUDIT_RAG_ACCESS,
            action=AUDIT_RAG_ACTION_DOC_TEXT,
            db_path=db_path,
            selector=selector,
            reason=reason,
        )


class SandboxExecAuditLog(AuditLogWrapper):
    """Record the sandbox skill's executions and image reads.

    A record names the 'action', the 'workdir' the execution could change,
    the 'environment' it ran in, 'refs' for the saved transcripts, and how
    it ended.  Command and script bodies are never recorded inline.
    """

    def __init__(self, claims: dict[str, typing.Any], **extra):
        extra_with_claims = {"claims": claims} | extra
        super().__init__(
            scope=AuditLogScopes.SANDBOX_EXEC, **extra_with_claims
        )

    def executed(
        self,
        action: str,
        workdir: str | None,
        environment: str | None,
        refs: typing.Any,
        *,
        exit_code: int | None = None,
        truncated: bool = False,
        timeout_seconds: float | None = None,
    ):
        self._succeeded(
            AUDIT_SANDBOX_EXEC,
            action=action,
            workdir=workdir,
            environment=environment,
            refs=refs,
            exit_code=exit_code,
            truncated=truncated,
            timeout_seconds=timeout_seconds,
        )

    def execute_failed(
        self,
        action: str,
        workdir: str | None,
        environment: str | None,
        refs: typing.Any,
        reason: str,
        *,
        exit_code: int | None = None,
        truncated: bool = False,
        timeout_seconds: float | None = None,
    ):
        self._failed(
            AUDIT_SANDBOX_EXEC,
            action=action,
            workdir=workdir,
            environment=environment,
            refs=refs,
            reason=reason,
            exit_code=exit_code,
            truncated=truncated,
            timeout_seconds=timeout_seconds,
        )

    def image_read(
        self,
        path: str,
        volume: str,
        *,
        byte_count: int,
        media_type: str,
    ):
        self._succeeded(
            AUDIT_SANDBOX_EXEC,
            action=AUDIT_SANDBOX_ACTION_READ_IMAGE,
            path=path,
            volume=volume,
            byte_count=byte_count,
            media_type=media_type,
        )

    def image_read_failed(self, path: str, reason: str):
        self._failed(
            AUDIT_SANDBOX_EXEC,
            action=AUDIT_SANDBOX_ACTION_READ_IMAGE,
            path=path,
            reason=reason,
        )


def _upload_hook_failure_fields(
    *,
    hook: str,
    error: str,
    timed_out: bool,
    allowed: bool,
) -> dict[str, typing.Any]:
    return {
        "hook": hook,
        "error": error,
        "timed_out": timed_out,
        "resolution": (
            AUDIT_UPLOAD_HOOK_RESOLUTION_ALLOWED
            if allowed
            else AUDIT_UPLOAD_HOOK_RESOLUTION_REJECTED
        ),
    }


class RoomUploadAuditLog(AuditLogWrapper):
    """Record room-upload activity.

    Adding a file to a room's shared uploads requires the room's 'WRITE'
    permission (or admin access), and changes the reference material
    available to the room's agent and members.  Each upload is recorded:
    stored, rejected by an upload hook, or met with a failing hook (actor
    'claims', 'room_id', the 'upload_filename', and the file's 'sha256'
    and 'size_bytes', so a rejected file can be matched to a scanner's
    logs without keeping it).
    """

    def __init__(self, claims: dict[str, typing.Any], **extra):
        extra_with_claims = {"claims": claims} | extra
        super().__init__(scope=AuditLogScopes.ROOM_UPLOAD, **extra_with_claims)

    def room_upload_added(
        self,
        room_id: str,
        filename: str,
        *,
        sha256: str,
        size_bytes: int,
    ):
        # NB: 'filename' is a reserved LogRecord attribute, so the stored
        # file is recorded under 'upload_filename'.
        self._succeeded(
            AUDIT_ROOM_UPLOAD_ADDED,
            room_id=room_id,
            upload_filename=filename,
            sha256=sha256,
            size_bytes=size_bytes,
        )

    def room_upload_rejected(
        self,
        room_id: str,
        filename: str,
        *,
        hook: str,
        reason: str,
        sha256: str,
        size_bytes: int,
    ):
        self._denied(
            AUDIT_ROOM_UPLOAD_REJECTED,
            room_id=room_id,
            upload_filename=filename,
            hook=hook,
            reason=reason,
            sha256=sha256,
            size_bytes=size_bytes,
        )

    def room_upload_hook_failed(
        self,
        room_id: str,
        filename: str,
        *,
        hook: str,
        error: str,
        timed_out: bool,
        allowed: bool,
        sha256: str,
        size_bytes: int,
    ):
        self._failed(
            AUDIT_ROOM_UPLOAD_HOOK_FAILED,
            room_id=room_id,
            upload_filename=filename,
            sha256=sha256,
            size_bytes=size_bytes,
            **_upload_hook_failure_fields(
                hook=hook,
                error=error,
                timed_out=timed_out,
                allowed=allowed,
            ),
        )

    def room_upload_deleted(self, room_id: str, filename: str):
        # NB: 'filename' is a reserved LogRecord attribute, so the stored
        # file is recorded under 'upload_filename'.
        self._succeeded(
            AUDIT_ROOM_UPLOAD_DELETED,
            room_id=room_id,
            upload_filename=filename,
        )


class ThreadUploadAuditLog(AuditLogWrapper):
    """Record thread-upload activity.

    The counterpart of 'RoomUploadAuditLog' for a file a user adds to one
    of their own threads:  each upload is recorded, stored, rejected by an
    upload hook, or met with a failing hook, with the same fields plus the
    'thread_id'.  Thread uploads cannot be deleted through the API, so
    there is no 'deleted' record.
    """

    def __init__(self, claims: dict[str, typing.Any], **extra):
        extra_with_claims = {"claims": claims} | extra
        super().__init__(
            scope=AuditLogScopes.THREAD_UPLOAD,
            **extra_with_claims,
        )

    def thread_upload_added(
        self,
        room_id: str,
        thread_id: str,
        filename: str,
        *,
        sha256: str,
        size_bytes: int,
    ):
        # NB: 'filename' is a reserved LogRecord attribute, so the stored
        # file is recorded under 'upload_filename'.
        self._succeeded(
            AUDIT_THREAD_UPLOAD_ADDED,
            room_id=room_id,
            thread_id=thread_id,
            upload_filename=filename,
            sha256=sha256,
            size_bytes=size_bytes,
        )

    def thread_upload_rejected(
        self,
        room_id: str,
        thread_id: str,
        filename: str,
        *,
        hook: str,
        reason: str,
        sha256: str,
        size_bytes: int,
    ):
        self._denied(
            AUDIT_THREAD_UPLOAD_REJECTED,
            room_id=room_id,
            thread_id=thread_id,
            upload_filename=filename,
            hook=hook,
            reason=reason,
            sha256=sha256,
            size_bytes=size_bytes,
        )

    def thread_upload_hook_failed(
        self,
        room_id: str,
        thread_id: str,
        filename: str,
        *,
        hook: str,
        error: str,
        timed_out: bool,
        allowed: bool,
        sha256: str,
        size_bytes: int,
    ):
        self._failed(
            AUDIT_THREAD_UPLOAD_HOOK_FAILED,
            room_id=room_id,
            thread_id=thread_id,
            upload_filename=filename,
            sha256=sha256,
            size_bytes=size_bytes,
            **_upload_hook_failure_fields(
                hook=hook,
                error=error,
                timed_out=timed_out,
                allowed=allowed,
            ),
        )


class RoomAccessAuditLog(AuditLogWrapper):
    """Record access to a room (and, for the CLI, the agent-run outcome).

    'room_access_allowed' / 'room_access_denied' record the single "a
    principal accessed room X" decision, emitted across every entry path:
    the authenticated web/MCP paths (an ACL grant/deny adjudicated by
    'RoomAuthorizationPolicy.check_room_access') and the 'soliplex-cli ask'
    command (per-room ACL enforcement skipped -- a trusted operator holding
    the installation config -- but recorded so it stays auditable like the
    other privileged CLI operations). 'room_id' is supplied per call, since
    a single policy instance adjudicates many rooms.

    For the CLI run, 'run_finished' / 'run_failed' record the outcome
    *after* the run completes, so an aborted or crashed run still leaves the
    access record behind. The actor 'claims' (and, for the CLI, 'thread_id'
    / 'run_id') are bound at construction.
    """

    def __init__(self, claims: dict[str, typing.Any], **extra):
        extra_with_claims = {"claims": claims} | extra
        super().__init__(scope=AuditLogScopes.ROOM_ACCESS, **extra_with_claims)

    # access decision: a principal accessed the room
    def room_access_allowed(self, room_id: str, permission: str):
        self._succeeded(
            AUDIT_ROOM_ACCESS,
            room_id=room_id,
            permission=permission,
        )

    def room_access_denied(self, room_id: str, permission: str):
        self._denied(AUDIT_ROOM_ACCESS, room_id=room_id, permission=permission)

    # run outcome (after the run)
    def run_finished(self):
        self._succeeded(AUDIT_ROOM_AGENT_RUN)

    def run_failed(self, reason: str):
        self._failed(AUDIT_ROOM_AGENT_RUN, reason=reason)
