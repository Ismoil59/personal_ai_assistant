from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "ha", "on"}


def _time(name: str, default: str) -> time:
    raw = (os.getenv(name) or default).strip()
    hh, mm = raw.split(":")
    return time(int(hh), int(mm))


def _required(name: str) -> str:
    value = (os.getenv(name) or "").strip()
    if not value:
        raise SystemExit(f".env faylida {name} ko'rsatilmagan")
    return value


@dataclass(frozen=True)
class Settings:
    api_id: int
    api_hash: str
    phone: str
    bot_token: str | None

    anthropic_api_key: str
    claude_model: str
    claude_effort: str

    elevenlabs_api_key: str
    elevenlabs_voice_id: str | None
    elevenlabs_tts_model: str
    elevenlabs_stt_model: str

    tz: ZoneInfo
    morning_time: time
    digest_time: time
    remind_before_minutes: int
    send_policy: str  # confirm | auto
    delivery_mode: str  # voice | text | both
    remind_assignees: bool
    worker_tasks_command: bool
    default_language: str
    data_dir: Path

    @property
    def db_path(self) -> Path:
        return self.data_dir / "assistant.db"

    @property
    def session_path(self) -> str:
        return str(self.data_dir / "userbot")

    @property
    def bot_session_path(self) -> str:
        return str(self.data_dir / "controlbot")


def load_settings(env_file: str | None = None) -> Settings:
    load_dotenv(env_file)
    data_dir = Path(os.getenv("DATA_DIR") or "./data")
    data_dir.mkdir(parents=True, exist_ok=True)
    send_policy = (os.getenv("SEND_POLICY") or "confirm").strip().lower()
    delivery = (os.getenv("DELIVERY_MODE") or "voice").strip().lower()
    if send_policy not in {"confirm", "auto"}:
        raise SystemExit("SEND_POLICY faqat 'confirm' yoki 'auto' bo'lishi mumkin")
    if delivery not in {"voice", "text", "both"}:
        raise SystemExit("DELIVERY_MODE faqat 'voice', 'text' yoki 'both' bo'lishi mumkin")
    return Settings(
        api_id=int(_required("TELEGRAM_API_ID")),
        api_hash=_required("TELEGRAM_API_HASH"),
        phone=_required("TELEGRAM_PHONE"),
        bot_token=(os.getenv("TELEGRAM_BOT_TOKEN") or "").strip() or None,
        anthropic_api_key=_required("ANTHROPIC_API_KEY"),
        claude_model=(os.getenv("CLAUDE_MODEL") or "claude-opus-5-5").strip(),
        claude_effort=(os.getenv("CLAUDE_EFFORT") or "medium").strip(),
        elevenlabs_api_key=_required("ELEVENLABS_API_KEY"),
        elevenlabs_voice_id=(os.getenv("ELEVENLABS_VOICE_ID") or "").strip() or None,
        elevenlabs_tts_model=(os.getenv("ELEVENLABS_TTS_MODEL") or "eleven_v3").strip(),
        elevenlabs_stt_model=(os.getenv("ELEVENLABS_STT_MODEL") or "scribe_v1").strip(),
        tz=ZoneInfo((os.getenv("TIMEZONE") or "Asia/Tashkent").strip()),
        morning_time=_time("MORNING_REMINDER_TIME", "08:00"),
        digest_time=_time("DAILY_DIGEST_TIME", "21:00"),
        remind_before_minutes=int(os.getenv("REMIND_BEFORE_MINUTES") or 10),
        send_policy=send_policy,
        delivery_mode=delivery,
        remind_assignees=_bool("REMIND_ASSIGNEES", True),
        worker_tasks_command=_bool("WORKER_TASKS_COMMAND", True),
        default_language=(os.getenv("DEFAULT_LANGUAGE") or "uz").strip(),
        data_dir=data_dir,
    )
