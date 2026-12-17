"""Constants for the TUNG BACH MAIKA integration.

Phase 0 (alpha): only project-wide constants live here. No device data,
credentials, or protocol endpoints are hardcoded before they are verified
against a real MAIKA account and speaker (Gate 1).
"""

DOMAIN = "tung_bach_maika"
VERSION = "0.1.0-alpha"

# No platforms are forwarded yet. A platform is added to this list only
# after its entities are backed by verified device data.
PLATFORMS: list[str] = []
