"""Voice-to-Assist pure logic for Maika AI (Phase 3, 0.6.0-alpha).

Protocol facts (observed in the Phase 0 reference audit, re-checked
2026-12-18; this module is original code):

- The user's recognized speech is mirrored over the /connect push
  stream as a frame whose header has ``type ==
  "speakerConversationResponse"`` and the text in ``rawSpeech``
  (``raw_speech`` variant also seen). Message/session ids may be
  present (``messageId``/``sessionId``/``dialogRequestId``) but are
  not guaranteed.
- The speaker's own spoken reply arrives in a different namespace
  (``SpeechSynthesizer``/``TextToSpeech``), so user speech and the
  speaker reply are distinguishable by frame type/namespace. We only
  ever process ``speakerConversationResponse`` frames.
- The source serial is NOT reliably present in the conversation
  frame. With one speaker on the account it is unambiguous; with
  several, attribution falls back to "unknown" and the command is
  only forwarded when exactly one speaker is known (see coordinator).
- Mirroring is passive: the speaker still answers on its own in
  parallel (MAIKA cloud behaviour). Nothing in the observed protocol
  lets a normal account suppress that reply, so users may hear the
  MAIKA answer plus our confirmation. This is documented, not hidden.

This module holds the testable decisions: keyword filtering, local
music/volume rules for the speaker itself, duplicate/echo guards and
Assist result interpretation. Home Assistant calls live in the
coordinator.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

# Feedback modes for the options flow.
FEEDBACK_NONE = "none"
FEEDBACK_CHIME = "chime"
FEEDBACK_TTS = "tts"
FEEDBACK_BOTH = "both"
FEEDBACK_MODES = (FEEDBACK_NONE, FEEDBACK_CHIME, FEEDBACK_TTS, FEEDBACK_BOTH)

# Same sentence from the same speaker inside this window is a duplicate
# mirror frame, not a new command.
DEDUPE_WINDOW_SECONDS = 8.0
# Our own spoken feedback heard back through the mirror inside this
# window must never be re-processed as a command (loop guard).
ECHO_WINDOW_SECONDS = 30.0

_VOLUME_STEP = 10


def deaccent(text: str) -> str:
    """Lowercase, strip Vietnamese diacritics and punctuation."""
    normalized = unicodedata.normalize("NFD", text.lower())
    stripped = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
    stripped = stripped.replace("đ", "d")
    stripped = re.sub(r"[^a-z0-9% ]+", " ", stripped)
    return re.sub(r"\s+", " ", stripped).strip()


def normalize_phrase(text: str) -> str:
    """Canonical form used for dedupe/echo comparisons."""
    return deaccent(text)


def strip_keyword(text: str, keyword: str) -> str | None:
    """Apply the optional wake keyword filter.

    Returns the command text to process, or ``None`` when a keyword is
    configured and the sentence does not start with it. Matching is
    diacritic-insensitive; the returned text keeps the original
    wording (minus the keyword) so Assist sees natural Vietnamese.
    """
    cleaned = text.strip(" ,.!?")
    if not keyword.strip():
        return cleaned or None
    words = cleaned.split()
    keyword_words = deaccent(keyword).split()
    if len(words) <= len(keyword_words):
        return None
    head = deaccent(" ".join(words[: len(keyword_words)]))
    if head != " ".join(keyword_words):
        return None
    rest = " ".join(words[len(keyword_words) :]).strip(" ,.!?")
    return rest or None


@dataclass(frozen=True)
class LocalAction:
    """A transparent local rule action for the speaker itself."""

    kind: str  # resume/pause/next/previous/volume_up/volume_down/volume_set/mute/unmute
    value: int | None = None  # percent for volume_set, delta for up/down


# Anchored patterns on the deaccented phrase. Deliberately narrow:
# only short, unambiguous music/volume commands for this speaker are
# handled locally; everything else goes to Assist (which controls
# exposed Home Assistant entities, including lights/switches/climate).
_SUFFIX = r"(?:\s+(?:nhac|loa|giup toi|giup em|di|nhe|nha))?\.?"
_LOCAL_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(rf"^(?:mo|phat|choi|bat) nhac{_SUFFIX}$"), "resume"),
    (re.compile(rf"^(?:tiep tuc phat|phat tiep|choi tiep){_SUFFIX}$"), "resume"),
    (re.compile(rf"^(?:tam dung|dung|tat|ngung)(?: nhac| phat)?{_SUFFIX}$"), "pause"),
    (re.compile(rf"^(?:bai tiep theo|chuyen bai|bai sau|next){_SUFFIX}$"), "next"),
    (re.compile(rf"^(?:bai truoc|bai truoc do|quay lai bai truoc|previous){_SUFFIX}$"), "previous"),
    (re.compile(rf"^(?:tat tieng|im lang){_SUFFIX}$"), "mute"),
    (re.compile(rf"^(?:bat tieng|mo tieng){_SUFFIX}$"), "unmute"),
)
_VOLUME_SET = re.compile(
    r"^(?:dat |chinh |mo |de )?am luong (?:len |thanh |o muc )?(\d{1,3})\s*(?:%|phan tram)?$"
)
_VOLUME_UP = re.compile(
    r"^(?:tang am luong|tang tieng|to len|to hon|am luong to hon)"
    r"(?: them (\d{1,3})(?:\s*(?:%|phan tram))?)?$"
)
_VOLUME_DOWN = re.compile(
    r"^(?:giam am luong|giam tieng|nho lai|nho hon|am luong nho hon)"
    r"(?: them (\d{1,3})(?:\s*(?:%|phan tram))?)?$"
)
_VOLUME_UP_TO = re.compile(r"^tang am luong len (\d{1,3})\s*(?:%|phan tram)?$")
_VOLUME_DOWN_TO = re.compile(r"^giam am luong xuong (\d{1,3})\s*(?:%|phan tram)?$")


def parse_local_rule(text: str) -> LocalAction | None:
    """Match a local music/volume command for this speaker, if any."""
    phrase = deaccent(text)
    if not phrase:
        return None
    for pattern in (_VOLUME_UP_TO, _VOLUME_DOWN_TO, _VOLUME_SET):
        match = pattern.match(phrase)
        if match:
            return LocalAction("volume_set", max(0, min(100, int(match.group(1)))))
    match = _VOLUME_UP.match(phrase)
    if match:
        delta = int(match.group(1)) if match.group(1) else _VOLUME_STEP
        return LocalAction("volume_up", max(1, min(100, delta)))
    match = _VOLUME_DOWN.match(phrase)
    if match:
        delta = int(match.group(1)) if match.group(1) else _VOLUME_STEP
        return LocalAction("volume_down", max(1, min(100, delta)))
    for pattern, kind in _LOCAL_RULES:
        if pattern.match(phrase):
            return LocalAction(kind)
    return None


class VoiceGuard:
    """Duplicate-mirror and feedback-echo suppression.

    ``check`` returns a reason string when the sentence must be
    ignored, else ``None`` and records it. ``note_spoken`` registers
    text we are about to speak on the speaker (TTS feedback) so the
    mirror of our own voice is never treated as a user command.
    """

    def __init__(self, now_fn: Callable[[], float] = time.monotonic) -> None:
        self._now = now_fn
        self._seen: dict[str, float] = {}
        self._spoken: dict[str, float] = {}

    def _prune(self) -> None:
        now = self._now()
        self._seen = {k: t for k, t in self._seen.items() if now - t < 300}
        self._spoken = {
            k: t for k, t in self._spoken.items() if now - t < ECHO_WINDOW_SECONDS
        }

    def note_spoken(self, serial: str | None, text: str) -> None:
        phrase = normalize_phrase(text)
        if phrase:
            self._spoken[f"{serial or ''}:{phrase}"] = self._now()

    def check(self, serial: str | None, text: str) -> str | None:
        self._prune()
        phrase = normalize_phrase(text)
        if not phrase:
            return "empty"
        now = self._now()
        echo_key = f"{serial or ''}:{phrase}"
        spoken_at = self._spoken.get(echo_key)
        if spoken_at is not None and now - spoken_at < ECHO_WINDOW_SECONDS:
            return "echo"
        # Also catch echo when the source serial is unknown.
        for key, at in self._spoken.items():
            if key.endswith(f":{phrase}") and now - at < ECHO_WINDOW_SECONDS:
                return "echo"
        seen_key = f"{serial or ''}:{phrase}"
        seen_at = self._seen.get(seen_key)
        if seen_at is not None and now - seen_at < DEDUPE_WINDOW_SECONDS:
            return "duplicate"
        self._seen[seen_key] = now
        return None


def assist_succeeded(response_type: object) -> bool:
    """True only when Assist reports the action done / query answered."""
    value = getattr(response_type, "value", response_type)
    return str(value).lower() in {"action_done", "query_answer"}


def assist_speech(response: object) -> str:
    """Plain speech text from an Assist IntentResponse-like object."""
    speech = getattr(response, "speech", None)
    if isinstance(speech, dict):
        plain = speech.get("plain")
        if isinstance(plain, dict):
            text = plain.get("speech")
            if isinstance(text, str):
                return text.strip()
    return ""
