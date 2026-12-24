"""Yordamchining asosiy mantig'i."""
from __future__ import annotations

import asyncio
import io
import logging
import re
import sys
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from telethon import Button, TelegramClient, events, utils
from telethon.tl.custom import Message
from telethon.errors import RPCError
from telethon.sessions import StringSession

from . import files as filesmod
from . import formatting as fmt
from . import prayer as pr
from . import recurrence as rec
from .config import Settings
from .context import ContextAgent
from .db import Store, Task, compute_remind_at
from .directory import Candidate, Directory
from .gemini import GeminiSTT
from .logctx import current_account
from .icloud import CalDav, CalendarAuthError, CalendarError, CalendarSync
from .ig_posting import InstagramMixin
from .instagram import MediaServer
from .autoreply import AutoReplyMixin
from .morning import MorningMixin
from .claude_cli import ClaudeCLI
from .redaction import redact
from .llm import Claude, ClaudeError
from .tracker import ReplyTracker
from .voice import ElevenLabs, VoiceError

log = logging.getLogger(__name__)

BOT_MARK = "🤖 "  # Saved Messages rejimida o'z javoblarimizni ajratish uchun
YES = {"ha", "xa", "yes", "ok", "yubor", "yuborish", "send", "да", "✅", "+"}
NO = {"yo'q", "yoq", "yo‘q", "no", "bekor", "cancel", "нет", "❌", "-"}
# Tayyor qoralamaga javob. Xabarlar har doim matn bo'lib ketadi, "matn qilib yubor" ham "ha" deganidir
AS_TEXT = re.compile(
    r"(ha,? )?(buni |uni )?(matn|yozma|tekst|текст(ом)?)( (qilib|ko'rinishida|shaklida|holda|tarzda))?"
    r"( (yubor|jo'nat)\w*)?"
)
UTC = ZoneInfo("UTC")
# Egasi "ovozli xabarda jo'nat" desa, javobi ovozda ham beriladigan buyruqlar
VOICE_READABLE = {"list_tasks", "weekly_report", "worker_history", "list_recurring", "prayer_times"}


QUIET_FROM = time(21, 0)  # shundan keyin ishchilarga muddat eslatilmaydi
ACTIVE = {"pending", "scheduled"}  # hali yuborilmagan qoralamalar


def _norm(text: str) -> str:
    """"Ha." yoki "Yoʻq!" (ovozdan) -> "ha", "yo'q"."""
    low = re.sub(r"[ʻʼ‘’`]", "'", text.strip().lower())
    return low.strip(" .,!?…") or low


class AccountError(RuntimeError):
    """Akkauntni ulab bo'lmaydi va qayta urinish foyda bermaydi: egasi yangi seans olishi kerak."""


class Assistant(InstagramMixin, MorningMixin, AutoReplyMixin):
    # Bitta botdan foydalanayotgan, hozir ulangan akkauntlar: Telegram id -> akkaunt nomi
    online: dict[int, str] = {}
    shared_bot = False

    def __init__(self, settings: Settings, *, bot: TelegramClient | None = None,
                 media: MediaServer | None = None, online: dict[int, str] | None = None):
        """bot berilsa, u ulangan va boshqa akkauntlar bilan umumiy (accounts.py)."""
        self.s = settings
        self.shared_bot = bot is not None
        self.ig_server = media
        self.online = {} if online is None else online
        session = StringSession(settings.telegram_session) if settings.telegram_session else settings.session_path
        self.user = TelegramClient(session, settings.api_id, settings.api_hash)
        self.bot = bot or (
            TelegramClient(settings.bot_session_path, settings.api_id, settings.api_hash)
            if settings.bot_token
            else None
        )
        self.store = Store(settings.db_path)
        cli = None
        if settings.claude_backend == "cli":
            cli = ClaudeCLI(settings.claude_bin, workdir=settings.data_dir / "claude-run", model=settings.claude_model,
                            effort=settings.claude_effort, timeout=settings.claude_timeout,
                            oauth_token=settings.claude_oauth_token)
        self.claude = Claude(settings.anthropic_api_key, settings.claude_model, settings.claude_effort, cli=cli)
        self.voice = ElevenLabs(
            settings.elevenlabs_api_key,
            settings.elevenlabs_voice_id,
            settings.elevenlabs_tts_model,
            settings.elevenlabs_stt_model,
            settings.elevenlabs_stt_language,
            settings.elevenlabs_stt_second_model,
        )
        # Ovozni matnga o'girish: Gemini (GEMINI_API_KEY bo'lsa) yoki ElevenLabs
        self.stt = (
            GeminiSTT(settings.gemini_api_key, settings.gemini_stt_model,
                      listen_model=settings.gemini_listen_model, transcribe_model=settings.gemini_transcribe_model)
            if settings.stt_provider == "gemini" and settings.gemini_api_key
            else self.voice
        )
        self.directory = Directory(self.user)
        self.context = ContextAgent(
            self.user, self.store, self.claude, self.stt, settings.tz,
            settings.context_max_messages, settings.transcribe_chat_voice,
        )
        self.tracker = ReplyTracker(self.user, self.store, self.claude, self.context)
        self._reply_checks: dict[int, asyncio.Task] = {}
        self.calendar = (
            CalendarSync(
                CalDav(settings.icloud_email, settings.icloud_password, settings.icloud_calendar),
                self.store, settings.tz, settings.remind_before_minutes,
            )
            if settings.icloud_email
            else None
        )
        self.scheduler = AsyncIOScheduler(timezone=settings.tz)
        self.owner_id: int = 0
        self.owner_name: str = ""
        self.bot_username: str | None = None
        self._profile_lock = asyncio.Lock()
        self._background: list[asyncio.Task] = []
        self.prayer = pr.PrayerTimes(settings.tz)
        self._init_autoreply()
        self._init_instagram()

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        me = await self._connect_user()
        self.owner_id = me.id
        self.owner_name = utils.get_display_name(me)
        log.info("Userbot ulandi: %s (%s)", self.owner_name, self.owner_id)

        if self.bot:
            if not self.shared_bot:
                await self.bot.start(bot_token=self.s.bot_token)
            bot_me = await self.bot.get_me()
            self.bot_username = bot_me.username
            self._bot_id = bot_me.id
            log.info("Boshqaruv boti: @%s — botga /start yozing", bot_me.username)
            # Umumiy botda har bir akkaunt faqat o'z egasining bot bilan shaxsiy chatini eshitadi
            self.bot.add_event_handler(self._on_bot_message, events.NewMessage(
                from_users=self.owner_id, func=lambda e: not self.shared_bot or e.is_private))
            self.bot.add_event_handler(self._on_bot_callback, events.CallbackQuery(
                func=lambda e: e.sender_id == self.owner_id and (not self.shared_bot or e.is_private)))
        else:
            self.user.add_event_handler(self._on_saved_message, events.NewMessage(chats="me"))
            log.info("Boshqaruv: Saved Messages (Saqlangan xabarlar)")

        self._register_autoreply()
        if self.s.worker_tasks_command:
            self.user.add_event_handler(
                self._on_worker_command,
                events.NewMessage(incoming=True, pattern=r"(?i)^/(vazifalar|задачи|tasks)\b"),
            )

        if self.s.track_completion:
            self.user.add_event_handler(self._on_worker_message, events.NewMessage(incoming=True))
            # Dastur o'chiq paytida kelgan javoblar
            self._background.append(asyncio.create_task(self._check_all_replies()))
            self.scheduler.add_job(self.overdue_tick, "interval", minutes=5)

        self.scheduler.add_job(self.recurrence_tick, "interval", seconds=30, next_run_time=datetime.now(self.s.tz))
        if self.s.weekly_report_day:
            self.scheduler.add_job(self.weekly_tick, "interval", minutes=1)
        self.scheduler.add_job(self.reminder_tick, "interval", minutes=1, next_run_time=datetime.now(self.s.tz))
        self.scheduler.add_job(
            self.daily_digest, "cron", hour=self.s.digest_time.hour, minute=self.s.digest_time.minute
        )
        if self.s.morning_brief:
            self.scheduler.add_job(self.morning_tick, "cron", second=0)
        if self.calendar:
            self.scheduler.add_job(self.calendar_tick, "interval", seconds=30, next_run_time=datetime.now(self.s.tz))
        self.scheduler.add_job(self.auto_send_tick, "interval", seconds=10)
        self.scheduler.add_job(self.autoreply_tick, "interval", seconds=10)
        if self.s.prayer_reminders or self.s.ramadan_reminders:
            self.scheduler.add_job(self.prayer_tick, "interval", seconds=30, next_run_time=datetime.now(self.s.tz))
        self._start_instagram()
        self.scheduler.start()
        self._background += [asyncio.create_task(self.backfill_memory()),
                             asyncio.create_task(self._style_samples_safe())]
        self.scheduler.add_job(self._style_samples_safe, "interval", hours=24)
        # Button.clear(): eski botdan qolgan pastki tugmalar (reply keyboard) olib tashlanadi
        try:
            await self.notify("Yordamchi ishga tushdi. Vazifa yoki savolingizni matn yoki ovozli xabar bilan yuboring.",
                              buttons=Button.clear())
        except (ValueError, RPCError):
            if not self.shared_bot:
                raise
            await self._press_start()

    async def _connect_user(self):
        if not self.shared_bot:
            if not (sys.stdin and sys.stdin.isatty()):
                # Serverda kodni kiritib bo'lmaydi: start() har qayta ishga tushganda egasiga behuda kod yubortirardi
                await self.user.connect()
                if await self.user.get_me() is None:
                    raise AccountError("Telegram seansi yo'q yoki bekor qilingan. Yangi TELEGRAM_SESSION oling: "
                                       "python -m assistant.session_string")
            await self.user.start(phone=self.s.phone)
            return await self.user.get_me()
        # Bitta akkaunt terminalda kod so'rab, qolganlarini to'xtatib qo'ymasin
        await self.user.connect()
        me = await self.user.get_me()
        if me is None:
            raise AccountError("Telegram seansi yo'q yoki bekor qilingan")
        phone = utils.parse_phone(self.s.phone)
        if me.phone and phone and me.phone != phone:
            # Aks holda bir odamning vazifalari va xotirasi boshqasining akkauntiga aralashadi
            raise AccountError("TELEGRAM_SESSION boshqa raqamniki, TELEGRAM_PHONE ga mos emas")
        if me.id in self.online:
            raise AccountError("bu Telegram akkaunti allaqachon ulangan")
        self.online[me.id] = self.s.account
        # Seans keyin uzilib qolsa, bot kimga xabar berishni bilishi uchun
        self.store.set_value("owner_id", str(me.id))
        self.store.set_value("session_error", "")
        return me

    async def _press_start(self) -> None:
        """Bot o'ziga hali yozmagan odamga yoza olmaydi, shuning uchun egasining akkauntidan /start bosamiz."""
        try:
            await self.user.send_message(self.bot_username, "/start")
        except (ValueError, RPCError):
            log.warning("Bot egasiga yoza olmayapti. Egasi botni ochib /start bossin.")

    async def run_forever(self) -> None:
        try:
            await self.start()
            await self.user.run_until_disconnected()
        finally:
            await self.close()

    async def close(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        for task in (*self._background, *self._ar_tasks.values(), *self._reply_checks.values()):
            task.cancel()
        if self.shared_bot:
            self.bot.remove_event_handler(self._on_bot_message)
            self.bot.remove_event_handler(self._on_bot_callback)
            if self.online.get(self.owner_id) == self.s.account:
                del self.online[self.owner_id]
        await self.user.disconnect()
        await self.voice.close()
        if self.stt is not self.voice:
            await self.stt.close()
        if self.calendar:
            await self.calendar.dav.close()
        if self.instagram:
            if not self.shared_bot:
                self.ig_server.stop()
            await self.instagram.close()
        self.store.conn.close()

    # ------------------------------------------------------------------ control channel
    async def notify(self, text: str, buttons=None) -> None:
        text = redact(text)
        self.store.add_dialog("assistant", text)
        parts = fmt.split_message(text)
        for i, part in enumerate(parts):
            if self.bot:
                # Tugmalar faqat oxirgi qismda
                await self.bot.send_message(self.owner_id, part, buttons=buttons if i == len(parts) - 1 else None)
            else:
                await self.user.send_message("me", BOT_MARK + part)

    async def _on_bot_message(self, event: events.NewMessage.Event) -> None:
        current_account.set(self.s.account)
        if event.raw_text and event.raw_text.strip() == "/start":
            await event.reply("Salom! Men sizning yordamchingizman. Vazifa yoki savolingizni yuboring.\n\n"
                              "Buyruqlar: /holat, /ertalab, /pauza, /davom, /profil", buttons=Button.clear())
            return
        await self._handle_owner_message(event.message)

    async def _on_saved_message(self, event: events.NewMessage.Event) -> None:
        if (event.raw_text or "").startswith(BOT_MARK.strip()):
            return
        await self._handle_owner_message(event.message)

    async def _on_bot_callback(self, event: events.CallbackQuery.Event) -> None:
        current_account.set(self.s.account)
        data = event.data.decode()
        await event.answer()
        try:
            action, draft_id, *rest = data.split(":")
            draft_id = int(draft_id)
        except ValueError:
            return
        if action == "send":
            await self.confirm_draft(draft_id)
        elif action == "text":  # eski tugmalar uchun
            await self.confirm_draft(draft_id)
        elif action == "arsend":
            await self.confirm_auto_reply(draft_id)
        elif action == "arskip":
            await self.skip_auto_reply(draft_id)
        elif action == "cancel":
            await self.cancel_draft(draft_id)
        elif action == "done":
            await self.change_status(draft_id, "done")
        elif action == "reopen":
            await self.change_status(draft_id, "open")
        elif action == "igstory":
            await self.choose_instagram(draft_id, "story")
        elif action == "igpost":
            await self.choose_instagram(draft_id, "post")
        elif action == "igsend":
            await self.approve_instagram(draft_id)
        elif action == "ignow":
            await self.publish_instagram(draft_id)
        elif action == "igredo":
            await self.reedit_instagram(draft_id, "Avvalgisidan sezilarli boshqacha variant qiling.")
        elif action == "igraw":
            await self.use_original_video(draft_id)
        elif action == "igcancel":
            await self.cancel_instagram(draft_id)
        elif action == "stoprec":
            await self.stop_recurring(draft_id)
        elif action == "pick" and rest:
            await self.pick_candidate(draft_id, int(rest[0]))

    async def _handle_owner_message(self, msg: Message) -> None:
        try:
            self._hold_auto_send()
            if await self._handle_instagram_media(msg):
                return
            variants = await self._message_variants(msg)
            if not variants:
                return
            text = variants[0]
            if await self.handle_owner_command(text) or await self.handle_interview(text):
                return
            low = _norm(text)
            if await self._handle_instagram_text(text, yes=low in YES, no=low in NO):
                return
            if await self._quick_auto_reply(text) or await self._handle_quick_reply(text):
                return
            text = self._drop_rejected_draft(text)
            await self.handle_command(text, from_voice=bool(msg.voice or msg.audio), variants=variants)
        except (ClaudeError, VoiceError) as e:
            await self.notify(f"⚠️ {e}")
        except Exception:  # noqa: BLE001
            log.exception("Xabarni qayta ishlashda xato")
            await self.notify("⚠️ Kutilmagan xato yuz berdi, loglarni tekshiring.")

    async def _message_variants(self, msg: Message) -> list[str]:
        """Matnli xabar yoki ovozning bir necha modelda yozib olingan variantlari."""
        if not (msg.voice or msg.audio):
            text = (msg.raw_text or "").strip()
            return [text] if text else []
        audio = await msg.download_media(file=bytes)
        words = [meant for _, meant in self.store.vocabulary()][:20]
        variants = await self.stt.transcribe_variants(
            audio, names=words + await self._known_names(), context=self._listening_context(),
        )
        self._keep_voice(audio, variants)
        if not variants:
            await self.notify("🎙 Ovozni eshita olmadim. Yana bir marta, mikrofonga yaqinroq gapirib ko'ring.")
        return variants

    def _listening_context(self) -> str:
        """Ovozni eshitadigan modelga: oxirgi suhbat va egasi o'rgatgan so'zlar."""
        if not self.s.share_chat_names:
            return ""
        lines = [f"{'Egasi' if role == 'owner' else 'Yordamchi'}: {' '.join(text.split())[:200]}"
                 for role, text in self.store.recent_dialog(8)]
        fixes = "; ".join(f"{heard} -> {meant}" for heard, meant in self.store.vocabulary(40))
        if fixes:
            lines.append(f"Oldin noto'g'ri eshitilgan so'zlar: {fixes}")
        return "\n".join(lines)

    def _keep_voice(self, audio: bytes, variants: list[str], keep: int = 30) -> None:
        """Oxirgi ovozli buyruqlar shu kompyuterda qoladi: tanib olishni tekshirish va sozlash uchun."""
        try:
            folder = self.s.data_dir / "voice"
            folder.mkdir(parents=True, exist_ok=True)
            stem = datetime.now(self.s.tz).strftime("%Y%m%d-%H%M%S-%f")
            (folder / f"{stem}.ogg").write_bytes(audio)
            (folder / f"{stem}.txt").write_text("\n".join(variants), encoding="utf-8")
            for ext in ("ogg", "txt"):
                for old in sorted(folder.glob(f"*.{ext}"))[:-keep]:
                    old.unlink()
        except OSError:
            log.exception("Ovoz nusxasi saqlanmadi")

    async def _known_names(self) -> list[str]:
        names = self.store.assignee_names()
        if self.s.share_chat_names:
            try:
                names = names + await self.directory.recent_names()
            except Exception:  # noqa: BLE001
                log.exception("Chatlar ro'yxati olinmadi")
        return list(dict.fromkeys(names))

    async def _handle_quick_reply(self, text: str) -> bool:
        """'ha' / 'yo'q' / raqam — oxirgi qoralamaga javob."""
        low = _norm(text)
        draft_id = self.store.latest_pending_draft()
        if draft_id is None:
            return False
        payload, _ = self.store.get_draft(draft_id)
        # Bitta buyruqdan bir nechta xabar chiqqan bo'lsa, javob hammasiga tegishli
        group = [i for i, p in self.store.pending_drafts()
                 if i == draft_id or (payload.get("batch") and p.get("batch") == payload["batch"])]
        if payload["stage"] == "confirm" and (low in YES or AS_TEXT.fullmatch(low)):
            for i in group:
                await self.confirm_draft(i)
            return True
        if low in NO:
            for i in group:
                await self.cancel_draft(i)
            return True
        if payload["stage"] in {"choose_recipient", "choose_chat"} and re.fullmatch(r"\d{1,2}", low):
            await self.pick_candidate(draft_id, int(low) - 1)
            return True
        return False

    def _hold_auto_send(self) -> None:
        """Egasi yozayotganda (balki xabarni o'zgartirayotgandir) qoralama o'zi ketib qolmasin."""
        until = datetime.now(UTC) + timedelta(minutes=2)
        for draft_id, payload in self.store.pending_drafts():
            at = payload.get("auto_send_at")
            if at and datetime.fromisoformat(at) < until:
                payload["auto_send_at"] = until.isoformat()
                self.store.update_draft(draft_id, payload)

    def _pending_text(self) -> str:
        lines = []
        for status, label in (("pending", "javob kutmoqda"), ("scheduled", "rejalashtirilgan")):
            for i, p in self.store.pending_drafts(status):
                if p.get("stage") != "confirm":
                    continue
                due = " ".join(x for x in (p["due_date"], p["due_time"]) if x) or "yo'q"
                at = p.get("send_at")
                when = datetime.fromisoformat(at).astimezone(self.s.tz).strftime("%Y-%m-%d %H:%M") if at else "darhol"
                if p.get("repeat"):
                    when = rec.describe(p["repeat"], p["clock"])
                lines.append(f"Xabar {i} ({label}, {'oddiy xabar' if p.get('kind') == 'message' else 'vazifa'}). "
                             f"Kimga: {p['recipient']['name']}. Mazmuni: {p['task']}. Muddat: {due}. "
                             f"Yuborish vaqti: {when}. Matni: {p['message']}")
        return "\n".join(lines[-10:] + self._instagram_pending_text())

    def _drop_rejected_draft(self, text: str) -> str:
        """"Yo'q, Abdullohga ayt ..." — eski qoralama bekor bo'ladi, qolgani yangi buyruq."""
        first, _, rest = text.strip().partition(" ")
        if rest and _norm(first) in {"yo'q", "yoq", "нет", "bekor"}:
            drafts = self.store.pending_drafts()
            # Bir nechta bo'lsa, qaysi biri ekanini Claude suhbatdan aniqlaydi
            if len(drafts) == 1:
                self.store.set_draft_status(drafts[0][0], "cancelled")
        return text

    # ------------------------------------------------------------------ commands
    async def handle_command(self, text: str, from_voice: bool = False, variants: list[str] | None = None) -> None:
        now = datetime.now(self.s.tz)
        dialog = self.store.recent_dialog()
        parsed = await self.claude.parse_command(
            text, now, self._tasks_context(),
            from_voice=from_voice, known_names=await self._known_names(),
            dialog=dialog, pending=self._pending_text(),
            variants=variants, vocabulary=self.store.vocabulary(),
            profile=self.store.get_memory("profile"),
        )
        log.info("Niyat: %s", parsed)
        understood = parsed.get("understood") or text
        self.store.add_dialog("owner", understood if from_voice else text)
        self._maybe_update_profile()
        for w in parsed.get("learned") or []:
            if w["heard"].strip() and w["meant"].strip():
                self.store.learn_word(w["heard"], w["meant"])
        if from_voice:
            await self.notify(f"🎙 Tushundim: {understood}")

        commands = parsed.get("commands") or []
        batch = now.isoformat() if len(commands) > 1 else None
        for intent in commands:
            try:
                await self._run_intent({**intent, "batch": batch, "_from_voice": from_voice}, text)
            except (ClaudeError, VoiceError) as e:
                # Bittasi bajarilmasa ham qolganlari davom etadi
                await self.notify(f"⚠️ {intent.get('task') or 'Buyruq'}: {e}")

    def _tasks_context(self) -> str:
        lines = [fmt.open_tasks_summary(self.store.open_tasks())]
        lines += [f"Takrorlanuvchi {self._recurring_line(r)}" for r in self.store.recurrences()]
        return "\n".join(x for x in lines if x)

    async def _run_intent(self, intent: dict, text: str) -> None:
        action = intent["action"]
        draft_id = intent.get("draft_id") or 0
        if action == "cancel_draft":
            if self._ig_draft(draft_id, "instagram", "ig_scheduled"):
                await self.cancel_instagram(draft_id)
            else:
                await self.cancel_draft(draft_id)
            return
        if action == "edit_instagram":
            await self.reedit_instagram(draft_id, intent.get("task") or text)
            return
        if action == "caption_instagram":
            await self.rewrite_instagram_caption(draft_id, intent.get("task") or text)
            return
        if action == "schedule_instagram":
            await self.schedule_instagram(draft_id, self._send_at(intent) if intent.get("send_time") else None)
            return
        if action in {"assign_task", "send_message"} and draft_id:
            found = self.store.get_draft(draft_id)
            if found and found[1] in ACTIVE:
                intent["replaces_task_id"] = intent.get("replaces_task_id") or found[0].get("replaces_task_id") or 0
                self.store.set_draft_status(draft_id, "cancelled")

        if action == "weekly_report":
            await self.weekly_report()
        elif action == "list_recurring":
            await self.list_recurring()
        elif action == "cancel_recurring":
            await self.stop_recurring(intent.get("recurring_id") or 0)
        elif action in {"assign_task", "send_message"}:
            await self.start_assignment(intent)
        elif action == "personal_task":
            await self.add_personal_task(intent)
        elif action == "list_tasks":
            await self.list_tasks(intent.get("list_scope") or "all")
        elif action == "worker_history":
            await self.worker_history(intent["recipient_query"])
        elif action == "summarize_files":
            await self.start_file_summary(intent)
        elif action == "remember":
            await self.remember(intent.get("memory_fact") or text)
        elif action == "prayer_times":
            await self.show_prayer_times(intent.get("list_scope") or "today")
        elif action == "read_aloud":
            await self.read_last_aloud()
        elif action in {"complete_task", "cancel_task"}:
            await self.change_status(intent["task_id"], "done" if action == "complete_task" else "cancelled")
        else:
            reply = intent.get("reply") or await self.claude.answer(text)
            await self.notify(reply)
            if self._wants_voice(intent):
                await self.speak_to_owner(reply)
            return
        # Ro'yxat yoki hisobotni ovozda so'ragan bo'lsa, hozir chiqqan javobni o'qib beramiz.
        # Fayl xulosasi o'zi o'qiladi (_summarize_collected), chunki chat tanlash keyinroq bo'lishi mumkin.
        if self._wants_voice(intent) and action in VOICE_READABLE:
            await self.read_last_aloud()

    async def add_personal_task(self, intent: dict) -> None:
        if rec.is_valid(intent.get("repeat")):
            await self.add_personal_recurring(intent)
            return
        due_date, due_time = intent["due_date"] or None, intent["due_time"] or None
        if due_time and not due_date:
            due_date = datetime.now(self.s.tz).strftime("%Y-%m-%d")
        task = self.store.add_task(
            description=intent["task"],
            assignee_id=None,
            assignee_name=self.owner_name,
            due_date=due_date,
            due_time=due_time,
            remind_at=self._remind_at(due_date, due_time),
        )
        self._close_replaced(intent.get("replaces_task_id"))
        await self.notify(f"📝 Saqlandi\n\n{fmt.task_card(task, self._today())}\n{self._reminder_note(task)}")

    def _close_replaced(self, task_id: int | None) -> None:
        """O'zgartirilgan vazifaning eski nusxasi ro'yxatda qolmasin."""
        old = self.store.get_task(task_id) if task_id else None
        if old and old.status == "open":
            self.store.set_status(old.id, "cancelled")

    async def list_tasks(self, scope: str) -> None:
        now = datetime.now(self.s.tz)
        today = now.date()
        if scope == "today":
            await self.notify(fmt.task_list("Bugungi vazifalar", self.store.tasks_on(today.isoformat()), now))
        elif scope == "tomorrow":
            await self.notify(fmt.task_list("Ertangi vazifalar", self.store.tasks_on(fmt.tomorrow(today)), now))
        else:
            await self.notify(fmt.task_list("Ochiq vazifalar", self.store.open_tasks(), now))

    async def worker_history(self, query: str) -> None:
        results = await self.directory.search(query) if query else []
        tasks: list[Task] = []
        if results:
            tasks = self.store.last_tasks_for(results[0].peer_id)
        if not tasks and query:
            tasks = self.store.find_assignee_tasks_by_name(query)
        name = tasks[0].assignee_name if tasks else (results[0].name if results else query)
        await self.notify(fmt.worker_history(name, tasks, self._today(), self.s.tz))

    async def change_status(self, task_id: int, status: str) -> None:
        task = self.store.get_task(task_id) if task_id else None
        if not task:
            await self.notify("Bunday raqamli vazifa topilmadi. Masalan: \"#5 bajarildi\".")
            return
        self.store.set_status(task_id, status)
        label = {"done": "✅ Bajarildi", "cancelled": "✖️ Bekor qilindi", "open": "↩️ Qayta ochildi"}[status]
        await self.notify(f"{label}: #{task_id} {task.description}")

    # ------------------------------------------------------------------ assignment pipeline
    async def start_assignment(self, intent: dict) -> None:
        query = intent["recipient_query"]
        if not query:
            await self.notify("Vazifani kimga berishni tushunmadim. Ismini yoki guruh nomini ayting.")
            return
        results = await self.directory.search(query)
        if not results:
            await self.directory.refresh()
            results = await self.directory.search(query)
        if not results:
            await self.notify(f"\"{query}\" kontaktlar va chatlar orasidan topilmadi.")
            return
        if Directory.is_confident(results):
            await self.prepare_message(intent, results[0])
            return
        draft_id = self.store.save_draft(
            {"stage": "choose_recipient", "intent": intent, "candidates": [c.__dict__ for c in results]}
        )
        lines = [f"\"{query}\" bo'yicha bir nechta moslik bor. Kimga yuboray? (raqamini yozing)"]
        lines += [f"{i + 1}. {c.label()}" for i, c in enumerate(results)]
        buttons = None
        if self.bot:
            buttons = [[Button.inline(f"{i + 1}. {c.label()}"[:60], f"pick:{draft_id}:{i}")] for i, c in enumerate(results)]
            buttons.append([Button.inline("❌ Bekor qilish", f"cancel:{draft_id}")])
        await self.notify("\n".join(lines), buttons=buttons)

    async def pick_candidate(self, draft_id: int, index: int) -> None:
        found = self.store.get_draft(draft_id)
        if not found or found[1] != "pending":
            return
        payload, _ = found
        cands = payload.get("candidates") or []
        if not 0 <= index < len(cands):
            await self.notify("Noto'g'ri raqam.")
            return
        self.store.set_draft_status(draft_id, "cancelled")
        if payload["stage"] == "choose_chat":
            await self.summarize_files(payload["intent"], Candidate(**cands[index]))
        else:
            await self.prepare_message(payload["intent"], Candidate(**cands[index]))

    async def prepare_message(self, intent: dict, recipient: Candidate) -> None:
        due_date, due_time = intent["due_date"] or None, intent["due_time"] or None
        if due_time and not due_date:
            due_date = datetime.now(self.s.tz).strftime("%Y-%m-%d")
        due_label = " ".join(x for x in (due_date, due_time) if x)
        is_task = intent["action"] != "send_message"
        repeat, clock = None, ""
        if rec.is_valid(intent.get("repeat")):
            repeat = rec.normalize(intent["repeat"], datetime.now(self.s.tz))
            clock = intent.get("send_time") or self.s.morning_time.strftime("%H:%M")
            due_date, due_label = None, f"o'sha kuni soat {due_time} gacha" if due_time else ""
        send_at = None if repeat else self._send_at(intent)
        history = await self.context.get(recipient.peer_id)

        composed = await self.claude.compose_task_message(
            task=intent["task"],
            recipient_name=recipient.name,
            due_label=due_label,
            chat_history=history,
            default_language=self.s.default_language,
            owner_name=self.owner_name,
            # Keyinroq ketadigan xabarda "bugun/ertaga" o'sha kunga nisbatan bo'lishi kerak
            now=send_at.astimezone(self.s.tz) if send_at else datetime.now(self.s.tz),
            is_task=is_task,
            repeat_text=rec.describe(repeat, clock) if repeat else "",
            style_samples=self.style_text(),
        )
        qc = await self.claude.quality_check(
            message=composed["message"], task=intent["task"], due_label=due_label, chat_history=history
        )
        final = (qc.get("final_message") or composed["message"]).strip()
        payload = {
            "stage": "confirm",
            "kind": "task" if is_task else "message",
            "batch": intent.get("batch"),
            "repeat": repeat,
            "clock": clock,
            "send_at": send_at.isoformat() if send_at else None,
            "recipient": recipient.__dict__,
            "task": intent["task"],
            "due_date": due_date,
            "due_time": due_time,
            "message": final,
            "language": composed["language"],
            "replaces_task_id": intent.get("replaces_task_id") or 0,
            "qc_issues": qc.get("issues") or [],
        }
        # auto: sizga ko'rsatadi va AUTO_SEND_MINUTES ichida bekor qilmasangiz o'zi yuboradi
        # confirm: sifat nazoratidan o'tgan xabar shunday kutadi, qolganlari tasdiqni kutadi
        auto_send = self.s.auto_send_minutes > 0 and (
            self.s.send_policy == "auto" or (self.s.send_policy == "confirm" and bool(qc.get("approved"))))
        if auto_send:
            soonest = datetime.now(UTC) + timedelta(minutes=self.s.auto_send_minutes)
            payload["auto_send_at"] = max(soonest, send_at or soonest).isoformat()
        draft_id = self.store.save_draft(payload)

        if self.s.send_policy == "auto" and not auto_send:  # AUTO_SEND_MINUTES=0: kutmasdan
            await self.confirm_draft(draft_id)
            return

        issues = ""
        if payload["qc_issues"]:
            issues = "\n\nSifat nazorati izohlari:\n- " + "\n- ".join(payload["qc_issues"])
        if repeat:
            ask = f"🔁 {rec.describe(repeat, clock)} aynan shu matn yuboriladi.\nTasdiqlash: ha. To'xtatish: yo'q."
            if auto_send:
                ask += f"\n⏱ Javob bermasangiz, {self.s.auto_send_minutes} daqiqadan keyin o'zi yoqiladi."
        elif auto_send and send_at:
            ask = (f"🕒 {self._send_text(send_at.isoformat())} da yuboriladi.\n"
                   "Bekor qilish: yo'q.")
        elif auto_send:
            ask = (f"⏱ {self.s.auto_send_minutes} daqiqadan keyin o'zi yuboriladi.\n"
                   "Bekor qilish: yo'q. Hozir yuborish: ha.")
        else:
            ask = "Yuboraymi? (ha / yo'q)"
        text = (
            f"📤 Yuborishga tayyor\n\n👤 Kimga: {recipient.label()}\n"
            + (f"📅 Muddat: {due_label if repeat else self._due_text(due_date, due_time)}\n"
               if is_task and (due_label or not repeat) else "")
            + "\n"
            f"💬 Xabar:\n{final}{issues}\n\n{ask}"
        )
        buttons = None
        if self.bot:
            send_label = "✅ Hozir yuborish" if auto_send else "✅ Yuborish"
            buttons = [[Button.inline("❌ Bekor qilish", f"cancel:{draft_id}"), Button.inline(send_label, f"send:{draft_id}")]]
        await self.notify(text, buttons=buttons)

    async def cancel_draft(self, draft_id: int) -> None:
        found = self.store.get_draft(draft_id)
        if not found or found[1] not in ACTIVE:
            await self.notify("Bekor qilinadigan xabar topilmadi: u yuborilgan yoki avval bekor qilingan.")
            return
        self.store.set_draft_status(draft_id, "cancelled")
        name = (found[0].get("recipient") or {}).get("name")
        await self.notify(f"✖️ Bekor qilindi: {name} uchun xabar." if name else "✖️ Bekor qilindi.")

    async def confirm_draft(self, draft_id: int) -> None:
        found = self.store.get_draft(draft_id)
        if not found or found[1] not in ACTIVE:
            await self.notify("Bu qoralama allaqachon yuborilgan yoki bekor qilingan.")
            return
        payload, _ = found
        if payload["stage"] != "confirm":
            return
        recipient = Candidate(**payload["recipient"])
        if payload.get("repeat"):
            await self._start_recurring(draft_id, payload)
            return
        send_at = payload.get("send_at")
        if send_at and datetime.fromisoformat(send_at) > datetime.now(UTC):
            payload["auto_send_at"] = send_at
            self.store.update_draft(draft_id, payload)
            self.store.set_draft_status(draft_id, "scheduled")
            await self.notify(f"🕒 Rejalashtirildi\n\n👤 {recipient.label()}\n📅 {self._send_text(send_at)} da yuboriladi",
                              buttons=self._cancel_button(draft_id))
            return
        self.store.set_draft_status(draft_id, "sent")
        delivered_as = await self.deliver(recipient.peer_id, payload["message"])
        if payload.get("kind") == "message":
            self._close_replaced(payload.get("replaces_task_id"))
            await self.notify(f"✅ Yuborildi ({delivered_as})\n\n👤 {recipient.label()}\n💬 {payload['message']}")
            return
        task = self.store.add_task(
            description=payload["task"],
            assignee_id=recipient.peer_id,
            assignee_name=recipient.name,
            due_date=payload["due_date"],
            due_time=payload["due_time"],
            remind_at=self._future_remind_at(payload),
            message_text=payload["message"],
            language=payload["language"],
            sent=True,
            recurrence_id=payload.get("recurrence_id"),
        )
        self._close_replaced(payload.get("replaces_task_id"))
        await self.notify(f"✅ Yuborildi ({delivered_as})\n\n{fmt.task_card(task, self._today())}\n{self._reminder_note(task)}"
                          f"\n\n💬 {payload['message']}")

    def _cancel_button(self, draft_id: int):
        return [[Button.inline("❌ Bekor", f"cancel:{draft_id}")]] if self.bot else None

    def _send_text(self, send_at: str) -> str:
        at = datetime.fromisoformat(send_at).astimezone(self.s.tz)
        return f"{fmt.day_name(at.strftime('%Y-%m-%d'), self._today())}, soat {at.strftime('%H:%M')}"

    def _send_at(self, intent: dict) -> datetime | None:
        """"Ertaga 12 da yoz" -> yuborish vaqti (UTC). O'tib ketgan yoki aytilmagan bo'lsa None."""
        day, clock = intent.get("send_date") or "", intent.get("send_time") or ""
        if not day and not clock:
            return None
        day = day or self._today().isoformat()
        clock = clock or self.s.morning_time.strftime("%H:%M")
        at = datetime.strptime(f"{day} {clock}", "%Y-%m-%d %H:%M").replace(tzinfo=self.s.tz)
        return at.astimezone(UTC) if at > datetime.now(self.s.tz) else None

    async def _ask_late(self, draft_id: int, payload: dict) -> None:
        """Kompyuter o'chiq bo'lgan: eskirgan xabarni so'ramasdan yubormaymiz."""
        payload.pop("auto_send_at", None)
        payload["send_at"] = None
        self.store.update_draft(draft_id, payload)
        self.store.set_draft_status(draft_id, "pending")
        buttons = None
        if self.bot:
            buttons = [[Button.inline("✅ Yuborish", f"send:{draft_id}"), Button.inline("❌ Bekor", f"cancel:{draft_id}")]]
        await self.notify(
            f"⏸ Yordamchi o'chiq bo'lgani uchun bu xabar vaqtida yuborilmadi.\n👤 {payload['recipient']['name']}\n\n"
            f"{payload['message']}\n\nHozir yuboraymi? (ha / yo'q)", buttons=buttons)

    async def auto_send_tick(self) -> None:
        """Egasi javob bermagan qoralamalarni belgilangan vaqtda yuboradi."""
        now = datetime.now(UTC)
        for draft_id, payload in self.store.pending_drafts() + self.store.pending_drafts("scheduled"):
            at = payload.get("auto_send_at")
            if not at or payload.get("stage") != "confirm" or datetime.fromisoformat(at) > now:
                continue
            name = payload["recipient"]["name"]
            if now - datetime.fromisoformat(at) > timedelta(minutes=10):
                await self._ask_late(draft_id, payload)
                continue
            try:
                await self.confirm_draft(draft_id)
            except Exception:  # noqa: BLE001
                log.exception("Avtomatik yuborilmadi: qoralama %s", draft_id)
                await self.notify(f"⚠️ {name} uchun xabar yuborilmadi. Chatni tekshirib, buyruqni qayta bering.")

    async def deliver(self, peer_id: int, text: str) -> str:
        """Chat va guruhlarga xabar faqat matn ko'rinishida ketadi."""
        await self.send_as_owner(peer_id, text)
        return "matn"

    # ------------------------------------------------------------------ reminders
    def _today(self) -> date:
        return datetime.now(self.s.tz).date()

    def _due_text(self, due_date: str | None, due_time: str | None) -> str:
        if not due_date:
            return "ko'rsatilmagan"
        return fmt.day_name(due_date, self._today()) + (f", soat {due_time}" if due_time else "")

    def _remind_at(self, due_date: str | None, due_time: str | None) -> datetime | None:
        return compute_remind_at(due_date, due_time, self.s.tz, self.s.morning_time, self.s.remind_before_minutes)

    def _future_remind_at(self, payload: dict) -> datetime | None:
        at = self._remind_at(payload["due_date"], payload["due_time"])
        if payload.get("recurrence_id") and at and at <= datetime.now(UTC):
            return None  # takrorlanuvchi vazifa hozirgina yuborildi, darhol yana eslatmaymiz
        return at

    def _reminder_note(self, task: Task) -> str:
        if not task.remind_at:
            return "Eslatma qo'yilmadi." if task.due_date else "Muddat ko'rsatilmagani uchun eslatma qo'yilmadi."
        at = datetime.fromisoformat(task.remind_at).astimezone(self.s.tz)
        if at <= datetime.now(self.s.tz):
            return "⏰ Eslatma vaqti o'tib ketgan — hozir eslatiladi."
        return f"⏰ Eslatma: {fmt.day_name(at.strftime('%Y-%m-%d'), self._today())}, soat {at.strftime('%H:%M')}"

    async def reminder_tick(self) -> None:
        for task in self.store.due_reminders(datetime.now(UTC)):
            self.store.mark_reminded(task.id)
            if self.s.track_completion and not task.is_personal and fmt.is_overdue(task, datetime.now(self.s.tz)):
                continue  # overdue_tick o'zi eslatadi
            try:
                await self.send_reminder(task)
            except Exception:  # noqa: BLE001
                log.exception("Eslatma yuborilmadi: #%s", task.id)

    async def send_reminder(self, task: Task) -> None:
        if task.is_personal:
            await self.notify(f"⏰ Eslatma\n\n{fmt.task_card(task, self._today())}")
            return
        await self.notify(f"⏰ Eslatma\n\n{fmt.task_card(task, self._today())}")
        if self.s.remind_assignees and task.assignee_id:
            await self._remind_assignee(task)

    async def _remind_assignee(self, task: Task, overdue: bool = False) -> None:
        history = await self.context.get(task.assignee_id)
        try:
            text = await self.claude.compose_reminder(
                task=task.description,
                due_label=task.due_label(),
                chat_history=history,
                default_language=task.language or self.s.default_language,
                now=datetime.now(self.s.tz),
                overdue=overdue,
            )
        except ClaudeError:
            text = f"Eslatma: {task.description} ({task.due_label()})"
        await self.send_as_owner(task.assignee_id, text)

    async def calendar_tick(self) -> None:
        try:
            await self.calendar.sync()
        except CalendarAuthError as e:
            # Noto'g'ri parol bilan qayta-qayta urinmaymiz
            self.calendar.disabled = True
            await self.notify(f"⚠️ {e}. Kalendar to'xtatildi. ISHGA-TUSHIRISH.bat ni ochib, yangi parol yozing.")
        except CalendarError as e:
            log.warning("Kalendar: %s", e)

    # ------------------------------------------------------------------ recurring
    def _recurring_line(self, r: dict) -> str:
        who = "O'zingiz" if r["kind"] == "personal" else r["payload"]["recipient"]["name"]
        return f"T{r['id']}. {r['payload']['task']} ({who}; {rec.describe(r['repeat'], r['clock'])})"

    async def list_recurring(self) -> None:
        items = self.store.recurrences()
        if not items:
            await self.notify("🔁 Takrorlanuvchi vazifa yo'q.")
            return
        out = [f"🔁 Takrorlanuvchilar ({len(items)} ta)"]
        for r in items:
            who = "O'zingiz" if r["kind"] == "personal" else r["payload"]["recipient"]["name"]
            out.append(f"\nT{r['id']}. {r['payload']['task']}\n      👤 {who}\n      📅 {rec.describe(r['repeat'], r['clock'])}")
        await self.notify("\n".join(out) + "\n\nTo'xtatish uchun: \"T1 ni to'xtat\".")

    async def stop_recurring(self, rec_id: int) -> None:
        item = next((r for r in self.store.recurrences() if r["id"] == rec_id), None)
        if not item:
            await self.notify("Bunday takrorlanuvchi vazifa topilmadi. Ro'yxat uchun: \"takrorlanuvchilarni ko'rsat\".")
            return
        self.store.stop_recurrence(rec_id)
        if item["kind"] == "personal":
            for task in self.store.open_occurrences(rec_id):
                self.store.set_status(task.id, "cancelled")
        await self.notify(f"✖️ Takrorlash to'xtatildi: {self._recurring_line(item)}")

    async def add_personal_recurring(self, intent: dict) -> None:
        now = datetime.now(self.s.tz)
        repeat = rec.normalize(intent["repeat"], now)
        clock = intent["due_time"] or intent.get("send_time") or self.s.morning_time.strftime("%H:%M")
        first = rec.next_occurrence(repeat, clock, now, self.s.tz)
        rec_id = self.store.add_recurrence("personal", {"task": intent["task"]}, repeat, clock, first)
        task = self._add_occurrence(rec_id, intent["task"], first)
        self._close_replaced(intent.get("replaces_task_id"))
        await self.notify(
            f"🔁 Saqlandi\n\n📌 {task.description}\n📅 {rec.describe(repeat, clock)}\n{self._reminder_note(task)}",
            buttons=[[Button.inline("✖️ To'xtatish", f"stoprec:{rec_id}")]] if self.bot else None)

    def _add_occurrence(self, rec_id: int, description: str, at: datetime) -> Task:
        day, clock = at.strftime("%Y-%m-%d"), at.strftime("%H:%M")
        remind = max(self._remind_at(day, clock), datetime.now(UTC))
        return self.store.add_task(description=description, assignee_id=None, assignee_name=self.owner_name,
                                   due_date=day, due_time=clock, remind_at=remind, recurrence_id=rec_id)

    async def _start_recurring(self, draft_id: int, payload: dict) -> None:
        repeat, clock = payload["repeat"], payload["clock"]
        first = rec.next_occurrence(repeat, clock, datetime.now(self.s.tz), self.s.tz)
        template = {k: v for k, v in payload.items() if k not in {"repeat", "clock", "auto_send_at", "batch", "replaces_task_id"}}
        rec_id = self.store.add_recurrence(payload["kind"], template, repeat, clock, first)
        self.store.set_draft_status(draft_id, "sent")
        self._close_replaced(payload.get("replaces_task_id"))
        await self.notify(
            f"🔁 Yoqildi\n\n👤 {payload['recipient']['name']}\n📅 {rec.describe(repeat, clock)}\n"
            f"Birinchi marta: {self._send_text(first.isoformat())}",
            buttons=[[Button.inline("✖️ To'xtatish", f"stoprec:{rec_id}")]] if self.bot else None)

    async def recurrence_tick(self) -> None:
        now = datetime.now(self.s.tz)
        for r in self.store.recurrences():
            due = datetime.fromisoformat(r["next_run"]).astimezone(self.s.tz)
            if due > now:
                continue
            following = rec.next_occurrence(r["repeat"], r["clock"], now, self.s.tz)
            self.store.set_next_run(r["id"], following)  # avval belgilaymiz: xato bo'lsa ham ikki marta ketmasin
            try:
                if r["kind"] == "personal":
                    # Oxirgi o'tgani ochiq qoladi, undan oldingilari ro'yxatni to'ldirmasin
                    for old in self.store.open_occurrences(r["id"]):
                        if (old.due_date, old.due_time) < (due.strftime("%Y-%m-%d"), due.strftime("%H:%M")):
                            self.store.set_status(old.id, "cancelled")
                    self._add_occurrence(r["id"], r["payload"]["task"], following)
                    continue
                payload = {**r["payload"], "recurrence_id": r["id"]}
                if payload["kind"] == "task":
                    payload["due_date"] = now.strftime("%Y-%m-%d")
                draft_id = self.store.save_draft(payload)
                if now - due > timedelta(minutes=10):
                    await self._ask_late(draft_id, payload)
                else:
                    await self.confirm_draft(draft_id)
            except Exception:  # noqa: BLE001
                log.exception("Takrorlanuvchi vazifa bajarilmadi: T%s", r["id"])
                await self.notify(f"⚠️ Takrorlanuvchi vazifa bajarilmadi: {self._recurring_line(r)}")

    # ------------------------------------------------------------------ completion tracking
    async def _on_worker_message(self, event: events.NewMessage.Event) -> None:
        peer = event.chat_id
        if peer in self._reply_checks or not self.store.open_tasks_for(peer):
            return
        # Ketma-ket yozilgan xabarlarni birga o'qish uchun biroz kutamiz
        self._reply_checks[peer] = asyncio.create_task(self._check_reply_later(peer, 20 if event.is_private else 60))

    async def _check_reply_later(self, peer: int, delay: int) -> None:
        try:
            await asyncio.sleep(delay)
        finally:
            self._reply_checks.pop(peer, None)
        await self.check_replies(peer)

    async def _check_all_replies(self) -> None:
        for peer in self.store.assignees_with_open_tasks():
            await self.check_replies(peer)

    async def check_replies(self, peer: int) -> None:
        try:
            done = await self.tracker.check(peer)
        except Exception:  # noqa: BLE001
            log.exception("Ishchi javobi tekshirilmadi: %s", peer)
            return
        for task, evidence in done:
            await self.notify(
                f"✅ {task.assignee_name} vazifani bajardi\n\n📌 #{task.id} {task.description}\n💬 \"{evidence}\"",
                buttons=[[Button.inline("↩️ Hali bajarilmagan", f"reopen:{task.id}")]] if self.bot else None)

    async def overdue_tick(self) -> None:
        """Muddati o'tgan vazifani bir marta eslatadi (faqat kunduzi)."""
        now = datetime.now(self.s.tz)
        if not self.s.morning_time <= now.time() < QUIET_FROM:
            return
        for task in self.store.overdue_unnotified():
            due = datetime.strptime(f"{task.due_date} {task.due_time or '00:00'}", "%Y-%m-%d %H:%M").replace(tzinfo=self.s.tz)
            if task.due_time:
                ask_at = due + timedelta(minutes=15)
            else:
                ask_at = datetime.combine(due.date() + timedelta(days=1), self.s.morning_time, tzinfo=self.s.tz)
            if now < ask_at:
                continue
            await self.check_replies(task.assignee_id)  # balki allaqachon javob bergandir
            if self.store.get_task(task.id).status != "open":
                continue
            self.store.mark_overdue_notified(task.id)
            remind = self.s.remind_assignees and now - ask_at < timedelta(days=2)
            try:
                if remind:
                    await self._remind_assignee(task, overdue=True)
            except Exception:  # noqa: BLE001
                log.exception("Muddati o'tgan vazifa eslatilmadi: #%s", task.id)
                remind = False
            note = "Ishchiga eslatma yubordim." if remind else "Ishchiga eslatma yuborilmadi."
            await self.notify(f"🔴 Muddati o'tdi\n\n{fmt.task_card(task, self._today())}\n{note}",
                              buttons=[[Button.inline("✅ Bajarilgan", f"done:{task.id}")]] if self.bot else None)

    # ------------------------------------------------------------------ reports
    async def weekly_tick(self) -> None:
        now = datetime.now(self.s.tz)
        day = now.date() - timedelta(days=(now.isoweekday() - self.s.weekly_report_day) % 7)
        planned = datetime.combine(day, self.s.weekly_report_time, tzinfo=self.s.tz)
        if planned > now:
            planned -= timedelta(days=7)
        last = self.store.get_value("weekly_report")
        if last == planned.isoformat():
            return
        self.store.set_value("weekly_report", planned.isoformat())
        if last is not None:  # birinchi o'rnatishda o'tgan hafta uchun yubormaymiz
            await self.weekly_report()

    async def weekly_report(self) -> None:
        now = datetime.now(self.s.tz)
        start = now - timedelta(days=7)
        await self.notify(fmt.weekly_report(self.store.closed_between(start, now), self.store.open_tasks(1000), start, now))

    async def daily_digest(self) -> None:
        now = datetime.now(self.s.tz)
        await self.notify(fmt.task_list("Ertangi vazifalar", self.store.tasks_on(fmt.tomorrow(now.date())), now))

    # ------------------------------------------------------------------ prayer times
    def _ramadan_day(self, d: date) -> int:
        return pr.ramadan_day(d, self.s.ramadan_start)

    def prayer_events(self, d: date) -> list[tuple[datetime, str]]:
        """Shu kungi eslatmalar: (vaqt, matn)."""
        t = self.prayer.day(d)
        hm = {k: v.strftime("%H:%M") for k, v in t.items()}
        rday = self._ramadan_day(d) if self.s.ramadan_reminders else 0
        events: list[tuple[datetime, str]] = []
        if self.s.prayer_reminders:
            before = timedelta(minutes=self.s.prayer_remind_before)
            for key in self.s.prayer_list:
                if key == "shom" and rday:
                    continue  # Ramazonda shom o'rniga iftorlik eslatmasi
                name = pr.NAMES[key]
                head = (f"🕌 {name} vaqtiga {self.s.prayer_remind_before} daqiqa qoldi ({hm[key]})"
                        if before else f"🕌 {name} vaqti kirdi ({hm[key]})")
                if key == "bomdod":
                    head += f"\nQuyosh chiqishi: {hm['quyosh']}"
                events.append((t[key] - before, head))
        if rday:
            title = f"Ramazonning {rday}-kuni"
            if self.s.suhoor_remind_before:
                events.append((t["bomdod"] - timedelta(minutes=self.s.suhoor_remind_before),
                               f"🌙 Saharlik {hm['bomdod']} da tugaydi, {self.s.suhoor_remind_before} daqiqa qoldi.\n{title}"))
            if self.s.iftar_remind_before:
                events.append((t["shom"] - timedelta(minutes=self.s.iftar_remind_before),
                               f"🌙 Iftorlikka {self.s.iftar_remind_before} daqiqa qoldi ({hm['shom']})"))
            events.append((t["shom"], f"🌙 Iftorlik vaqti! ({hm['shom']})\n{title}. Ro'zangiz qabul bo'lsin."))
        if self.s.ramadan_reminders and not rday and self._ramadan_day(d + timedelta(days=1)) == 1:
            nxt = self.prayer.day(d + timedelta(days=1))
            events.append((t["xufton"], f"🌙 Ertaga Ramazon oyi boshlanadi (taxminiy sana).\n"
                                        f"Saharlik {nxt['bomdod'].strftime('%H:%M')} gacha, "
                                        f"iftorlik {nxt['shom'].strftime('%H:%M')} da."))
        return sorted(events)

    async def prayer_tick(self) -> None:
        now = datetime.now(self.s.tz)
        last_raw = self.store.get_value("prayer_last")
        last = datetime.fromisoformat(last_raw) if last_raw else now - timedelta(minutes=1)
        due = [(at, text) for at, text in self.prayer_events(now.date()) if last < at <= now]
        if not due:
            return
        self.store.set_value("prayer_last", due[-1][0].isoformat())
        for at, text in due:
            if now - at <= timedelta(minutes=10):  # kompyuter o'chiq bo'lgan paytdagilar yuborilmaydi
                await self.notify(text)

    async def show_prayer_times(self, scope: str = "today") -> None:
        today = self._today()
        d = today + timedelta(days=1) if scope == "tomorrow" else today
        t = {k: v.strftime("%H:%M") for k, v in self.prayer.day(d).items()}
        label = fmt.day_name(d.isoformat(), today)
        lines = [f"🕰 Namoz vaqtlari, Toshkent — {label}", ""]
        lines += [f"{pr.NAMES[k]}: {t[k]}" for k in ("bomdod", "quyosh", "peshin", "asr", "shom", "xufton")]
        rday = self._ramadan_day(d)
        if rday:
            lines += ["", f"🌙 Ramazonning {rday}-kuni", f"Saharlik: {t['bomdod']} gacha", f"Iftorlik: {t['shom']}"]
        else:
            start = self.s.ramadan_start if self.s.ramadan_start and self.s.ramadan_start > d else pr.ramadan_start(d)
            lines += ["", f"🌙 Keyingi Ramazon: taxminan {start.day}-{fmt.MONTHS[start.month - 1]} {start.year}"]
        await self.notify("\n".join(lines))

    # ------------------------------------------------------------------ voice replies to the owner
    @staticmethod
    def _wants_voice(intent: dict) -> bool:
        """Ovozli javob faqat egasi o'zi "ovozli xabarda jo'nat" deb so'raganda."""
        return bool(intent.get("voice_reply"))

    async def read_last_aloud(self) -> None:
        """Yordamchining oxirgi mazmunli javobini ovozli xabar qilib yuboradi."""
        for role, text in reversed(self.store.recent_dialog(40)):
            if role == "assistant" and text.strip() and not text.startswith(("🎙", "🔊", "⚠️", "🕌", "🌙")):
                await self.speak_to_owner(text)
                return
        await self.notify("O'qib beradigan oldingi javob topilmadi.")

    async def speak_to_owner(self, text: str) -> None:
        if not self.voice.tts_enabled:
            await self.notify("⚠️ Ovozli javob uchun .env da ELEVENLABS_VOICE_ID kerak.")
            return
        parts = fmt.speech_chunks(fmt.speakable(text))
        if not parts:
            return
        try:
            for part in parts:
                audio = await self.voice.text_to_speech(part, self.s.default_language)
                f = io.BytesIO(audio)
                f.name = "javob.ogg"
                if self.bot:
                    await self.bot.send_file(self.owner_id, f, voice_note=True)
                else:
                    await self.user.send_file("me", f, voice_note=True, caption=BOT_MARK.strip())
        except VoiceError as e:
            await self.notify(f"⚠️ Ovozli xabar yaratilmadi: {e}")

    # ------------------------------------------------------------------ memory
    async def remember(self, fact: str) -> None:
        fact = fact.strip()
        profile = self.store.get_memory("profile")
        self.store.set_memory("profile", (profile + "\n" if profile else "") + f"- {fact}")
        await self.notify(f"🧠 Eslab qoldim: {fact}")

    def _maybe_update_profile(self) -> None:
        upto = int(self.store.get_memory("profile_upto", "0"))
        if self.store.last_dialog_id() - upto >= self.s.profile_update_every:
            asyncio.create_task(self.update_profile())

    @staticmethod
    def _dialog_lines(rows: list[tuple]) -> str:
        return "\n".join(f"{'Egasi' if role == 'owner' else 'Yordamchi'}: {text[:800]}" for _, role, text, *_ in rows)

    async def update_profile(self) -> None:
        """Yangi suhbatdan "egasi haqida" profilni yangilaydi (fon rejimida)."""
        if self._profile_lock.locked():
            return
        async with self._profile_lock:
            upto = int(self.store.get_memory("profile_upto", "0"))
            rows = self.store.dialog_since(upto)
            if not rows:
                return
            try:
                profile = await self.claude.update_profile(self.store.get_memory("profile"), self._dialog_lines(rows))
            except ClaudeError:
                log.exception("Profil yangilanmadi")
                return
            self.store.set_memory("profile", profile.strip())
            self.store.set_memory("profile_upto", str(rows[-1][0]))

    async def backfill_memory(self) -> None:
        """Birinchi ishga tushishda bot / Saved Messages'dagi eski yozishmalardan profil tuzadi."""
        if self.store.get_memory("backfill_done") or self.s.backfill_limit <= 0:
            return
        chat = self.bot_username if self.bot else "me"
        if not chat:
            return
        try:
            rows: list[tuple] = []
            voices_left = self.s.backfill_voice_limit
            async for m in self.user.iter_messages(chat, limit=self.s.backfill_limit):
                text = (m.raw_text or "").strip()
                role = "owner" if m.out else "assistant"
                if not self.bot and text.startswith(BOT_MARK.strip()):
                    role, text = "assistant", text[len(BOT_MARK.strip()):].strip()
                if role == "owner" and (m.voice or m.audio) and voices_left > 0:
                    voices_left -= 1
                    try:
                        text = await self.stt.speech_to_text(await m.download_media(file=bytes))
                    except VoiceError:
                        continue
                if text and text != "/start":
                    rows.append((m.id, role, text, m.date.isoformat()))
            rows.reverse()
            for i in range(0, len(rows), 200):
                chunk = rows[i:i + 200]
                profile = await self.claude.update_profile(self.store.get_memory("profile"), self._dialog_lines(chunk))
                self.store.set_memory("profile", profile.strip())
            self.store.set_memory("backfill_done", datetime.now(UTC).isoformat())
            self.store.set_memory("profile_upto", str(self.store.last_dialog_id()))
            if rows:
                await self.notify(
                    f"🧠 Avvalgi {len(rows)} ta yozishmangizni o'qib, siz haqingizda eslatmalar tuzdim. "
                    "Ko'rish uchun \"men haqimda nimalarni bilasan?\" deb so'rang."
                )
        except Exception:  # noqa: BLE001
            log.exception("Eski yozishmalarni o'qishda xato")

    # ------------------------------------------------------------------ file summaries
    async def start_file_summary(self, intent: dict) -> None:
        query = intent["recipient_query"]
        if not query:
            await self.notify("Qaysi chatdagi fayllarni ko'rib chiqay? Shaxs yoki guruh nomini ayting.")
            return
        results = await self.directory.search(query)
        if not results:
            await self.directory.refresh()
            results = await self.directory.search(query)
        if not results:
            # "buxgalter", "tahlilchi" kabi lavozim kontakt nomida bo'lmasa — oxirgi chatlardagi fayllardan qidiramiz
            await self.summarize_recent_files(intent, query)
            return
        if Directory.is_confident(results):
            await self.summarize_files(intent, results[0])
            return
        draft_id = self.store.save_draft(
            {"stage": "choose_chat", "intent": intent, "candidates": [c.__dict__ for c in results]}
        )
        lines = [f"\"{query}\" bo'yicha bir nechta moslik bor. Qaysi chatdagi fayllarni o'qiy? (raqamini yozing)"]
        lines += [f"{i + 1}. {c.label()}" for i, c in enumerate(results)]
        buttons = None
        if self.bot:
            buttons = [[Button.inline(f"{i + 1}. {c.label()}"[:60], f"pick:{draft_id}:{i}")] for i, c in enumerate(results)]
            buttons.append([Button.inline("❌ Bekor qilish", f"cancel:{draft_id}")])
        await self.notify("\n".join(lines), buttons=buttons)

    async def collect_files(
        self, peer_id: int, query: str, count: int, days: int, scan_limit: int = 1000
    ) -> list[tuple]:
        since = datetime.now(UTC) - timedelta(days=days) if days > 0 else None
        found: list[tuple] = []
        names: dict[int, str] = {}
        async for m in self.user.iter_messages(peer_id, limit=scan_limit):
            if since and m.date < since:
                break
            if not m.file:
                continue
            sid = m.sender_id or 0
            if sid not in names:
                names[sid] = "Men" if m.out else (utils.get_display_name(await m.get_sender()) or "?")
            ref = filesmod.describe_message(m, names[sid])
            if ref and filesmod.matches(ref, query):
                found.append((m, ref))
                if len(found) >= count:
                    break
        return found

    def _file_count(self, intent: dict, file_query: str) -> int:
        count = intent.get("file_count") or 0
        if not count:
            # "smetani o'qib ber" — bitta (eng oxirgi) fayl; "fayllarni" — bir nechta
            count = 1 if file_query else self.s.max_files_per_summary
        return max(1, min(count, self.s.max_files_per_summary))

    async def summarize_files(self, intent: dict, chat: Candidate) -> None:
        file_query = intent.get("file_query") or ""
        count = self._file_count(intent, file_query)
        days = intent.get("days") or 0
        files = await self.collect_files(chat.peer_id, file_query, count, days)
        note = ""
        if not files and file_query and not filesmod.is_type_only(file_query):
            files = await self.collect_files(chat.peer_id, "", count, days)
            if files:
                note = f" Nomida \"{file_query}\" bo'lgan fayl yo'q, shuning uchun oxirgi fayl(lar)ni oldim."
        if not files:
            await self.notify(f"{chat.label()} chatida mos fayl topilmadi.")
            return
        await self.notify(f"📂 {chat.label()}: {len(files)} ta fayl topildi, o'qiyapman...{note}")
        await self._summarize_collected(intent, chat.name, files)

    async def summarize_recent_files(self, intent: dict, who: str) -> None:
        """Kontakt topilmasa: oxirgi shaxsiy chat va guruhlardan mos faylni qidiradi."""
        file_query = intent.get("file_query") or ""
        if not file_query:
            await self.notify(f"\"{who}\" kontaktlar va chatlar orasidan topilmadi. Ismini aniqroq ayting.")
            return
        count = self._file_count(intent, file_query)
        days = intent.get("days") or 30
        found: list[tuple] = []
        async for d in self.user.iter_dialogs(limit=60):
            if d.is_channel and not d.is_group:
                continue
            for m, ref in await self.collect_files(d.id, file_query, count, days, scan_limit=150):
                ref.sender = f"{ref.sender} — {d.name}"
                found.append((m, ref))
        found.sort(key=lambda x: x[1].date, reverse=True)
        found = found[:count]
        if not found:
            await self.notify(
                f"\"{who}\" kontaktlar orasida yo'q va oxirgi chatlarda \"{file_query}\" ga mos fayl topilmadi. "
                "Kimdan kelganini ism bilan ayting yoki \"eslab qol: Nodira — buxgalter\" deb yozing."
            )
            return
        await self.notify(f"📂 \"{who}\" kontakt sifatida topilmadi, oxirgi chatlardan {len(found)} ta mos fayl oldim. O'qiyapman...")
        await self._summarize_collected(intent, who, found)

    async def _summarize_collected(self, intent: dict, chat_name: str, files: list[tuple]) -> None:
        lang = self.s.default_language
        focus = intent.get("task") or ""
        summaries: list[str] = []
        for m, ref in files:
            header = f"📄 {ref.label()}"
            if ref.size > filesmod.MAX_DOWNLOAD_BYTES:
                summaries.append(f"{header}\nFayl juda katta (20 MB dan ortiq), o'qilmadi.")
                continue
            try:
                data = await m.download_media(file=bytes)
                content = await filesmod.to_claude_content(ref, data, self.stt.speech_to_text)
                if content is None:
                    summaries.append(f"{header}\nBu turdagi faylni o'qiy olmayman ({ref.mime}).")
                    continue
                if focus:
                    content.append({"type": "text", "text": f"Egasining so'rovi: {focus}"})
                summary = await self.claude.summarize_file(file_label=ref.label(), content=content, language_hint=lang)
                summaries.append(f"{header}\n{summary}")
            except (ClaudeError, VoiceError) as e:
                summaries.append(f"{header}\n⚠️ {e}")
        for part in summaries:
            await self.notify(part)
        if len(summaries) > 1:
            overview = await self.claude.summarize_overview(
                chat_name=chat_name, summaries="\n\n".join(summaries), language_hint=lang, focus=focus
            )
            await self.notify(f"🧾 Umumiy xulosa:\n{overview}")
        if self._wants_voice(intent) and summaries:
            await self.speak_to_owner(overview if len(summaries) > 1 else summaries[0])

    # ------------------------------------------------------------------ workers
    async def _on_worker_command(self, event: events.NewMessage.Event) -> None:
        if not event.is_private or event.sender_id == self.owner_id:
            return
        tasks = self.store.last_tasks_for(event.sender_id)
        await event.reply(fmt.worker_tasks_reply(tasks, self._today()))
