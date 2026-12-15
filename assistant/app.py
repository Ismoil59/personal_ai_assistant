"""Yordamchining asosiy mantig'i."""
from __future__ import annotations

import asyncio
import contextvars
import io
import logging
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from telethon import Button, TelegramClient, events, utils
from telethon.tl.custom import Message

from . import files as filesmod
from . import formatting as fmt
from .config import Settings
from .db import Store, Task, compute_remind_at
from .directory import Candidate, Directory
from .gemini import GeminiSTT
from .llm import Claude, ClaudeError
from .voice import ElevenLabs, VoiceError

log = logging.getLogger(__name__)

BOT_MARK = "🤖 "  # Saved Messages rejimida o'z javoblarimizni ajratish uchun
YES = {"ha", "xa", "yes", "ok", "yubor", "yuborish", "send", "да", "✅", "+"}
NO = {"yo'q", "yoq", "yo‘q", "no", "bekor", "cancel", "нет", "❌", "-"}
UTC = ZoneInfo("UTC")
# Hozir qaysi boshqaruvchining buyrug'i bajarilmoqda (javob o'shanga boradi)
_current_controller: contextvars.ContextVar[int | None] = contextvars.ContextVar("current_controller", default=None)


class Assistant:
    def __init__(self, settings: Settings):
        self.s = settings
        self.user = TelegramClient(settings.session_path, settings.api_id, settings.api_hash)
        self.bot = (
            TelegramClient(settings.bot_session_path, settings.api_id, settings.api_hash)
            if settings.bot_token
            else None
        )
        self.store = Store(settings.db_path)
        self.claude = Claude(settings.anthropic_api_key, settings.claude_model, settings.claude_effort)
        self.voice = ElevenLabs(
            settings.elevenlabs_api_key,
            settings.elevenlabs_voice_id,
            settings.elevenlabs_tts_model,
            settings.elevenlabs_stt_model,
        )
        # Ovozni matnga o'girish: Gemini (standart, GEMINI_API_KEY bo'lsa) yoki ElevenLabs
        self.stt = (
            GeminiSTT(settings.gemini_api_key, settings.gemini_stt_model)
            if settings.stt_provider == "gemini" and settings.gemini_api_key
            else self.voice
        )
        self.directory = Directory(self.user)
        self.scheduler = AsyncIOScheduler(timezone=settings.tz)
        self.owner_id: int = 0
        self.owner_name: str = ""
        self.bot_username: str | None = None
        self.controllers: dict[int, str] = {}  # id -> ism (egasi + ALLOWED_USERS)
        self._profile_lock = asyncio.Lock()

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        await self.user.start(phone=self.s.phone)
        me = await self.user.get_me()
        self.owner_id = me.id
        self.owner_name = utils.get_display_name(me)
        log.info("Userbot ulandi: %s (%s)", self.owner_name, self.owner_id)
        self.controllers = {self.owner_id: self.owner_name}
        await self._resolve_allowed_users()

        if self.bot:
            await self.bot.start(bot_token=self.s.bot_token)
            bot_me = await self.bot.get_me()
            self.bot_username = bot_me.username
            log.info("Boshqaruv boti: @%s — botga /start yozing", bot_me.username)
            self.bot.add_event_handler(
                self._on_bot_message, events.NewMessage(func=lambda e: e.sender_id in self.controllers)
            )
            self.bot.add_event_handler(
                self._on_bot_callback, events.CallbackQuery(func=lambda e: e.sender_id in self.controllers)
            )
        else:
            self.user.add_event_handler(self._on_saved_message, events.NewMessage(chats="me"))
            log.info("Boshqaruv: Saved Messages (Saqlangan xabarlar)")
            if len(self.controllers) > 1:
                log.warning("ALLOWED_USERS faqat boshqaruv boti (TELEGRAM_BOT_TOKEN) bilan ishlaydi")

        if self.s.worker_tasks_command:
            self.user.add_event_handler(
                self._on_worker_command,
                events.NewMessage(incoming=True, pattern=r"(?i)^/(vazifalar|задачи|tasks)\b"),
            )

        self.scheduler.add_job(self.reminder_tick, "interval", minutes=1, next_run_time=datetime.now(self.s.tz))
        self.scheduler.add_job(
            self.daily_digest, "cron", hour=self.s.digest_time.hour, minute=self.s.digest_time.minute
        )
        self.scheduler.start()
        asyncio.create_task(self.backfill_memory())
        await self.notify("Yordamchi ishga tushdi. Vazifa yoki savolingizni matn yoki ovozli xabar bilan yuboring.")

    async def run_forever(self) -> None:
        await self.start()
        try:
            await self.user.run_until_disconnected()
        finally:
            self.scheduler.shutdown(wait=False)
            await self.voice.close()
            if self.stt is not self.voice:
                await self.stt.close()

    # ------------------------------------------------------------------ control channel
    async def _resolve_allowed_users(self) -> None:
        """ALLOWED_USERS dagi @username / id larni Telegram id ga aylantiradi."""
        for ref in self.s.allowed_users:
            try:
                ent = await self.user.get_entity(int(ref) if ref.lstrip("-").isdigit() else ref)
            except Exception:  # noqa: BLE001
                log.warning("ALLOWED_USERS: %s topilmadi", ref)
                continue
            self.controllers[ent.id] = utils.get_display_name(ent) or ref
            log.info("Qo'shimcha boshqaruvchi: %s (%s)", self.controllers[ent.id], ent.id)

    async def notify(self, text: str, buttons=None, log_it: bool = True) -> None:
        """Javob buyruq bergan odamga boradi; eslatma va kechki ro'yxat — barcha boshqaruvchilarga."""
        if log_it:
            self.store.add_log("assistant", text[:1500])
        chunks = _split(text, 3900) or [""]
        if not self.bot:
            for chunk in chunks:
                await self.user.send_message("me", BOT_MARK + chunk)
            return
        current = _current_controller.get()
        targets = [current] if current else list(self.controllers) or [self.owner_id]
        for target in targets:
            try:
                for i, chunk in enumerate(chunks):
                    last = i == len(chunks) - 1
                    await self.bot.send_message(target, chunk, buttons=buttons if last else None)
            except Exception:  # noqa: BLE001 — masalan, foydalanuvchi botga hali /start yozmagan
                log.warning("Xabar %s ga yetkazilmadi (botga /start yozganmi?)", target)

    async def _on_bot_message(self, event: events.NewMessage.Event) -> None:
        if not event.is_private:
            return
        _current_controller.set(event.sender_id)
        if event.raw_text and event.raw_text.strip() == "/start":
            await event.reply("Salom! Men sizning yordamchingizman. Vazifa yoki savolingizni yuboring.")
            return
        await self._handle_owner_message(event.message, sender_id=event.sender_id)

    async def _on_saved_message(self, event: events.NewMessage.Event) -> None:
        if (event.raw_text or "").startswith(BOT_MARK.strip()):
            return
        await self._handle_owner_message(event.message)

    async def _on_bot_callback(self, event: events.CallbackQuery.Event) -> None:
        _current_controller.set(event.sender_id)
        data = event.data.decode()
        await event.answer()
        try:
            action, draft_id, *rest = data.split(":")
            draft_id = int(draft_id)
        except ValueError:
            return
        if action == "send":
            await self.confirm_draft(draft_id)
        elif action == "cancel":
            await self.cancel_draft(draft_id)
        elif action == "pick" and rest:
            await self.pick_candidate(draft_id, int(rest[0]))

    async def _handle_owner_message(self, msg: Message, sender_id: int | None = None) -> None:
        try:
            text = await self._message_text(msg)
            if not text:
                return
            log_text = text
            if sender_id and sender_id != self.owner_id:
                log_text = f"[{self.controllers.get(sender_id, sender_id)}] {text}"
            self.store.add_log("owner", log_text, kind="voice" if (msg.voice or msg.audio) else "text")
            self._maybe_update_profile()
            if await self._handle_quick_reply(text):
                return
            await self.handle_command(text)
        except (ClaudeError, VoiceError) as e:
            await self.notify(f"⚠️ {e}")
        except Exception:  # noqa: BLE001
            log.exception("Xabarni qayta ishlashda xato")
            await self.notify("⚠️ Kutilmagan xato yuz berdi, loglarni tekshiring.")

    async def _message_text(self, msg: Message) -> str:
        if msg.voice or msg.audio:
            audio = await msg.download_media(file=bytes)
            text = await self.stt.speech_to_text(audio)
            if not text:
                await self.notify("🎙 Ovozli xabarda gap eshitilmadi, qaytadan yuboring.", log_it=False)
                return ""
            await self.notify(f"🎙 Eshitdim: {text}", log_it=False)
            return text
        return (msg.raw_text or "").strip()

    async def _handle_quick_reply(self, text: str) -> bool:
        """'ha' / 'yo'q' / raqam — oxirgi qoralamaga javob."""
        low = text.strip().lower()
        draft_id = self.store.latest_pending_draft()
        if draft_id is None:
            return False
        payload, _ = self.store.get_draft(draft_id)
        if payload["stage"] == "confirm" and low in YES:
            await self.confirm_draft(draft_id)
            return True
        if low in NO:
            await self.cancel_draft(draft_id)
            return True
        if payload["stage"] in {"choose_recipient", "choose_chat"} and re.fullmatch(r"\d{1,2}", low):
            await self.pick_candidate(draft_id, int(low) - 1)
            return True
        return False

    # ------------------------------------------------------------------ commands
    async def handle_command(self, text: str) -> None:
        now = datetime.now(self.s.tz)
        intent = await self.claude.parse_command(
            text,
            now,
            fmt.open_tasks_summary(self.store.open_tasks(limit=30)),
            profile=self.profile(),
            conversation=self.conversation(exclude_last=True),
        )
        action = intent["action"]
        log.info("Niyat: %s", intent)

        if action == "assign_task":
            await self.start_assignment(intent)
        elif action == "personal_task":
            await self.add_personal_task(intent)
        elif action == "list_tasks":
            await self.list_tasks(intent.get("list_scope") or "all")
        elif action == "worker_history":
            await self.worker_history(intent["recipient_query"])
        elif action in {"complete_task", "cancel_task"}:
            await self.change_status(intent["task_id"], "done" if action == "complete_task" else "cancelled")
        elif action == "summarize_files":
            await self.start_file_summary(intent)
        elif action == "remember":
            await self.remember(intent.get("memory_fact") or text)
        else:
            reply = intent.get("reply") or await self.claude.answer(
                text, profile=self.profile(), conversation=self.conversation(exclude_last=True)
            )
            await self.notify(reply)

    async def add_personal_task(self, intent: dict) -> None:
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
        await self.notify(f"📝 Saqlandi: {fmt.task_line(task)}\n{self._reminder_note(task)}")

    async def list_tasks(self, scope: str) -> None:
        today = datetime.now(self.s.tz).date()
        if scope == "today":
            await self.notify(fmt.task_list("Bugungi vazifalar:", self.store.tasks_on(today.isoformat())))
        elif scope == "tomorrow":
            day = (today + timedelta(days=1)).isoformat()
            await self.notify(fmt.task_list("Ertangi vazifalar:", self.store.tasks_on(day)))
        else:
            await self.notify(fmt.task_list("Barcha ochiq vazifalar:", self.store.open_tasks()))

    async def worker_history(self, query: str) -> None:
        results = await self.directory.search(query) if query else []
        tasks: list[Task] = []
        if results:
            tasks = self.store.last_tasks_for(results[0].peer_id)
        if not tasks and query:
            tasks = self.store.find_assignee_tasks_by_name(query)
        title = f"{results[0].name if results else query} uchun oxirgi vazifalar:"
        await self.notify(fmt.task_list(title, tasks))

    async def change_status(self, task_id: int, status: str) -> None:
        task = self.store.get_task(task_id) if task_id else None
        if not task:
            await self.notify("Bunday raqamli vazifa topilmadi. Masalan: \"#5 bajarildi\".")
            return
        self.store.set_status(task_id, status)
        await self.notify(f"{'✅ Bajarildi' if status == 'done' else '✖️ Bekor qilindi'}: #{task_id} {task.description}")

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
        await self._ask_choice("choose_recipient", intent, query, results, "Kimga yuboray?")

    async def _ask_choice(self, stage: str, intent: dict, query: str, results: list[Candidate], question: str) -> None:
        draft_id = self.store.save_draft(
            {"stage": stage, "intent": intent, "candidates": [c.__dict__ for c in results]}
        )
        lines = [f"\"{query}\" bo'yicha bir nechta moslik bor. {question} (raqamini yozing)"]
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

    async def chat_history(self, peer_id: int, limit: int = 30) -> str:
        lines: list[str] = []
        async for m in self.user.iter_messages(peer_id, limit=limit):
            if m.voice:
                body = "[ovozli xabar]"
            elif m.raw_text:
                body = m.raw_text.replace("\n", " ")[:400]
            else:
                continue
            who = "Men" if m.out else utils.get_display_name(await m.get_sender()) or "U"
            lines.append(f"{who}: {body}")
        return "\n".join(reversed(lines))

    async def prepare_message(self, intent: dict, recipient: Candidate) -> None:
        due_date, due_time = intent["due_date"] or None, intent["due_time"] or None
        if due_time and not due_date:
            due_date = datetime.now(self.s.tz).strftime("%Y-%m-%d")
        due_label = " ".join(x for x in (due_date, due_time) if x)
        history = await self.chat_history(recipient.peer_id)

        composed = await self.claude.compose_task_message(
            task=intent["task"],
            recipient_name=recipient.name,
            due_label=due_label,
            chat_history=history,
            default_language=self.s.default_language,
            owner_name=self.owner_name,
            profile=self.profile(),
        )
        qc = await self.claude.quality_check(
            message=composed["message"], task=intent["task"], due_label=due_label, chat_history=history,
            profile=self.profile(),
        )
        final = (qc.get("final_message") or composed["message"]).strip()
        payload = {
            "stage": "confirm",
            "recipient": recipient.__dict__,
            "task": intent["task"],
            "due_date": due_date,
            "due_time": due_time,
            "message": final,
            "language": composed["language"],
            "qc_issues": qc.get("issues") or [],
        }
        draft_id = self.store.save_draft(payload)

        if self.s.send_policy == "auto" and qc.get("approved"):
            await self.confirm_draft(draft_id)
            return

        issues = ""
        if payload["qc_issues"]:
            issues = "\n\nSifat nazorati izohlari:\n- " + "\n- ".join(payload["qc_issues"])
        mode = {"voice": "ovozli xabar", "text": "matn", "both": "matn + ovoz"}[self.s.delivery_mode]
        text = (
            f"📤 Qoralama → {recipient.label()} ({mode}, til: {composed['language']})\n"
            f"Muddat: {due_label or 'ko`rsatilmagan'}\n\n{final}{issues}\n\n"
            "Yuboraymi? (ha / yo'q)"
        )
        buttons = None
        if self.bot:
            buttons = [[Button.inline("✅ Yuborish", f"send:{draft_id}"), Button.inline("❌ Bekor", f"cancel:{draft_id}")]]
        await self.notify(text, buttons=buttons)

    async def cancel_draft(self, draft_id: int) -> None:
        found = self.store.get_draft(draft_id)
        if not found or found[1] != "pending":
            return
        self.store.set_draft_status(draft_id, "cancelled")
        await self.notify("✖️ Bekor qilindi.")

    async def confirm_draft(self, draft_id: int) -> None:
        found = self.store.get_draft(draft_id)
        if not found or found[1] != "pending":
            await self.notify("Bu qoralama allaqachon yuborilgan yoki bekor qilingan.")
            return
        payload, _ = found
        if payload["stage"] != "confirm":
            return
        self.store.set_draft_status(draft_id, "sent")
        recipient = Candidate(**payload["recipient"])
        delivered_as = await self.deliver(recipient.peer_id, payload["message"], payload["language"])
        task = self.store.add_task(
            description=payload["task"],
            assignee_id=recipient.peer_id,
            assignee_name=recipient.name,
            due_date=payload["due_date"],
            due_time=payload["due_time"],
            remind_at=self._remind_at(payload["due_date"], payload["due_time"]),
            message_text=payload["message"],
            language=payload["language"],
            sent=True,
        )
        await self.notify(f"✅ Yuborildi ({delivered_as}) → {recipient.label()}\n{fmt.task_line(task)}\n{self._reminder_note(task)}")

    async def deliver(self, peer_id: int, text: str, language: str | None) -> str:
        mode = self.s.delivery_mode
        if mode in {"voice", "both"}:
            if not self.voice.tts_enabled:
                await self.notify("⚠️ ELEVENLABS_VOICE_ID yo'q — matn ko'rinishida yuborildi.")
                mode = "text"
            else:
                try:
                    audio = await self.voice.text_to_speech(text, language)
                    f = io.BytesIO(audio)
                    f.name = "voice.ogg"
                    await self.user.send_file(peer_id, f, voice_note=True)
                except VoiceError as e:
                    await self.notify(f"⚠️ Ovoz yaratilmadi ({e}) — matn ko'rinishida yuborildi.")
                    mode = "text"
        if mode in {"text", "both"}:
            await self.user.send_message(peer_id, text)
        return {"voice": "ovozli", "text": "matn", "both": "matn + ovoz"}[mode]

    # ------------------------------------------------------------------ reminders
    def _remind_at(self, due_date: str | None, due_time: str | None) -> datetime | None:
        return compute_remind_at(due_date, due_time, self.s.tz, self.s.morning_time, self.s.remind_before_minutes)

    def _reminder_note(self, task: Task) -> str:
        if not task.remind_at:
            return "Muddat ko'rsatilmagani uchun eslatma qo'yilmadi."
        at = datetime.fromisoformat(task.remind_at).astimezone(self.s.tz)
        if at <= datetime.now(self.s.tz):
            return "⏰ Eslatma vaqti o'tib ketgan — hozir eslatiladi."
        return f"⏰ Eslatma: {at.strftime('%Y-%m-%d %H:%M')}"

    async def reminder_tick(self) -> None:
        for task in self.store.due_reminders(datetime.now(UTC)):
            self.store.mark_reminded(task.id)
            try:
                await self.send_reminder(task)
            except Exception:  # noqa: BLE001
                log.exception("Eslatma yuborilmadi: #%s", task.id)

    async def send_reminder(self, task: Task) -> None:
        if task.is_personal:
            await self.notify(f"⏰ Eslatma: {task.description} ({task.due_label()})")
            return
        await self.notify(f"⏰ Eslatma: {fmt.task_line(task)}")
        if self.s.remind_assignees and task.assignee_id:
            history = await self.chat_history(task.assignee_id, limit=15)
            try:
                text = await self.claude.compose_reminder(
                    task=task.description,
                    due_label=task.due_label(),
                    chat_history=history,
                    default_language=task.language or self.s.default_language,
                )
            except ClaudeError:
                text = f"Eslatma: {task.description} ({task.due_label()})"
            await self.user.send_message(task.assignee_id, text)

    async def daily_digest(self) -> None:
        tomorrow = (datetime.now(self.s.tz).date() + timedelta(days=1)).isoformat()
        tasks = self.store.tasks_on(tomorrow)
        await self.notify(fmt.task_list(f"🗓 Ertangi ({tomorrow}) vazifalar:", tasks))

    # ------------------------------------------------------------------ memory
    def profile(self) -> str:
        return self.store.get_memory("profile")

    def conversation(self, limit: int = 30, exclude_last: bool = False) -> str:
        entries = self.store.recent_log(limit + (1 if exclude_last else 0))
        if exclude_last and entries and entries[-1].role == "owner":
            entries = entries[:-1]
        return fmt.conversation(entries, self.s.tz)

    async def remember(self, fact: str) -> None:
        fact = fact.strip()
        profile = self.profile()
        self.store.set_memory("profile", (profile + "\n" if profile else "") + f"- {fact}")
        await self.notify(f"🧠 Eslab qoldim: {fact}")

    def _maybe_update_profile(self) -> None:
        upto = int(self.store.get_memory("profile_upto", "0"))
        if self.store.last_log_id() - upto >= self.s.profile_update_every:
            asyncio.create_task(self.update_profile())

    async def update_profile(self) -> None:
        """Yangi yozishmalardan 'egasi haqida' profilini yangilaydi (fon rejimida)."""
        if self._profile_lock.locked():
            return
        async with self._profile_lock:
            while True:
                upto = int(self.store.get_memory("profile_upto", "0"))
                entries = self.store.log_since(upto, limit=200)
                if not entries:
                    return
                try:
                    new_profile = await self.claude.update_profile(
                        self.profile(), fmt.conversation(entries, self.s.tz, max_chars=800)
                    )
                except ClaudeError:
                    log.exception("Profil yangilanmadi")
                    return
                self.store.set_memory("profile", new_profile.strip())
                self.store.set_memory("profile_upto", str(entries[-1].id))
                log.info("Profil yangilandi (%s ta yozuv)", len(entries))
                if len(entries) < 200:
                    return

    async def backfill_memory(self) -> None:
        """Birinchi ishga tushishda bot / Saved Messages'dagi eski yozishmalarni xotiraga oladi."""
        if self.store.get_memory("backfill_done") or self.s.backfill_limit <= 0:
            return
        try:
            chat = self.bot_username if self.bot else "me"
            if not chat:
                return
            voices_left = self.s.backfill_voice_limit
            imported = 0
            async for m in self.user.iter_messages(chat, limit=self.s.backfill_limit):
                role = "owner" if m.out else "assistant"
                text = (m.raw_text or "").strip()
                kind = "text"
                if not self.bot and text.startswith(BOT_MARK.strip()):
                    role, text = "assistant", text[len(BOT_MARK.strip()):].strip()
                if role == "owner" and (m.voice or m.audio) and voices_left > 0:
                    voices_left -= 1
                    try:
                        text = await self.stt.speech_to_text(await m.download_media(file=bytes))
                        kind = "voice"
                    except VoiceError:
                        continue
                if text in {"/start"}:
                    continue
                if self.store.add_log(role, text[:1500], kind=kind, tg_msg_id=m.id, created_at=m.date):
                    imported += 1
            self.store.set_memory("backfill_done", datetime.now(UTC).isoformat())
            log.info("Xotiraga %s ta eski xabar import qilindi", imported)
            if imported:
                await self.update_profile()
                await self.notify(
                    f"🧠 Avvalgi {imported} ta yozishmangizni o'qib chiqdim va siz haqingizda eslatmalar tuzdim. "
                    "Ularni ko'rish uchun \"men haqimda nimalarni bilasan?\" deb so'rang."
                )
        except Exception:  # noqa: BLE001
            log.exception("Eski yozishmalarni import qilishda xato")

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
        await self._ask_choice("choose_chat", intent, query, results, "Qaysi chatdagi fayllarni o'qiy?")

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
            # Nomida "smeta" bo'lmasa ham — shu chatdagi oxirgi faylni olamiz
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

    # ------------------------------------------------------------------ workers
    async def _on_worker_command(self, event: events.NewMessage.Event) -> None:
        if not event.is_private or event.sender_id in self.controllers:
            return
        tasks = self.store.last_tasks_for(event.sender_id)
        await event.reply(fmt.worker_tasks_reply(tasks))


def _split(text: str, size: int) -> list[str]:
    """Telegram 4096 belgidan uzun xabarni qabul qilmaydi — qatorlar bo'yicha bo'lamiz."""
    if len(text) <= size:
        return [text] if text else []
    chunks, cur = [], ""
    for line in text.split("\n"):
        while len(line) > size:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(line[:size])
            line = line[size:]
        if len(cur) + len(line) + 1 > size:
            chunks.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        chunks.append(cur)
    return chunks
