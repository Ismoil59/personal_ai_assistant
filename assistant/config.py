from __future__ import annotations

import logging
import os
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path
from typing import Mapping
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from .instagram import clean_token

log = logging.getLogger(__name__)

MAIN_ACCOUNT = "asosiy"  # old qo'shimchasiz o'zgaruvchilardagi akkaunt
# Shaxsiy qiymatlar: qo'shimcha akkaunt ularni asosiy akkauntdan hech qachon meros olmaydi
PERSONAL = {
    "TELEGRAM_PHONE", "TELEGRAM_SESSION", "DATA_DIR", "INSTAGRAM_ACCESS_TOKEN", "INSTAGRAM_USERNAME",
    "ICLOUD_EMAIL", "ICLOUD_APP_PASSWORD", "MORNING_BRIEF_NAME",
}
# Asosiy akkauntdagi avtomatik rejim yangi odamga o'tib qolmasin: u faqat RAMZIDDIN__... bilan ochiq yoqiladi
EXTRA_DEFAULTS = {"AUTO_REPLY": "preview", "SEND_POLICY": "confirm", "AUTO_SEND_MINUTES": "0"}
# Bot va port hammaga bitta
COMMON_ONLY = ("TELEGRAM_BOT_TOKEN", "PORT")

_ENV: ContextVar[Mapping[str, str] | None] = ContextVar("account_env", default=None)


def _getenv(name: str) -> str | None:
    env = _ENV.get()
    return (os.environ if env is None else env).get(name)


def extra_accounts() -> list[str]:
    """EXTRA_ACCOUNTS=ramziddin,ali -> bitta botdan foydalanadigan qo'shimcha akkauntlar."""
    names = [x.strip().lower() for x in (os.getenv("EXTRA_ACCOUNTS") or "").split(",") if x.strip()]
    for name in names:
        if not re.fullmatch(r"[a-z][a-z0-9]*(_[a-z0-9]+)*", name) or name == MAIN_ACCOUNT:
            raise SystemExit(f"EXTRA_ACCOUNTS dagi nom noto'g'ri: {name}. Lotin harflari va raqam, masalan ramziddin")
    if len(set(names)) != len(names):
        raise SystemExit("EXTRA_ACCOUNTS da bir nom ikki marta yozilgan")
    return names


def _account_env(name: str) -> dict[str, str]:
    """Umumiy o'zgaruvchilar ustiga RAMZIDDIN__AUTO_REPLY kabi shu akkauntniki qo'yiladi."""
    prefix = f"{name.upper()}__"
    env = {k: v for k, v in os.environ.items() if k not in PERSONAL}
    env.update(EXTRA_DEFAULTS)
    env["DATA_DIR"] = str(Path(os.getenv("DATA_DIR") or "./data") / name)
    own = {k[len(prefix):]: v for k, v in os.environ.items() if k.startswith(prefix)}
    for key in COMMON_ONLY:
        if key in own:
            raise SystemExit(f"{prefix}{key} kerak emas: {key} hamma akkauntga bitta")
    # Bo'sh qoldirilgan qiymat xavfsiz standartni bekor qilmasin
    own = {k: v for k, v in own.items() if v.strip() or k not in {*EXTRA_DEFAULTS, "DATA_DIR"}}
    env.update(own)
    if "auto" in (env["AUTO_REPLY"].strip().lower(), env["SEND_POLICY"].strip().lower()) and "AUTO_SEND_MINUTES" not in own:
        # Avtomatik rejimda 0 "darhol yubor" degani: bekor qilishga vaqt qolsin
        env["AUTO_SEND_MINUTES"] = os.getenv("AUTO_SEND_MINUTES") or "1"
    return env


def _bool(name: str, default: bool) -> bool:
    raw = _getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "ha", "on"}


def _oauth_token() -> str | None:
    token = (_getenv("CLAUDE_CODE_OAUTH_TOKEN") or "").strip()
    if not token:
        return None  # kompyuterdagi `claude` login ishlatiladi
    if token.startswith("sk-ant-api"):
        raise SystemExit("CLAUDE_CODE_OAUTH_TOKEN ga API kalit qo'yilgan. `claude setup-token` chiqargan tokenni qo'ying.")
    if not token.startswith("sk-ant-oat") or any(c.isspace() for c in token):
        raise SystemExit("CLAUDE_CODE_OAUTH_TOKEN noto'g'ri: u sk-ant-oat bilan boshlanib, bitta qatorda bo'lishi kerak.")
    return token


def _choice(name: str, default: str, allowed: set[str]) -> str:
    value = (_getenv(name) or default).strip().lower()
    if value not in allowed:
        raise SystemExit(f"{name} faqat {', '.join(sorted(allowed))} bo'lishi mumkin")
    return value


def _date(name: str) -> date | None:
    raw = (_getenv(name) or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise SystemExit(f"{name} sana bo'lishi kerak, masalan 2027-02-08") from None


def _prayer_list() -> tuple[str, ...]:
    allowed = ("bomdod", "peshin", "asr", "shom", "xufton")
    raw = _getenv("PRAYER_LIST")
    if raw is None or not raw.strip():
        return allowed
    names = tuple(x.strip().lower() for x in raw.split(",") if x.strip())
    bad = [x for x in names if x not in allowed]
    if bad:
        raise SystemExit(f"PRAYER_LIST da noma'lum nom: {', '.join(bad)}. Mumkin: {', '.join(allowed)}")
    return names


def _time(name: str, default: str) -> time:
    raw = (_getenv(name) or default).strip()
    hh, mm = raw.split(":")
    return time(int(hh), int(mm))


def _public_base_url() -> str | None:
    """PUBLIC_BASE_URL yoki Railway bergan domen."""
    url = (_getenv("PUBLIC_BASE_URL") or _getenv("RAILWAY_PUBLIC_DOMAIN") or "").strip().rstrip("/")
    if not url:
        return None
    return url if url.startswith(("https://", "http://")) else f"https://{url}"


def _required(name: str) -> str:
    value = (_getenv(name) or "").strip()
    if not value:
        raise SystemExit(f".env faylida {name} ko'rsatilmagan")
    return value


@dataclass(frozen=True)
class Settings:
    api_id: int
    api_hash: str
    phone: str
    bot_token: str | None = field(repr=False)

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
    account: str = MAIN_ACCOUNT

    @property
    def db_path(self) -> Path:
        return self.data_dir / "assistant.db"

    @property
    def session_path(self) -> str:
        return str(self.data_dir / "userbot")

    @property
    def bot_session_path(self) -> str:
        return str(self.data_dir / "controlbot")


def load_settings(env_file: str | None = None, account: str | None = None) -> Settings:
    """account=None: asosiy akkaunt; aks holda EXTRA_ACCOUNTS dagi nom."""
    load_dotenv(env_file)
    if account in (None, MAIN_ACCOUNT):
        return _read_settings(MAIN_ACCOUNT)
    if account not in extra_accounts():
        raise SystemExit(f"EXTRA_ACCOUNTS da {account} yo'q")
    token = _ENV.set(_account_env(account))
    try:
        return _read_settings(account)
    finally:
        _ENV.reset(token)


def load_accounts(env_file: str | None = None) -> list[Settings]:
    """Asosiy va qo'shimcha akkauntlar. Qo'shimcha akkauntning xatosi qolganlarini to'xtatmaydi."""
    accounts = [load_settings(env_file)]
    for name in extra_accounts():
        try:
            s = load_settings(env_file, name)
            for other in accounts:
                _check_separate(s, other)
        except (SystemExit, ValueError) as e:
            log.error("%s akkaunti o'tkazib yuborildi: %s", name, e)
            continue
        accounts.append(s)
    return accounts


def _check_separate(a: Settings, b: Settings) -> None:
    if a.telegram_session and a.telegram_session == b.telegram_session:
        raise ValueError(f"TELEGRAM_SESSION {b.account} akkauntiniki bilan bir xil")
    if re.sub(r"\D", "", a.phone) == re.sub(r"\D", "", b.phone):
        raise ValueError(f"TELEGRAM_PHONE {b.account} akkauntiniki bilan bir xil")
    if a.data_dir.resolve() == b.data_dir.resolve():
        raise ValueError(f"DATA_DIR {b.account} akkauntiniki bilan bir xil, ma'lumotlar aralashib ketadi")


def _read_settings(account: str) -> Settings:
    data_dir = Path(_getenv("DATA_DIR") or "./data")
    data_dir.mkdir(parents=True, exist_ok=True)
    send_policy = (_getenv("SEND_POLICY") or "auto").strip().lower()
    if send_policy not in {"confirm", "auto"}:
        raise SystemExit("SEND_POLICY faqat 'confirm' yoki 'auto' bo'lishi mumkin")
    icloud = [(_getenv(k) or "").strip() for k in ("ICLOUD_EMAIL", "ICLOUD_APP_PASSWORD")]
    # Kalendar hozircha o'chiq: faqat CALENDAR=on bo'lsa ulanadi
    if icloud[0].lower() == "off" or not _bool("CALENDAR", False):
        icloud = ["", ""]
    stt_second = (_getenv("ELEVENLABS_STT_SECOND_MODEL") or "scribe_v2").strip().lower()
    stt_lang = (_getenv("ELEVENLABS_STT_LANGUAGE") or "uz").strip().lower()
    gemini_key = (_getenv("GEMINI_API_KEY") or "").strip() or None
    stt_provider = (_getenv("STT_PROVIDER") or ("gemini" if gemini_key else "elevenlabs")).strip().lower()
    if stt_provider not in {"gemini", "elevenlabs"}:
        raise SystemExit("STT_PROVIDER faqat 'gemini' yoki 'elevenlabs' bo'lishi mumkin")
    if stt_provider == "gemini" and not gemini_key:
        raise SystemExit("STT_PROVIDER=gemini uchun .env da GEMINI_API_KEY kerak")
    claude_backend = _choice("CLAUDE_BACKEND", "api", {"api", "cli"})
    return Settings(
        account=account,
        api_id=int(_required("TELEGRAM_API_ID")),
        api_hash=_required("TELEGRAM_API_HASH"),
        phone=_required("TELEGRAM_PHONE"),
        bot_token=(_getenv("TELEGRAM_BOT_TOKEN") or "").strip() or None,
        telegram_session=(_getenv("TELEGRAM_SESSION") or "").strip() or None,
        anthropic_api_key=None if claude_backend == "cli" else _required("ANTHROPIC_API_KEY"),
        claude_backend=claude_backend,
        claude_bin=(_getenv("CLAUDE_BIN") or "").strip() or None,
        claude_oauth_token=_oauth_token(),
        claude_timeout=max(10, int(_getenv("CLAUDE_TIMEOUT_SECONDS") or 180)),
        claude_model=(_getenv("CLAUDE_MODEL") or "claude-opus-5-5").strip(),
        claude_effort=(_getenv("CLAUDE_EFFORT") or "medium").strip(),
        elevenlabs_api_key=_required("ELEVENLABS_API_KEY"),
        elevenlabs_voice_id=(_getenv("ELEVENLABS_VOICE_ID") or "").strip() or None,
        elevenlabs_tts_model=(_getenv("ELEVENLABS_TTS_MODEL") or "eleven_v3").strip(),
        elevenlabs_stt_model=(_getenv("ELEVENLABS_STT_MODEL") or "scribe_v3").strip(),
        tz=ZoneInfo((_getenv("TIMEZONE") or "Asia/Tashkent").strip()),
        morning_time=_time("MORNING_REMINDER_TIME", "08:00"),
        digest_time=_time("DAILY_DIGEST_TIME", "21:00"),
        remind_before_minutes=int(_getenv("REMIND_BEFORE_MINUTES") or 10),
        send_policy=send_policy,
        remind_assignees=_bool("REMIND_ASSIGNEES", True),
        worker_tasks_command=_bool("WORKER_TASKS_COMMAND", True),
        default_language=(_getenv("DEFAULT_LANGUAGE") or "uz").strip(),
        data_dir=data_dir,
        elevenlabs_stt_language=None if stt_lang == "auto" else stt_lang,
        elevenlabs_stt_second_model=None if stt_second == "off" else stt_second,
        share_chat_names=_bool("SHARE_CHAT_NAMES", True),
        track_completion=_bool("TRACK_COMPLETION", True),
        weekly_report_day=int((_getenv("WEEKLY_REPORT_DAY") or "1").strip()),
        weekly_report_time=_time("WEEKLY_REPORT_TIME", "09:00"),
        morning_brief=_bool("MORNING_BRIEF", True),
        morning_brief_time=_time("MORNING_BRIEF_TIME", "09:00"),
        morning_brief_name=(_getenv("MORNING_BRIEF_NAME") or "").strip() or None,
        icloud_email=icloud[0] if all(icloud) else None,
        icloud_password=icloud[1] if all(icloud) else None,
        icloud_calendar=(_getenv("ICLOUD_CALENDAR") or "Yordamchi").strip(),
        context_max_messages=int(_getenv("CONTEXT_MAX_MESSAGES") or 1000),
        transcribe_chat_voice=_bool("TRANSCRIBE_CHAT_VOICE", True),
        auto_send_minutes=int((_getenv("AUTO_SEND_MINUTES") or "1").strip()),
        backfill_limit=int(_getenv("BACKFILL_LIMIT") or 300),
        backfill_voice_limit=int(_getenv("BACKFILL_VOICE_LIMIT") or 30),
        profile_update_every=int(_getenv("PROFILE_UPDATE_EVERY") or 20),
        max_files_per_summary=int(_getenv("MAX_FILES_PER_SUMMARY") or 5),
        auto_reply=_choice("AUTO_REPLY", "auto", {"off", "preview", "auto"}),
        auto_reply_wait_seconds=max(0, int(_getenv("AUTO_REPLY_WAIT_SECONDS") or 60)),
        owner_takeover_minutes=max(0, int(_getenv("OWNER_TAKEOVER_MINUTES") or 15)),
        style_samples_count=max(0, int(_getenv("STYLE_SAMPLES") or 30)),
        human_typing=_bool("HUMAN_TYPING", True),
        prayer_reminders=_bool("PRAYER_REMINDERS", True),
        prayer_list=_prayer_list(),
        prayer_remind_before=int(_getenv("PRAYER_REMIND_BEFORE_MINUTES") or 0),
        ramadan_reminders=_bool("RAMADAN_REMINDERS", True),
        suhoor_remind_before=int(_getenv("SAHARLIK_REMIND_BEFORE_MINUTES") or 30),
        iftar_remind_before=int(_getenv("IFTORLIK_REMIND_BEFORE_MINUTES") or 10),
        ramadan_start=_date("RAMADAN_START"),
        stt_provider=stt_provider,
        gemini_api_key=gemini_key,
        gemini_stt_model=(_getenv("GEMINI_STT_MODEL") or "gemini-flash-lite-latest").strip(),
        gemini_listen_model=(_getenv("GEMINI_LISTEN_MODEL") or "gemini-helium").strip(),
        gemini_transcribe_model=(_getenv("GEMINI_TRANSCRIBE_MODEL") or "gemini-transcribe-1").strip(),
        instagram_token=clean_token(_getenv("INSTAGRAM_ACCESS_TOKEN") or "") or None,
        instagram_username=(_getenv("INSTAGRAM_USERNAME") or "").strip() or None,
        montage_music=_bool("MONTAGE_MUSIC", True),
        public_base_url=_public_base_url(),
        media_port=int((_getenv("PORT") or "8080").strip()),
    )
