"""Egaga ko'rsatiladigan matnlarni shakllantirish."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .db import LogEntry, Task
from .weather import Weather

STATUS = {"open": "⏳", "done": "✅", "cancelled": "✖️"}
STATUS_TEXT = {"open": "ochiq", "done": "bajarildi", "cancelled": "bekor qilindi"}
MONTHS = ("yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust",
          "sentabr", "oktabr", "noyabr", "dekabr")
WEEKDAYS = ("Dushanba", "Seshanba", "Chorshanba", "Payshanba", "Juma", "Shanba", "Yakshanba")
LINE = "━" * 14


def day_name(day: str, today: date) -> str:
    d = datetime.strptime(day, "%Y-%m-%d").date()
    text = f"{d.day}-{MONTHS[d.month - 1]}" + (f" {d.year}" if d.year != today.year else "")
    prefix = {0: "Bugun", 1: "Ertaga", -1: "Kecha"}.get((d - today).days)
    return f"{prefix}, {text}" if prefix else text


def due_text(t: Task, today: date) -> str:
    if not t.due_date:
        return "muddatsiz"
    return day_name(t.due_date, today) + (f", soat {t.due_time}" if t.due_time else "")


def _who(t: Task) -> str:
    return "O'zingiz" if t.is_personal else t.assignee_name


def task_line(t: Task) -> str:
    """Bir qatorli ko'rinish (Claude uchun kontekst)."""
    who = "o'zingiz" if t.is_personal else t.assignee_name
    return f"{STATUS.get(t.status, '•')} #{t.id} [{t.due_label()}] {who}: {t.description}"


def task_card(t: Task, today: date) -> str:
    return f"📌 #{t.id} {t.description}\n👤 {_who(t)}\n📅 {due_text(t, today)}"


def task_list(title: str, tasks: list[Task], now: datetime) -> str:
    """Vazifalarni muddat bo'yicha guruhlab ko'rsatadi: kechikkan, bugun, ertaga, ..., muddatsiz."""
    if not tasks:
        return f"📋 {title}\n\nVazifa yo'q."
    today = now.date()
    groups: dict[str, list[Task]] = {}
    for t in sorted(tasks, key=lambda t: (t.due_date or "9999", t.due_time or "", t.id)):
        if not t.due_date:
            key = "📂 Muddatsiz"
        elif is_overdue(t, now):
            key = "🔴 Muddati o'tgan"
        else:
            key = f"📅 {day_name(t.due_date, today)}"
        groups.setdefault(key, []).append(t)
    out = [f"📋 {title} ({len(tasks)} ta)"]
    for key, items in groups.items():
        out.append("\n" + key)
        for t in items:
            if key.startswith("🔴"):
                when = f" ({due_text(t, today)})"
            else:
                when = f" (soat {t.due_time})" if t.due_time else ""
            out.append(f"#{t.id} {t.description}{when}\n      👤 {_who(t)}")
    return "\n".join(out)


def worker_history(name: str, tasks: list[Task], today: date, tz: ZoneInfo) -> str:
    if not tasks:
        return f"👤 {name}\n\nBu odamga hali vazifa berilmagan."
    out = [f"👤 {name}: oxirgi {len(tasks)} ta vazifa"]
    for t in tasks:
        given = datetime.fromisoformat(t.created_at).astimezone(tz).strftime("%Y-%m-%d")
        out.append(
            f"\n{STATUS.get(t.status, '•')} #{t.id} {t.description}\n"
            f"      Holati: {STATUS_TEXT.get(t.status, t.status)}\n"
            f"      Muddat: {due_text(t, today)}\n"
            f"      Berilgan: {day_name(given, today)}"
        )
    return "\n".join(out)


def _brief_line(t: Task, *, clock: bool) -> str:
    when = f"{t.due_time} " if clock and t.due_time else ""
    return f"• {when}{t.description}" + ("" if t.is_personal else f" ({t.assignee_name})")


def morning_brief(*, name: str, now: datetime, sky: Weather | None, plan: list[Task], important: list[Task],
                  advice: str, quote: str, max_plan: int = 15) -> str:
    today = now.date()
    head = [f"🌅 Xayrli tong, {name}!" if name else "🌅 Xayrli tong!",
            f"📅 {WEEKDAYS[today.weekday()]} | {today.day}-{MONTHS[today.month - 1]}"]
    if sky:
        head.append(f"{sky.emoji} {sky.temperature}°C" + (f"\n{sky.text}" if sky.text else ""))
    lines = [_brief_line(t, clock=True) for t in plan[:max_plan]]
    if len(plan) > max_plan:
        lines.append(f"... yana {len(plan) - max_plan} ta")
    blocks = [
        "\n\n".join(head),
        "🗓 Bugungi reja\n\n" + ("\n".join(lines) or "Bugunga reja belgilanmagan."),
        "🔥 Muhim vazifalar\n\n" + ("\n".join(_brief_line(t, clock=False) for t in important) or "Muhim vazifa yo'q."),
        f"💡 AI tavsiya\n\n{advice}",
        f"💬\n\n{quote}",
    ]
    return f"\n\n{LINE}\n\n".join(blocks)


def is_overdue(t: Task, now: datetime) -> bool:
    """`now` mahalliy vaqtda. Soati yo'q vazifa kun oxirigacha muddatida hisoblanadi."""
    return bool(t.due_date) and (t.due_date, t.due_time or "99:99") < (now.strftime("%Y-%m-%d"), now.strftime("%H:%M"))


def weekly_report(done: list[Task], open_: list[Task], start: datetime, now: datetime) -> str:
    today = now.date()
    overdue = [t for t in open_ if is_overdue(t, now)]
    out = [f"📊 Haftalik hisobot\n{day_name(start.strftime('%Y-%m-%d'), today)} dan {day_name(today.isoformat(), today)} gacha",
           f"\n✅ Bajarildi: {len(done)}\n⏳ Ochiq: {len(open_)}\n🔴 Muddati o'tgan: {len(overdue)}"]
    people: dict[tuple, list[Task]] = {}
    for t in done + open_:
        people.setdefault((not t.is_personal, t.assignee_id or 0), []).append(t)
    late_ids = {t.id for t in overdue}
    for key in sorted(people, key=lambda k: (k[0], _who(people[k][-1]))):
        items = people[key]
        ready = [t for t in items if t.status == "done"]
        late = [t for t in items if t.id in late_ids]
        out.append(f"\n👤 {_who(items[-1])}: {len(ready)} ta bajarildi, {len(items) - len(ready)} ta ochiq")
        out += [f"      ✅ {t.description}" for t in ready[:10]]
        if len(ready) > 10:
            out.append(f"      ... yana {len(ready) - 10} ta")
        out += [f"      🔴 #{t.id} {t.description} ({due_text(t, today)})" for t in late]
    if not people:
        out.append("\nBu hafta vazifa bo'lmagan.")
    return "\n".join(out)


def open_tasks_summary(tasks: list[Task]) -> str:
    return "\n".join(task_line(t) for t in tasks)


def worker_tasks_reply(tasks: list[Task], today: date) -> str:
    if not tasks:
        return "Sizga hozircha vazifa berilmagan."
    lines = ["Sizga oxirgi berilgan vazifalar:"]
    for t in tasks:
        lines.append(f"\n{STATUS.get(t.status, '•')} {t.description}\n      Muddat: {due_text(t, today)}")
    return "\n".join(lines)


def split_message(text: str, limit: int = 4000) -> list[str]:
    """Telegram 4096 belgidan uzun xabarni qabul qilmaydi."""
    parts, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(line[:limit])
            line = line[limit:]
        if cur and len(cur) + 1 + len(line) > limit:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    return parts + [cur] if cur.strip() else parts


def tomorrow(today: date) -> str:
    return (today + timedelta(days=1)).isoformat()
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


_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]+"
)


def speakable(text: str) -> str:
    """Ovozga aylantirishdan oldin emoji, markdown va ro'yxat belgilarini olib tashlaydi."""
    text = _EMOJI.sub("", text)
    text = re.sub(r"[*_`#>|]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    text = re.sub(r"https?://\S+", "", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def speech_chunks(text: str, limit: int = 2500) -> list[str]:
    """Uzun matnni gap chegarasida bo'lib, bir nechta ovozli xabarga ajratadi."""
    if not text:
        return []
    sentences = re.split(r"(?<=[.!?…])\s+|\n+", text)
    parts, cur = [], ""
    for s in sentences:
        s = s.strip()
        if not s:
            continue
        while len(s) > limit:
            parts.append(s[:limit])
            s = s[limit:]
        if cur and len(cur) + 1 + len(s) > limit:
            parts.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}" if cur else s
    if cur:
        parts.append(cur)
    return parts
