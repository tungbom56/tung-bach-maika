"""Constants for the TUNG BACH MAIKA integration.

Phase 1 (alpha): connectivity only. Protocol constants below were observed
from the two MIT-licensed reference repositories audited in Phase 0
(see README attribution); they describe the MAIKA cloud protocol, not any
author's licence/activation server, which this project does not use.
No credentials or device data are hardcoded.
"""

DOMAIN = "tung_bach_maika"
VERSION = "0.2.0-alpha"

# No platforms are forwarded yet (Gate 1 not passed). A platform is added
# only after its entities are backed by verified real-speaker data.
PLATFORMS: list[str] = []

CONF_LOGIN = "login"
CONF_PASSWORD = "password"
CONF_CLIENT_ID = "client_id"
CONF_SESSION_ID = "session_id"
CONF_SCAN_INTERVAL = "scan_interval"

DEFAULT_SCAN_INTERVAL = 60
MIN_SCAN_INTERVAL = 15
MAX_SCAN_INTERVAL = 3600

# MAIKA cloud protocol (observed, Phase 0 audit; unverified on a real
# account until Gate 1).
USERS_BASE_URL = "https://users.iviet.com"
APP_VERSION = "3.2.3"
APP_DEVICE_TYPE = "android"
APP_LANGUAGE = "vi-VN"
APP_TIMEZONE = "Asia/Ho_Chi_Minh"
APP_ORGANIZATION_CODE = "MAIKA"
DEVICE_PAGE_LIMIT = 100
MAX_DEVICE_PAGES = 50
