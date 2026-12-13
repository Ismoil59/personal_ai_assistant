"""Egaga ko'rsatiladigan matnlarni shakllantirish."""
from __future__ import annotations

from .db import Task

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
