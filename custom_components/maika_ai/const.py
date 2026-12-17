"""Constants for the Maika AI integration.

Phase 2 (alpha): core entities and speaker control after Gate 1 passed
on the user's real speaker (2026-12-17). Protocol constants below were
observed from the two MIT-licensed reference repositories audited in
Phase 0 (see README attribution); they describe the MAIKA cloud
protocol, not any author's licence/activation server, which this
project does not use. No credentials or device data are hardcoded.
"""

DOMAIN = "maika_ai"
VERSION = "0.5.0-alpha"

PLATFORMS: list[str] = [
    "media_player",
    "binary_sensor",
    "sensor",
    "switch",
    "select",
    "number",
    "text",
    "button",
]

CONF_LOGIN = "login"
CONF_PASSWORD = "password"
CONF_CLIENT_ID = "client_id"
CONF_SESSION_ID = "session_id"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_MEDIA_BASE_URL = "media_base_url"
CONF_TTS_ENTITY_ID = "tts_entity_id"
CONF_CHIME_ENABLED = "chime_enabled"

DEFAULT_SCAN_INTERVAL = 60
MIN_SCAN_INTERVAL = 15
MAX_SCAN_INTERVAL = 3600

# MAIKA cloud protocol (observed, Phase 0 audit; auth/discovery verified
# on the user's real account at Gate 1, control commands await Gate 2).
USERS_BASE_URL = "https://users.iviet.com"
CHATBOT_BASE_URL = "https://chatbot.iviet.com"
APP_VERSION = "3.2.3"
APP_DEVICE_TYPE = "android"
APP_LANGUAGE = "vi-VN"
APP_TIMEZONE = "Asia/Ho_Chi_Minh"
APP_ORGANIZATION_CODE = "MAIKA"
DEVICE_PAGE_LIMIT = 100
MAX_DEVICE_PAGES = 50

# Writable speaker settings (REST PUT /v1/user-device/{id} allowlist,
# observed protocol). Anything outside this set is never written.
WRITABLE_SPEAKER_FIELDS = frozenset(
    {
        "name",
        "calling_name",
        "address",
        "tts_voice",
        "wakeword_sensitivity_level",
        "wakeword_response_type",
    }
)
WAKEWORD_SENSITIVITY_OPTIONS = ("low", "medium", "high")
WAKEWORD_RESPONSE_OPTIONS = (
    "wakeword_response_default",
    "wakeword_response_ringtone",
    "wakeword_response_silent",
)
