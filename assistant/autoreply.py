"""Avto-javob, uslub namunalari, profil intervyusi va /pauza, /davom, /holat buyruqlari.

Assistant klassiga mixin sifatida qo'shiladi. Bu yerdagi hamma narsa faqat shaxsiy chatlar uchun:
guruh, kanal va botlarga avto-javob yozilmaydi.
"""
from __future__ import annotations

import asyncio
import logging
import random
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from telethon import Button, events, utils

from .llm import ClaudeError, ClaudeLimitError
from .redaction import redact

log = logging.getLogger(__name__)
UTC = ZoneInfo("UTC")
LIMIT_COOLDOWN = timedelta(minutes=30)
HISTORY_MESSAGES = 30

INTERVIEW = [
    ("Asosiy ma'lumotlar",
     "Ismingiz, sizni qanday chaqirishadi (masalan \"Sanjar aka\"), shahringiz va ishingiz nima?"),
    ("Ish va loyihalar",
     "Nima bilan shug'ullanasiz, hozirgi loyihalaringiz qaysi? Kimdir ish yoki narx so'rasa, bot nima desin: "
     "aniq narx aytsinmi yoki \"o'zim yozaman\" desinmi?"),
    ("Kundalik tartib",
     "Odatda qachon ishlaysiz, qachon bo'shsiz, dam olish kunlaringiz? \"Qayerdasan?\" deb so'rashsa, "
     "umumiy javob qanday bo'lsin? (aniq joy aytilmaydi)"),
    ("Qiziqishlar", "Nimalarga qiziqasiz: sport, kino, musiqa, sayohat? Nima haqida gapirishni yoqtirasiz?"),
    ("Yozish uslubi",
     "Qaysi tillarda yozasiz, o'zbekchada lotinmi yoki kirillmi? Xabarlaringiz qisqami yoki uzun? Smayl "
     "ishlatasizmi, qaysilarini? Ko'p ishlatadigan so'zlaringiz (\"xo'p\", \"bo'pti\", \"zo'r\")? Kimga \"sen\", "
     "kimga \"siz\" deysiz?"),
    ("Odamlar",
     "Bot kim bilan qanday gaplashsin? Faqat ism va murojaat, masalan: \"Onam — har doim 'siz', hurmat bilan\", "
     "\"Aziz — yaqin do'stim, hazillashib gaplashamiz\"."),
    ("Chegaralar",
     "Bot qaysi mavzularda umuman gapirmasin (siyosat, oila, narxlar)? Shunday savol kelsa nima desin?"),
]
SKIP_WORDS = {"o'tkaz", "otkaz", "keyingisi", "keyingi", "skip", "bilmayman", "-"}
STOP_WORDS = {"to'xta", "toxta", "bo'ldi", "boldi", "yetarli", "stop", "bas"}
_LINK = re.compile(r"https?://|t\.me/|www\.", re.I)


def _private_user(entity) -> bool:
    return entity is not None and not getattr(entity, "bot", False) and not getattr(entity, "is_self", False) \
        and entity.__class__.__name__ == "User"


def _good_sample(text: str) -> bool:
    text = text.strip()
    return 2 <= len(text) <= 300 and not text.startswith("/") and not _LINK.search(text) \
        and sum(c.isdigit() for c in text) < 6


def split_human(text: str, limit: int = 6) -> list[str]:
    """Qisqa qatorlarni alohida xabar qiladi. Uzun yoki ko'p qatorli matn (ro'yxat, vazifa) bitta xabar qoladi."""
    lines = [x.strip() for x in text.strip().split("\n") if x.strip()]
    if 1 < len(lines) <= limit and all(len(x) <= 200 for x in lines):
        return lines
    return [text.strip()]


class AutoReplyMixin:
    # ------------------------------------------------------------------ setup
    def _init_autoreply(self) -> None:
        self._own_sent: set[tuple[int, int]] = set()  # bot o'zi yuborgan xabarlar (chat, id)
        self._own_texts: set[tuple[int, str]] = set()  # id kelguncha matn bo'yicha taniymiz
        self._bot_id: int | None = None
        self._owner_wrote: dict[int, datetime] = {}  # chat -> egasi oxirgi marta o'zi yozgan vaqt
        self._ar_tasks: dict[int, asyncio.Task] = {}
        self._ar_locks: dict[int, asyncio.Lock] = {}

    def _register_autoreply(self) -> None:
        self.user.add_event_handler(
            self._on_private_incoming, events.NewMessage(incoming=True, func=lambda e: e.is_private)
        )
        self.user.add_event_handler(
            self._on_private_outgoing, events.NewMessage(outgoing=True, func=lambda e: e.is_private)
        )

    async def send_as_owner(self, chat_id: int, text: str):
        """Bot egasi nomidan yuboradigan har bir xabar shu orqali: buni egasi o'zi yozdi deb o'ylamaymiz.

        Odamdek: qatorlar alohida xabar bo'lib ketadi, har biridan oldin "yozmoqda..." ko'rinadi.
        """
        parts = split_human(text) if self.s.human_typing else [text]
        sent = None
        for part in parts:
            self._own_texts.add((chat_id, part.strip()))
            if self.s.human_typing:
                await self._type_like_human(chat_id, part)
            sent = await self.user.send_message(chat_id, part)
            if sent is not None:
                self._own_sent.add((chat_id, sent.id))
        return sent

    async def _type_like_human(self, chat_id: int, text: str) -> None:
        delay = min(8.0, 1.0 + len(text) * random.uniform(0.04, 0.07))
        try:
            async with self.user.action(chat_id, "typing"):
                await asyncio.sleep(delay)
        except Exception:  # noqa: BLE001  (yozmoqda belgisi ko'rinmasa ham xabar ketsin)
            await asyncio.sleep(delay)

    # ------------------------------------------------------------------ state
    def is_paused(self) -> bool:
        return self.store.get_value("paused") == "1"

    def _limit_until(self) -> datetime | None:
        raw = self.store.get_value("claude_limit_until")
        until = datetime.fromisoformat(raw) if raw else None
        return until if until and until > datetime.now(UTC) else None

    async def _hit_limit(self, error: Exception) -> None:
        already = self._limit_until()
        until = datetime.now(UTC) + LIMIT_COOLDOWN
        self.store.set_value("claude_limit_until", until.isoformat())
        log.warning("Claude limiti: avto-javob %s gacha to'xtatildi", until)
        if not already:  # egasiga bir marta aytamiz
            at = until.astimezone(self.s.tz).strftime("%H:%M")
            await self.notify(f"⏸ {error}\nAvto-javob soat {at} gacha to'xtatildi, keyin o'zi davom etadi.")

    # ------------------------------------------------------------------ owner commands
    async def handle_owner_command(self, text: str) -> bool:
        """/pauza, /davom, /holat, /ertalab, /profil. Bajarilgan bo'lsa True."""
        cmd = text.strip().lower().split()[0] if text.strip() else ""
        cmd = cmd.split("@")[0]
        if cmd in {"/pauza", "/pause"}:
            self.store.set_value("paused", "1")
            await self.notify("⏸ Avto-javob to'xtatildi. Qayta yoqish: /davom")
        elif cmd in {"/davom", "/resume"}:
            self.store.set_value("paused", "")
            self.store.set_value("claude_limit_until", "")
            self._owner_wrote.clear()
            await self.notify("▶️ Avto-javob yana ishlayapti.")
        elif cmd in {"/holat", "/status"}:
            await self.notify(self.status_text())
        elif cmd == "/ertalab":
            await self.show_morning()
        elif cmd in {"/profil", "/profile"}:
            await self.start_interview()
        else:
            return False
        return True

    def status_text(self) -> str:
        mode = {"off": "o'chiq", "preview": "qoralama (avval sizga ko'rsatadi)", "auto": "o'zi yuboradi"}
        lines = ["📊 Holat", "", f"Avto-javob: {mode.get(self.s.auto_reply, self.s.auto_reply)}"]
        if self.is_paused():
            lines.append("⏸ Pauzada (/davom bilan yoqiladi)")
        until = self._limit_until()
        if until:
            lines.append(f"⏳ Claude limiti: soat {until.astimezone(self.s.tz).strftime('%H:%M')} gacha kutyapti")
        if self.s.owner_takeover_minutes:
            lines.append(f"O'zingiz chatda yozsangiz, bot {self.s.owner_takeover_minutes} daqiqa jim turadi")
        samples = [x for x in (self.store.get_memory("style_samples") or "").splitlines() if x.strip()]
        lines.append(f"Uslub namunalari: {len(samples)} ta")
        lines.append(f"Profil: {'bor' if self.store.get_memory('profile') else 'bo`sh, /profil bilan to`ldiring'}")
        lines.append(f"Ochiq vazifalar: {len(self.store.open_tasks())} ta")
        lines += ["", "Buyruqlar: /pauza, /davom, /holat, /ertalab, /profil"]
        return "\n".join(lines)

    # ------------------------------------------------------------------ incoming / outgoing
    async def _on_private_outgoing(self, event) -> None:
        chat = event.chat_id
        text = (event.message.raw_text or "").strip()
        if (chat, event.message.id) in self._own_sent or chat in (self.owner_id, self._bot_id):
            return
        if (chat, text) in self._own_texts:
            self._own_texts.discard((chat, text))
            return
        self._owner_wrote[chat] = datetime.now(UTC)
        task = self._ar_tasks.pop(chat, None)
        if task:
            task.cancel()
        # Egasi o'zi javob berdi: shu chat uchun tayyor qoralamalar endi kerak emas
        for draft_id, payload in self.store.pending_drafts("autoreply"):
            if payload.get("peer_id") == chat:
                self.store.set_draft_status(draft_id, "cancelled")

    async def _on_private_incoming(self, event) -> None:
        if self.s.auto_reply == "off":
            return
        sender = await event.get_sender()
        if not _private_user(sender) or sender.id == self._bot_id:
            return
        if getattr(sender, "verified", False) or getattr(sender, "support", False) or sender.id == 777000:
            return  # Telegram xizmat xabarlari
        if sender.id in self.online:
            return  # u ham shu yordamchida: ikki avto-javob bir-biriga cheksiz yozishmasin
        chat = event.chat_id
        old = self._ar_tasks.pop(chat, None)
        if old:
            old.cancel()  # ketma-ket yozilgan xabarlarni birga o'qiymiz
        self._ar_tasks[chat] = asyncio.create_task(self._auto_reply_later(chat, event.message.id))

    async def _auto_reply_later(self, chat: int, message_id: int) -> None:
        try:
            await asyncio.sleep(self.s.auto_reply_wait_seconds)
        except asyncio.CancelledError:
            return
        self._ar_tasks.pop(chat, None)
        try:
            await self.auto_reply(chat, message_id)
        except Exception:  # noqa: BLE001
            log.exception("Avto-javobda xato: %s", chat)

    def _blocked(self, chat: int) -> str | None:
        if self.is_paused():
            return "paused"
        if self._limit_until():
            return "limited"
        wrote = self._owner_wrote.get(chat)
        if wrote and datetime.now(UTC) - wrote < timedelta(minutes=self.s.owner_takeover_minutes):
            return "owner_active"
        return None

    async def auto_reply(self, chat: int, message_id: int) -> str:
        """Bitta chat uchun javob tayyorlaydi. Natija nomini qaytaradi (testlar va log uchun)."""
        lock = self._ar_locks.setdefault(chat, asyncio.Lock())
        async with lock:
            seen_key = f"ar_seen:{chat}"
            if int(self.store.get_value(seen_key) or 0) >= message_id:
                return "duplicate"
            self.store.set_value(seen_key, str(message_id))  # await lardan oldin belgilaymiz
            blocked = self._blocked(chat)
            if blocked:
                return blocked

            msgs = [m async for m in self.user.iter_messages(chat, limit=HISTORY_MESSAGES)]
            if not msgs or msgs[0].out:
                return "owner_answered"  # oxirgi xabar egasiniki: u o'zi javob bergan
            entity = await self.user.get_entity(chat)
            name = utils.get_display_name(entity) or "Suhbatdosh"
            conversation = await self._conversation_text(reversed(msgs), name)
            incoming = await self._incoming_text(msgs)
            try:
                result = await self.claude.auto_reply(
                    profile=self.store.get_memory("profile"),
                    style_samples=self.style_text(),
                    chat_name=name,
                    conversation=conversation,
                    language_hint="",
                    now=datetime.now(self.s.tz),
                )
            except ClaudeLimitError as e:
                await self._hit_limit(e)
                return "limited"
            except ClaudeError as e:
                log.warning("Avto-javob tayyorlanmadi (%s): %s", chat, redact(str(e)))
                return "error"
            reply = (result.get("reply") or "").strip()
            if result.get("skip") or not reply or reply == "[SKIP]":
                return "skipped"

            if self._blocked(chat):  # tayyorlash paytida egasi o'zi yozgan bo'lishi mumkin
                return "owner_active"
            minutes = self.s.auto_send_minutes
            if self.s.auto_reply == "auto" and minutes <= 0:
                latest = await self.user.get_messages(chat, limit=1)
                if latest and latest[0].out:
                    return "owner_answered"
                await self._send_auto_reply(chat, reply)
                await self.notify(f"🤖 Avto-javob yuborildi\n👤 {name}\n💬 {incoming}\n\n✍️ {reply}")
                return "sent"

            payload = {"stage": "autoreply", "peer_id": chat, "name": name, "incoming": incoming,
                       "message": reply, "after_id": msgs[0].id}
            timed = self.s.auto_reply == "auto"
            if timed:
                payload["auto_send_at"] = (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()
            draft_id = self.store.save_draft(payload)
            self.store.set_draft_status(draft_id, "autoreply")
            note = (result.get("note") or "").strip()
            text = (f"💬 {name} yozdi:\n{incoming}\n\n✍️ Javob:\n{reply}"
                    + (f"\n\nℹ️ {note}" if note else ""))
            if timed:
                text += f"\n\n⏱ {minutes} daqiqadan keyin o'zi yuboriladi."
            if self.bot:
                buttons = [[Button.inline("❌ Bekor qilish", f"arskip:{draft_id}"),
                            Button.inline("✅ Hozir yuborish" if timed else "✅ Yuborish", f"arsend:{draft_id}")]]
                await self.notify(text, buttons=buttons)
            elif timed:
                await self.notify(text + " Bekor qilish: \"javob yo'q\". Hozir yuborish: \"javob ha\".")
            else:
                await self.notify(text + "\n\nYuborish: \"javob ha\". Kerak emas: e'tibor bermang.")
            return "scheduled" if timed else "previewed"

    async def _conversation_text(self, msgs, name: str) -> str:
        lines = []
        for m in msgs:
            who = "[Siz]" if m.out else f"[{name}]"
            lines.append(f"{who}: {self._describe(m)}")
        return "\n".join(lines)

    async def _incoming_text(self, msgs) -> str:
        parts = []
        for m in msgs:
            if m.out:
                break
            parts.append(self._describe(m))
        return "\n".join(reversed(parts))

    def _describe(self, m) -> str:
        text = (m.raw_text or "").strip()
        if m.voice:
            saved = self.store.voice_text(m.chat_id, m.id)
            return f"[ovozli xabar] {saved}" if saved else "[ovozli xabar]"
        if m.sticker:
            return f"[stiker] {getattr(m.file, 'emoji', '') or ''}".strip()
        if m.photo:
            return f"[rasm] {text}".strip()
        if m.video or m.video_note:
            return f"[video] {text}".strip()
        if m.file:
            return f"[fayl: {m.file.name or 'nomsiz'}] {text}".strip()
        return text or "[xabar]"

    async def _send_auto_reply(self, chat: int, text: str) -> None:
        await self.send_as_owner(chat, text)

    async def confirm_auto_reply(self, draft_id: int) -> None:
        found = self.store.get_draft(draft_id)
        if not found or found[1] != "autoreply":
            await self.notify("Bu javob allaqachon yuborilgan yoki bekor qilingan.")
            return
        payload, _ = found
        chat = payload["peer_id"]
        latest = await self.user.get_messages(chat, limit=1)
        if latest and latest[0].out:
            self.store.set_draft_status(draft_id, "cancelled")
            await self.notify(f"ℹ️ {payload['name']} ga o'zingiz javob bergansiz, qoralama yuborilmadi.")
            return
        self.store.set_draft_status(draft_id, "sent")
        await self._send_auto_reply(chat, payload["message"])
        await self.notify(f"✅ Yuborildi\n👤 {payload['name']}\n💬 {payload['message']}")

    async def skip_auto_reply(self, draft_id: int) -> None:
        found = self.store.get_draft(draft_id)
        if found and found[1] == "autoreply":
            self.store.set_draft_status(draft_id, "cancelled")
            await self.notify(f"✖️ {found[0]['name']} ga javob yuborilmadi.")

    async def _quick_auto_reply(self, text: str) -> bool:
        """Saved Messages rejimida: "javob ha" yuboradi, "javob yo'q" bekor qiladi (oxirgi avto-javob)."""
        low = text.strip().lower()
        send = low in {"javob ha", "javob yubor", "javobni yubor"}
        cancel = low in {"javob yo'q", "javob yoq", "javob bekor", "javobni bekor qil"}
        if not (send or cancel):
            return False
        drafts = self.store.pending_drafts("autoreply")
        if not drafts:
            await self.notify("Kutayotgan avto-javob yo'q.")
            return True
        await (self.confirm_auto_reply if send else self.skip_auto_reply)(drafts[-1][0])
        return True

    async def autoreply_tick(self) -> None:
        """Bekor qilinmagan avto-javoblarni vaqti kelganda yuboradi."""
        now = datetime.now(UTC)
        for draft_id, payload in self.store.pending_drafts("autoreply"):
            at = payload.get("auto_send_at")
            if not at or datetime.fromisoformat(at) > now:
                continue
            if now - datetime.fromisoformat(at) > timedelta(minutes=10):  # kompyuter o'chiq bo'lgan
                self.store.set_draft_status(draft_id, "cancelled")
                continue
            if self._blocked(payload["peer_id"]) in {"paused", "owner_active"}:
                self.store.set_draft_status(draft_id, "cancelled")
                continue
            try:
                await self.confirm_auto_reply(draft_id)
            except Exception:  # noqa: BLE001
                log.exception("Avto-javob yuborilmadi: %s", draft_id)

    # ------------------------------------------------------------------ style samples
    async def collect_style_samples(self, force: bool = False) -> int:
        """Egasining o'zi yozgan xabarlaridan uslub namunalari (har haftada yangilanadi)."""
        if self.s.style_samples_count <= 0:
            return 0
        at = self.store.get_memory("style_samples_at")
        if not force and at and datetime.now(UTC) - datetime.fromisoformat(at) < timedelta(days=7):
            return 0
        bot_texts = self.store.sent_message_texts()
        per_chat = max(2, self.s.style_samples_count // 10)
        samples: list[str] = []
        seen: set[str] = set()
        async for d in self.user.iter_dialogs(limit=60):
            if not _private_user(d.entity):
                continue
            taken = 0
            async for m in self.user.iter_messages(d.id, limit=80, from_user="me"):
                text = (m.raw_text or "").strip()
                key = text.lower()
                if (d.id, m.id) in self._own_sent or not _good_sample(text) or key in seen or text in bot_texts:
                    continue
                seen.add(key)
                samples.append(text.replace("\n", " "))
                taken += 1
                if taken >= per_chat:
                    break
            if len(samples) >= self.s.style_samples_count:
                break
        samples = samples[: self.s.style_samples_count]
        self.store.set_memory("style_samples", "\n".join(f"- \"{s}\"" for s in samples))
        self.store.set_memory("style_samples_at", datetime.now(UTC).isoformat())
        log.info("Uslub namunalari yangilandi: %s ta", len(samples))
        return len(samples)

    def style_text(self) -> str:
        """Uslub qo'llanmasi + eksportdan va jonli chatlardan olingan namunalar."""
        parts = []
        guide = self.store.get_memory("style_guide")
        if guide:
            parts.append("Uslub belgilari:\n" + guide)
        samples = "\n".join(x for x in (self.store.get_memory("style_samples_export"),
                                        self.store.get_memory("style_samples")) if x)
        if samples:
            parts.append("Namuna xabarlar:\n" + samples)
        return "\n\n".join(parts)

    async def _style_samples_safe(self) -> None:
        try:
            await self.collect_style_samples()
        except Exception:  # noqa: BLE001
            log.exception("Uslub namunalari yig'ilmadi")

    # ------------------------------------------------------------------ profile interview
    def _set_interview(self, index: int | None) -> None:
        value = "" if index is None else f"{index}|{datetime.now(UTC).isoformat()}"
        self.store.set_value("interview", value)

    async def start_interview(self) -> None:
        self._set_interview(0)
        await self.notify(
            "📝 Profilni to'ldiramiz. Bot sizning nomingizdan javob yozganda shu ma'lumotlardan foydalanadi.\n"
            "Profildagi narsalarni bot sizga yozgan istalgan odamga aytishi mumkin, shuning uchun maxfiy narsa "
            "yozmang (parol, karta, telefon raqami, manzil).\n"
            "Savolni o'tkazish: \"keyingisi\". To'xtatish: \"bo'ldi\"."
        )
        await self._ask_interview(0)

    async def _ask_interview(self, index: int) -> None:
        title, question = INTERVIEW[index]
        await self.notify(f"{index + 1}/{len(INTERVIEW)}. {title}\n{question}")

    async def handle_interview(self, text: str) -> bool:
        raw = self.store.get_value("interview") or ""
        if "|" not in raw:
            return False
        index, at = int(raw.split("|")[0]), datetime.fromisoformat(raw.split("|")[1])
        if datetime.now(UTC) - at > timedelta(minutes=30):  # unutilgan intervyu buyruqlarni yutib yubormasin
            self._set_interview(None)
            return False
        low = text.strip().lower().rstrip(".!")
        if low in STOP_WORDS:
            self._set_interview(None)
            await self.notify("✅ Profil saqlandi. Ko'rish uchun \"men haqimda nimalarni bilasan?\" deb so'rang. "
                              "Keyin davom ettirish: /profil")
            return True
        if low not in SKIP_WORDS:
            title = INTERVIEW[index][0]
            try:
                profile = await self.claude.merge_interview(
                    profile=self.store.get_memory("profile"), topic=title, answer=text
                )
            except ClaudeLimitError as e:
                await self.notify(f"⚠️ {e} Javobingizni keyinroq qayta yozing.")
                return True
            self.store.set_memory("profile", profile.strip())
            await self.notify(f"✍️ Yozib oldim: {title}.")
        index += 1
        if index >= len(INTERVIEW):
            self._set_interview(None)
            await self.notify("✅ Profil tayyor. Ko'rish uchun \"men haqimda nimalarni bilasan?\" deb so'rang.")
            return True
        self._set_interview(index)
        await self._ask_interview(index)
        return True
