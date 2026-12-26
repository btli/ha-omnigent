"""Constants for the Omnigent integration."""

from __future__ import annotations

from typing import Any, Final

DOMAIN: Final = "omnigent"

# Config entry data. Credential keys match omnigent_api.Credentials fields.
CONF_SERVER_URL: Final = "server_url"
CONF_TOKEN: Final = "token"
CONF_REFRESH_TOKEN: Final = "refresh_token"
CONF_REFRESH_EXPIRES_AT: Final = "refresh_expires_at"

# Options.
OPT_AGENTS: Final = "agents"  # {agent_id: {name, host_id, workspace, permission_mode}}
OPT_PROJECTS: Final = "projects"  # [project_id] whose existing sessions HA may message
OPT_HOME_PROJECT_NAME: Final = "home_project_name"
OPT_HOME_PROJECT_ID: Final = "home_project_id"
OPT_VOICE_WAIT: Final = "voice_wait_seconds"
OPT_TRACK_LIMIT: Final = "track_limit_minutes"
OPT_NOTIFY: Final = "notify_service"
OPT_SATELLITES: Final = "allowed_satellites"

AGENT_NAME: Final = "name"
AGENT_HOST: Final = "host_id"
AGENT_WORKSPACE: Final = "workspace"
AGENT_PERMISSION_MODE: Final = "permission_mode"
AGENT_HARNESS: Final = "harness"
AGENT_DEFAULT_MODE: Final = "agent_default"  # select value meaning "send no permission_mode"

DEFAULT_HOME_PROJECT: Final = "Home Assistant"
DEFAULT_VOICE_WAIT: Final = 8
VOICE_WAIT_MIN: Final = 3
VOICE_WAIT_MAX: Final = 20
DEFAULT_TRACK_LIMIT: Final = 30
TRACK_LIMIT_MIN: Final = 5
TRACK_LIMIT_MAX: Final = 240

DEFAULT_OPTIONS: Final[dict[str, Any]] = {
    OPT_AGENTS: {},
    OPT_PROJECTS: [],
    OPT_HOME_PROJECT_NAME: DEFAULT_HOME_PROJECT,
    OPT_HOME_PROJECT_ID: None,
    OPT_VOICE_WAIT: DEFAULT_VOICE_WAIT,
    OPT_TRACK_LIMIT: DEFAULT_TRACK_LIMIT,
    OPT_NOTIFY: "",
    OPT_SATELLITES: [],
}

# Conversation subentries.
SUBENTRY_CONVERSATION: Final = "conversation"
SUB_AGENT_ID: Final = "agent_id"
SUB_IDLE_MINUTES: Final = "idle_minutes"
SUB_ALLOWED_USERS: Final = "allowed_users"
DEFAULT_IDLE_MINUTES: Final = 60

# Omnigent never runs these without asking; HA must never send them.
APPROVAL_SKIPPING_MODES: Final = frozenset(
    {"bypassPermissions", "dontAsk", "full-access", "bypass", "yolo", "skip", "dangerous"}
)
HARNESS_PERMISSION_MODES: Final = {
    "claude-native": ("default", "plan", "acceptEdits"),
    "codex-native": ("read-only", "ask-for-approval"),
}
HARNESS_DEFAULT_MODES: Final = {"claude-native": "default", "codex-native": "read-only"}
PERMISSION_MODE_CHOICES: Final = tuple(
    mode for modes in HARNESS_PERMISSION_MODES.values() for mode in modes
)

LABEL_ENTRY: Final = "ha_omnigent.entry_id"

EVENT_TURN_FINISHED: Final = "omnigent_turn_finished"
EVENT_TURN_FAILED: Final = "omnigent_turn_failed"
EVENT_APPROVAL_NEEDED: Final = "omnigent_approval_needed"

LOGIN_POLL_INTERVAL: Final = 2.0
STREAM_CONNECT_TIMEOUT: Final = 5.0
STREAM_BACKOFF_CAP: Final = 60.0
COORDINATOR_INTERVAL_SECONDS: Final = 60
SPOKEN_SUMMARY_LIMIT: Final = 300
LLM_REPLY_LIMIT: Final = 2000
SIGNIN_WARNING_DAYS: Final = 14
HOST_OFFLINE_GRACE_SECONDS: Final = 120
STORE_VERSION: Final = 1
