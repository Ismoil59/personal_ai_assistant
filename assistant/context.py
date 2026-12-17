"""Kontekst agenti: qabul qiluvchi bilan butun yozishmani o'qib, eslab qoladi.

Eski xabarlar Claude yordamida xulosaga aylantirilib bazada saqlanadi, oxirgilari esa
so'zma-so'z beriladi. Keyingi safar faqat yangi xabarlar o'qiladi.
"""
from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from telethon import TelegramClient, utils

from .db import Store
from .llm import Claude, ClaudeError
from .voice import ElevenLabs, VoiceError

log = logging.getLogger(__name__)

RECENT = 30  # so'zma-so'z beriladigan oxirgi xabarlar
SUMMARIZE_AFTER = 60  # shuncha xulosasiz xabar yig'ilsa, eskilari xulosaga qo'shiladi
CHUNK_CHARS = 60_000
MAX_VOICE = 5  # bir martada matnga o'giriladigan ovozli xabarlar
MAX_VOICE_SECONDS = 120


class ContextAgent:
    def __init__(self, user: TelegramClient, store: Store, claude: Claude, voice: ElevenLabs,
                 tz: ZoneInfo, max_messages: int = 1000, transcribe_voice: bool = True):
        self.user, self.store, self.claude, self.voice = user, store, claude, voice
        self.tz, self.max_messages, self.transcribe_voice = tz, max_messages, transcribe_voice

    async def get(self, peer_id: int) -> str:
        """Xabar yozuvchi agent uchun kontekst: xulosa + oxirgi xabarlar."""
        summary, last_id = self.store.chat_summary(peer_id)
        msgs = [m async for m in self.user.iter_messages(peer_id, limit=self.max_messages, min_id=last_id)]
        msgs.reverse()  # eskidan yangiga

        if len(msgs) > SUMMARIZE_AFTER:
            old, recent = msgs[:-RECENT], msgs[-RECENT:]
            try:
                summary = await self._summarize(summary, [await self.line(peer_id, m) for m in old])
                self.store.save_chat_summary(peer_id, summary, old[-1].id)
            except ClaudeError:
                log.exception("Chat xulosasi yangilanmadi: %s", peer_id)
            msgs = recent

        await self.transcribe(peer_id, msgs)
        lines = [x for x in [await self.line(peer_id, m) for m in msgs] if x]
        parts = []
        if summary:
            parts.append(f"OLDINGI YOZISHMA XULOSASI:\n{summary}")
        if lines:
            parts.append("OXIRGI XABARLAR (eskidan yangiga, 'Men' = egasi):\n" + "\n".join(lines))
        return "\n\n".join(parts)

    async def _summarize(self, summary: str, lines: list[str]) -> str:
        chunk: list[str] = []
        size = 0
        for line in [x for x in lines if x] + [None]:
            if chunk and (line is None or size + len(line) > CHUNK_CHARS):
                summary = await self.claude.summarize_chat(previous=summary, messages="\n".join(chunk))
                chunk, size = [], 0
            if line is not None:
                chunk.append(line)
                size += len(line) + 1
        return summary

    async def transcribe(self, peer_id: int, msgs: list) -> None:
        if not self.transcribe_voice:
            return
        todo = [m for m in msgs if m.voice and self.store.voice_text(peer_id, m.id) is None]
        for m in todo[-MAX_VOICE:]:
            if (getattr(m.file, "duration", None) or 0) > MAX_VOICE_SECONDS:
                continue
            try:
                text = await self.voice.speech_to_text(await m.download_media(file=bytes))
            except VoiceError as e:
                log.warning("Chatdagi ovozli xabar o'qilmadi: %s", e)
                return
            self.store.save_voice_text(peer_id, m.id, text)

    async def line(self, peer_id: int, m) -> str:
        if m.voice:
            text = self.store.voice_text(peer_id, m.id)
            body = f"[ovozli] {text}" if text else "[ovozli xabar]"
        elif m.raw_text:
            body = m.raw_text
        elif m.photo:
            body = "[rasm]"
        elif m.file:
            body = f"[fayl: {m.file.name or 'nomsiz'}]"
        else:
            return ""
        who = "Men" if m.out else utils.get_display_name(await m.get_sender()) or "U"
        when: datetime = m.date.astimezone(self.tz)
        return f"[{when:%Y-%m-%d %H:%M}] {who}: {' '.join(body.split())[:600]}"
