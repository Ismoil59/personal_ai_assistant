"""Bajarilganini kuzatish: ishchining javobidan vazifa tugaganini aniqlaydi."""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import datetime

from telethon import TelegramClient

from .context import ContextAgent
from .db import Store, Task
from .formatting import task_line
from .llm import Claude

log = logging.getLogger(__name__)

WINDOW = 40  # ko'rib chiqiladigan oxirgi xabarlar


class ReplyTracker:
    def __init__(self, user: TelegramClient, store: Store, claude: Claude, context: ContextAgent):
        self.user, self.store, self.claude, self.context = user, store, claude, context
        self._locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def check(self, peer_id: int) -> list[tuple[Task, str]]:
        """Yangi javoblarni o'qib, tugagan vazifalarni yopadi va ularni qaytaradi."""
        async with self._locks[peer_id]:
            tasks = {t.id: t for t in self.store.open_tasks_for(peer_id)}
            if not tasks:
                return []
            since = min(datetime.fromisoformat(t.sent_at or t.created_at) for t in tasks.values())
            last = self.store.last_checked_reply(peer_id)
            msgs = [m async for m in self.user.iter_messages(peer_id, limit=WINDOW)]
            msgs.reverse()
            new = [m for m in msgs if not m.out and m.id > last and m.date > since]
            if not new:
                return []
            await self.context.transcribe(peer_id, new)
            by_id = {m.id: m for m in msgs}
            lines = []
            for m in new:
                line = await self.context.line(peer_id, m)
                quoted = by_id.get(getattr(m, "reply_to_msg_id", None))
                if line and quoted is not None:
                    line += f" (shu xabarga javob: {await self.context.line(peer_id, quoted)})"
                if line:
                    lines.append(line)
            found: list[dict] = []
            if lines:
                old = [await self.context.line(peer_id, m) for m in msgs if m.id < new[0].id]
                found = await self.claude.find_completed(
                    tasks="\n".join(f"{task_line(t)} (berilgan: {t.created_at[:16]} UTC)" for t in tasks.values()),
                    context="\n".join(x for x in old[-20:] if x),
                    new_messages="\n".join(lines),
                )
            self.store.set_checked_reply(peer_id, new[-1].id)
            done = []
            for item in found:
                task = tasks.pop(item["task_id"], None)  # faqat shu odamning ochiq vazifalari
                if task and self.store.get_task(task.id).status == "open":
                    self.store.set_status(task.id, "done")
                    done.append((task, item["evidence"]))
            return done
