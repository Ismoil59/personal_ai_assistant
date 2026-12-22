from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from .instagram import clean_token


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "ha", "on"}


def _oauth_token() -> str | None:
    token = (os.getenv("CLAUDE_CODE_OAUTH_TOKEN") or "").strip()
    if not token:
        return None  # kompyuterdagi `claude` login ishlatiladi
    if token.startswith("sk-ant-api"):
        raise SystemExit("CLAUDE_CODE_OAUTH_TOKEN ga API kalit qo'yilgan. `claude setup-token` chiqargan tokenni qo'ying.")
    if not token.startswith("sk-ant-oat") or any(c.isspace() for c in token):
        raise SystemExit("CLAUDE_CODE_OAUTH_TOKEN noto'g'ri: u sk-ant-oat bilan boshlanib, bitta qatorda bo'lishi kerak.")
    return token


def _choice(name: str, default: str, allowed: set[str]) -> str:
    value = (os.getenv(name) or default).strip().lower()
    if value not in allowed:
        raise SystemExit(f"{name} faqat {', '.join(sorted(allowed))} bo'lishi mumkin")
    return value


def _date(name: str) -> date | None:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise SystemExit(f"{name} sana bo'lishi kerak, masalan 2027-02-08") from None


def _prayer_list() -> tuple[str, ...]:
    allowed = ("bomdod", "peshin", "asr", "shom", "xufton")
    raw = os.getenv("PRAYER_LIST")
    if raw is None or not raw.strip():
        return allowed
    names = tuple(x.strip().lower() for x in raw.split(",") if x.strip())
    bad = [x for x in names if x not in allowed]
    if bad:
        raise SystemExit(f"PRAYER_LIST da noma'lum nom: {', '.join(bad)}. Mumkin: {', '.join(allowed)}")
    return names


def _time(name: str, default: str) -> time:
    raw = (os.getenv(name) or default).strip()
    hh, mm = raw.split(":")
    return time(int(hh), int(mm))


def _public_base_url() -> str | None:
    """PUBLIC_BASE_URL yoki Railway bergan domen."""
    url = (os.getenv("PUBLIC_BASE_URL") or os.getenv("RAILWAY_PUBLIC_DOMAIN") or "").strip().rstrip("/")
    if not url:
        return None
    return url if url.startswith(("https://", "http://")) else f"https://{url}"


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

    anthropic_api_key: str | None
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
    remind_assignees: bool
    worker_tasks_command: bool
    default_language: str
    data_dir: Path
    elevenlabs_stt_language: str | None = "uz"
    elevenlabs_stt_second_model: str | None = "scribe_v2"
    share_chat_names: bool = True
    auto_send_minutes: int = 1  # 0 = tasdiqsiz hech qachon yuborilmaydi
    track_completion: bool = True
    weekly_report_day: int = 1  # 1 = dushanba ... 7 = yakshanba, 0 = yuborilmaydi
    weekly_report_time: time = time(9, 0)
    # Ertalabki xabar: ob-havo, bugungi reja, muhim vazifalar, tavsiya
    morning_brief: bool = True
    morning_brief_time: time = time(9, 0)
    morning_brief_name: str | None = None  # bo'lmasa Telegramdagi ism
    icloud_email: str | None = None
    icloud_password: str | None = None
    icloud_calendar: str = "Yordamchi"
    context_max_messages: int = 1000
    transcribe_chat_voice: bool = True
    # Xotira va fayl agenti
    backfill_limit: int = 300
    backfill_voice_limit: int = 30
    profile_update_every: int = 20
    max_files_per_summary: int = 5
    # Claude: api = ANTHROPIC_API_KEY; cli = Claude Code CLI va obuna (claude setup-token)
    claude_backend: str = "api"
    claude_bin: str | None = None
    claude_oauth_token: str | None = field(default=None, repr=False)
    claude_timeout: int = 180
    # Telethon StringSession: serverda (Railway) kod kiritmasdan kirish uchun
    telegram_session: str | None = field(default=None, repr=False)
    # Avto-javob: sizga shaxsiyda yozganlarga sizning nomingizdan javob
    auto_reply: str = "off"  # off | preview | auto
    auto_reply_wait_seconds: int = 60
    owner_takeover_minutes: int = 15
    style_samples_count: int = 30
    human_typing: bool = True  # "yozmoqda..." va qatorlarni alohida xabar qilib yuborish
    # Namoz vaqtlari (Toshkent) va Ramazon
    prayer_reminders: bool = True
    prayer_list: tuple[str, ...] = ("bomdod", "peshin", "asr", "shom", "xufton")
    prayer_remind_before: int = 0  # daqiqa; 0 = vaqt kirganda
    ramadan_reminders: bool = True
    suhoor_remind_before: int = 30
    iftar_remind_before: int = 10
    ramadan_start: date | None = None  # bo'lmasa Ummul-Quro taqvimi bo'yicha
    # Ovozni matnga o'girish: gemini | elevenlabs
    stt_provider: str = "elevenlabs"
    gemini_api_key: str | None = None
    gemini_stt_model: str = "gemini-flash-lite-latest"  # zaxira
    gemini_listen_model: str = "gemini-helium"
    gemini_transcribe_model: str = "gemini-transcribe-1"
    # Instagramga post va story joylash; token bo'lmasa o'chiq
    instagram_token: str | None = field(default=None, repr=False)
    instagram_username: str | None = None  # tokenda bir nechta akkaunt bo'lsa, qaysi biri
    montage_music: bool = True  # montajga ElevenLabs musiqasi (kredit sarflaydi)
    public_base_url: str | None = None  # Meta faylni shu manzildan oladi
    media_port: int = 8080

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
    send_policy = (os.getenv("SEND_POLICY") or "auto").strip().lower()
    if send_policy not in {"confirm", "auto"}:
        raise SystemExit("SEND_POLICY faqat 'confirm' yoki 'auto' bo'lishi mumkin")
    icloud = [(os.getenv(k) or "").strip() for k in ("ICLOUD_EMAIL", "ICLOUD_APP_PASSWORD")]
    # Kalendar hozircha o'chiq: faqat CALENDAR=on bo'lsa ulanadi
    if icloud[0].lower() == "off" or not _bool("CALENDAR", False):
        icloud = ["", ""]
    stt_second = (os.getenv("ELEVENLABS_STT_SECOND_MODEL") or "scribe_v2").strip().lower()
    stt_lang = (os.getenv("ELEVENLABS_STT_LANGUAGE") or "uz").strip().lower()
    gemini_key = (os.getenv("GEMINI_API_KEY") or "").strip() or None
    stt_provider = (os.getenv("STT_PROVIDER") or ("gemini" if gemini_key else "elevenlabs")).strip().lower()
    if stt_provider not in {"gemini", "elevenlabs"}:
        raise SystemExit("STT_PROVIDER faqat 'gemini' yoki 'elevenlabs' bo'lishi mumkin")
    if stt_provider == "gemini" and not gemini_key:
        raise SystemExit("STT_PROVIDER=gemini uchun .env da GEMINI_API_KEY kerak")
    claude_backend = _choice("CLAUDE_BACKEND", "api", {"api", "cli"})
    return Settings(
        api_id=int(_required("TELEGRAM_API_ID")),
        api_hash=_required("TELEGRAM_API_HASH"),
        phone=_required("TELEGRAM_PHONE"),
        bot_token=(os.getenv("TELEGRAM_BOT_TOKEN") or "").strip() or None,
        telegram_session=(os.getenv("TELEGRAM_SESSION") or "").strip() or None,
        anthropic_api_key=None if claude_backend == "cli" else _required("ANTHROPIC_API_KEY"),
        claude_backend=claude_backend,
        claude_bin=(os.getenv("CLAUDE_BIN") or "").strip() or None,
        claude_oauth_token=_oauth_token(),
        claude_timeout=max(10, int(os.getenv("CLAUDE_TIMEOUT_SECONDS") or 180)),
        claude_model=(os.getenv("CLAUDE_MODEL") or "claude-opus-5-5").strip(),
        claude_effort=(os.getenv("CLAUDE_EFFORT") or "medium").strip(),
        elevenlabs_api_key=_required("ELEVENLABS_API_KEY"),
        elevenlabs_voice_id=(os.getenv("ELEVENLABS_VOICE_ID") or "").strip() or None,
        elevenlabs_tts_model=(os.getenv("ELEVENLABS_TTS_MODEL") or "eleven_v3").strip(),
        elevenlabs_stt_model=(os.getenv("ELEVENLABS_STT_MODEL") or "scribe_v3").strip(),
        tz=ZoneInfo((os.getenv("TIMEZONE") or "Asia/Tashkent").strip()),
        morning_time=_time("MORNING_REMINDER_TIME", "08:00"),
        digest_time=_time("DAILY_DIGEST_TIME", "21:00"),
        remind_before_minutes=int(os.getenv("REMIND_BEFORE_MINUTES") or 10),
        send_policy=send_policy,
        remind_assignees=_bool("REMIND_ASSIGNEES", True),
        worker_tasks_command=_bool("WORKER_TASKS_COMMAND", True),
        default_language=(os.getenv("DEFAULT_LANGUAGE") or "uz").strip(),
        data_dir=data_dir,
        elevenlabs_stt_language=None if stt_lang == "auto" else stt_lang,
        elevenlabs_stt_second_model=None if stt_second == "off" else stt_second,
        share_chat_names=_bool("SHARE_CHAT_NAMES", True),
        track_completion=_bool("TRACK_COMPLETION", True),
        weekly_report_day=int((os.getenv("WEEKLY_REPORT_DAY") or "1").strip()),
        weekly_report_time=_time("WEEKLY_REPORT_TIME", "09:00"),
        morning_brief=_bool("MORNING_BRIEF", True),
        morning_brief_time=_time("MORNING_BRIEF_TIME", "09:00"),
        morning_brief_name=(os.getenv("MORNING_BRIEF_NAME") or "").strip() or None,
        icloud_email=icloud[0] if all(icloud) else None,
        icloud_password=icloud[1] if all(icloud) else None,
        icloud_calendar=(os.getenv("ICLOUD_CALENDAR") or "Yordamchi").strip(),
        context_max_messages=int(os.getenv("CONTEXT_MAX_MESSAGES") or 1000),
        transcribe_chat_voice=_bool("TRANSCRIBE_CHAT_VOICE", True),
        auto_send_minutes=int((os.getenv("AUTO_SEND_MINUTES") or "1").strip()),
        backfill_limit=int(os.getenv("BACKFILL_LIMIT") or 300),
        backfill_voice_limit=int(os.getenv("BACKFILL_VOICE_LIMIT") or 30),
        profile_update_every=int(os.getenv("PROFILE_UPDATE_EVERY") or 20),
        max_files_per_summary=int(os.getenv("MAX_FILES_PER_SUMMARY") or 5),
        auto_reply=_choice("AUTO_REPLY", "auto", {"off", "preview", "auto"}),
        auto_reply_wait_seconds=max(0, int(os.getenv("AUTO_REPLY_WAIT_SECONDS") or 60)),
        owner_takeover_minutes=max(0, int(os.getenv("OWNER_TAKEOVER_MINUTES") or 15)),
        style_samples_count=max(0, int(os.getenv("STYLE_SAMPLES") or 30)),
        human_typing=_bool("HUMAN_TYPING", True),
        prayer_reminders=_bool("PRAYER_REMINDERS", True),
        prayer_list=_prayer_list(),
        prayer_remind_before=int(os.getenv("PRAYER_REMIND_BEFORE_MINUTES") or 0),
        ramadan_reminders=_bool("RAMADAN_REMINDERS", True),
        suhoor_remind_before=int(os.getenv("SAHARLIK_REMIND_BEFORE_MINUTES") or 30),
        iftar_remind_before=int(os.getenv("IFTORLIK_REMIND_BEFORE_MINUTES") or 10),
        ramadan_start=_date("RAMADAN_START"),
        stt_provider=stt_provider,
        gemini_api_key=gemini_key,
        gemini_stt_model=(os.getenv("GEMINI_STT_MODEL") or "gemini-flash-lite-latest").strip(),
        gemini_listen_model=(os.getenv("GEMINI_LISTEN_MODEL") or "gemini-helium").strip(),
        gemini_transcribe_model=(os.getenv("GEMINI_TRANSCRIBE_MODEL") or "gemini-transcribe-1").strip(),
        instagram_token=clean_token(os.getenv("INSTAGRAM_ACCESS_TOKEN") or "") or None,
        instagram_username=(os.getenv("INSTAGRAM_USERNAME") or "").strip() or None,
        montage_music=_bool("MONTAGE_MUSIC", True),
        public_base_url=_public_base_url(),
        media_port=int((os.getenv("PORT") or "8080").strip()),
    )
