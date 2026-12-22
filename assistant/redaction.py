"""Kalit va tokenlarni loglar va xabarlardan yashirish."""
from __future__ import annotations

import logging
import re

# Tanilgan kalit ko'rinishlari: .env da bo'lmasa ham ushlanadi
_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"\b\d{6,12}:[A-Za-z0-9_\-]{30,}\b"),  # Telegram bot tokeni
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),  # Google / Gemini
    re.compile(r"\bIG[A-Za-z0-9_\-]{60,}"),  # Instagram
    re.compile(r"\bEAA[A-Za-z0-9_\-]{40,}"),  # Facebook / Unified Login
    re.compile(r"\bAQ\.[A-Za-z0-9_\-]{20,}"),
]
_known: set[str] = set()


def register(*values: str | None) -> None:
    for v in values:
        v = (v or "").strip()
        if len(v) >= 8:
            _known.add(v)


def register_settings(settings) -> None:
    register(
        settings.anthropic_api_key, settings.bot_token, settings.elevenlabs_api_key, settings.api_hash,
        getattr(settings, "gemini_api_key", None), getattr(settings, "icloud_password", None),
        getattr(settings, "claude_oauth_token", None), getattr(settings, "telegram_session", None),
        getattr(settings, "instagram_token", None),
    )


def redact(text: str) -> str:
    if not text:
        return text
    for v in sorted(_known, key=len, reverse=True):
        text = text.replace(v, "[REDACTED]")
    for p in _PATTERNS:
        text = p.sub("[REDACTED]", text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        clean = redact(message)
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if clean != message:
            record.msg, record.args = clean, None
        return True


def install_log_redaction() -> None:
    f = RedactingFilter()
    for handler in logging.getLogger().handlers:
        handler.addFilter(f)
