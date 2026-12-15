"""Egaga ko'rsatiladigan matnlarni shakllantirish."""
from __future__ import annotations

from zoneinfo import ZoneInfo
from datetime import datetime

from .db import LogEntry, Task

STATUS = {"open": "⏳", "done": "✅", "cancelled": "✖️"}


def task_line(t: Task) -> str:
    who = "o'zingiz" if t.is_personal else t.assignee_name
    return f"{STATUS.get(t.status, '•')} #{t.id} [{t.due_label()}] {who}: {t.description}"


def task_list(title: str, tasks: list[Task]) -> str:
    if not tasks:
        return f"{title}\n(vazifa yo'q)"
    return title + "\n" + "\n".join(task_line(t) for t in tasks)


def open_tasks_summary(tasks: list[Task]) -> str:
    return "\n".join(task_line(t) for t in tasks)


def worker_tasks_reply(tasks: list[Task]) -> str:
    if not tasks:
        return "Sizga hozircha vazifa berilmagan."
    lines = ["Sizga oxirgi berilgan vazifalar:"]
    for t in tasks:
        mark = STATUS.get(t.status, "•")
        lines.append(f"{mark} {t.description} — muddat: {t.due_label()}")
    return "\n".join(lines)


def conversation(entries: list[LogEntry], tz: ZoneInfo, max_chars: int = 500) -> str:
    lines = []
    for e in entries:
        who = "Egasi" if e.role == "owner" else "Yordamchi"
        if e.kind == "voice":
            who += " (ovozli)"
        when = datetime.fromisoformat(e.created_at).astimezone(tz).strftime("%m-%d %H:%M")
        text = e.text.replace("\n", " ")
        if len(text) > max_chars:
            text = text[:max_chars] + "…"
        lines.append(f"[{when}] {who}: {text}")
    return "\n".join(lines)
