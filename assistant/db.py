"""SQLite ombori: vazifalar va qoralamalar."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    description TEXT NOT NULL,
    assignee_id INTEGER,            -- Telegram peer id (NULL = egasining o'z vazifasi)
    assignee_name TEXT NOT NULL,
    due_date TEXT,                  -- YYYY-MM-DD (mahalliy sana)
    due_time TEXT,                  -- HH:MM yoki NULL
    remind_at TEXT,                 -- ISO datetime (UTC)
    reminded INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'open',   -- open | done | cancelled
    message_text TEXT,              -- ishchiga yuborilgan matn
    language TEXT,
    created_at TEXT NOT NULL,
    sent_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_assignee ON tasks(assignee_id, created_at);
CREATE INDEX IF NOT EXISTS idx_tasks_remind ON tasks(reminded, remind_at);

-- Egasining yordamchi bilan barcha yozishmalari (matn va ovozlar matni) — agentlar uchun xotira
CREATE TABLE IF NOT EXISTS owner_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,             -- owner | assistant
    kind TEXT NOT NULL,             -- text | voice
    text TEXT NOT NULL,
    tg_msg_id INTEGER,              -- Telegram xabar id (import takrorlanmasligi uchun)
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_owner_log_msg ON owner_log(tg_msg_id) WHERE tg_msg_id IS NOT NULL;

-- Uzoq muddatli xotira: egasi haqida o'rganilgan bilimlar (profil) va sozlamalar
CREATE TABLE IF NOT EXISTS memory (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'  -- pending | sent | cancelled
);
"""


@dataclass
class Task:
    id: int
    description: str
    assignee_id: int | None
    assignee_name: str
    due_date: str | None
    due_time: str | None
    remind_at: str | None
    reminded: bool
    status: str
    message_text: str | None
    language: str | None
    created_at: str
    sent_at: str | None

    @property
    def is_personal(self) -> bool:
        return self.assignee_id is None

    def due_label(self) -> str:
        if not self.due_date:
            return "muddatsiz"
        return f"{self.due_date} {self.due_time}" if self.due_time else self.due_date


def compute_remind_at(
    due_date: str | None,
    due_time: str | None,
    tz: ZoneInfo,
    morning: time,
    before_minutes: int,
) -> datetime | None:
    """Vaqtsiz vazifa -> o'sha kuni ertalab; vaqtli -> N daqiqa oldin."""
    if not due_date:
        return None
    day = datetime.strptime(due_date, "%Y-%m-%d").date()
    if due_time:
        hh, mm = (int(x) for x in due_time.split(":"))
        local = datetime.combine(day, time(hh, mm), tzinfo=tz) - timedelta(minutes=before_minutes)
    else:
        local = datetime.combine(day, morning, tzinfo=tz)
    return local.astimezone(ZoneInfo("UTC"))


@dataclass
class LogEntry:
    id: int
    role: str
    kind: str
    text: str
    created_at: str


class MemoryMixin:
    conn: sqlite3.Connection

    def add_log(
        self, role: str, text: str, kind: str = "text", tg_msg_id: int | None = None,
        created_at: datetime | None = None,
    ) -> bool:
        """Yozishmani saqlaydi. Shu Telegram xabari avval saqlangan bo'lsa False qaytaradi."""
        text = (text or "").strip()
        if not text:
            return False
        ts = (created_at or datetime.now(ZoneInfo("UTC"))).astimezone(ZoneInfo("UTC")).isoformat()
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO owner_log (role, kind, text, tg_msg_id, created_at) VALUES (?,?,?,?,?)",
            (role, kind, text, tg_msg_id, ts),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def recent_log(self, limit: int = 30) -> list[LogEntry]:
        rows = self.conn.execute(
            "SELECT * FROM owner_log ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [LogEntry(r["id"], r["role"], r["kind"], r["text"], r["created_at"]) for r in reversed(rows)]

    def log_since(self, after_id: int, limit: int = 400) -> list[LogEntry]:
        rows = self.conn.execute(
            "SELECT * FROM owner_log WHERE id > ? ORDER BY id LIMIT ?", (after_id, limit)
        ).fetchall()
        return [LogEntry(r["id"], r["role"], r["kind"], r["text"], r["created_at"]) for r in rows]

    def log_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM owner_log").fetchone()[0]

    def last_log_id(self) -> int:
        return self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM owner_log").fetchone()[0]

    def get_memory(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM memory WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_memory(self, key: str, value: str) -> None:
        self.conn.execute(
            """INSERT INTO memory (key, value, updated_at) VALUES (?,?,?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
            (key, value, datetime.now(ZoneInfo("UTC")).isoformat()),
        )
        self.conn.commit()


class Store(MemoryMixin):
    def __init__(self, path: Path | str):
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ---- tasks ----
    def add_task(
        self,
        *,
        description: str,
        assignee_id: int | None,
        assignee_name: str,
        due_date: str | None,
        due_time: str | None,
        remind_at: datetime | None,
        message_text: str | None = None,
        language: str | None = None,
        sent: bool = False,
    ) -> Task:
        now = datetime.now(ZoneInfo("UTC")).isoformat()
        cur = self.conn.execute(
            """INSERT INTO tasks (description, assignee_id, assignee_name, due_date, due_time,
                   remind_at, message_text, language, created_at, sent_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                description,
                assignee_id,
                assignee_name,
                due_date,
                due_time,
                remind_at.isoformat() if remind_at else None,
                message_text,
                language,
                now,
                now if sent else None,
            ),
        )
        self.conn.commit()
        return self.get_task(cur.lastrowid)

    def get_task(self, task_id: int) -> Task | None:
        row = self.conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return _task(row) if row else None

    def set_status(self, task_id: int, status: str) -> None:
        self.conn.execute("UPDATE tasks SET status=? WHERE id=?", (status, task_id))
        self.conn.commit()

    def mark_reminded(self, task_id: int) -> None:
        self.conn.execute("UPDATE tasks SET reminded=1 WHERE id=?", (task_id,))
        self.conn.commit()

    def due_reminders(self, now_utc: datetime) -> list[Task]:
        rows = self.conn.execute(
            """SELECT * FROM tasks WHERE status='open' AND reminded=0
                   AND remind_at IS NOT NULL AND remind_at <= ? ORDER BY remind_at""",
            (now_utc.isoformat(),),
        ).fetchall()
        return [_task(r) for r in rows]

    def tasks_on(self, day: str) -> list[Task]:
        rows = self.conn.execute(
            """SELECT * FROM tasks WHERE status='open' AND due_date=?
                   ORDER BY COALESCE(due_time,'00:00'), id""",
            (day,),
        ).fetchall()
        return [_task(r) for r in rows]

    def open_tasks(self, limit: int = 50) -> list[Task]:
        rows = self.conn.execute(
            """SELECT * FROM tasks WHERE status='open'
                   ORDER BY COALESCE(due_date,'9999'), COALESCE(due_time,'00:00') LIMIT ?""",
            (limit,),
        ).fetchall()
        return [_task(r) for r in rows]

    def last_tasks_for(self, assignee_id: int, limit: int = 5) -> list[Task]:
        rows = self.conn.execute(
            "SELECT * FROM tasks WHERE assignee_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
            (assignee_id, limit),
        ).fetchall()
        return [_task(r) for r in rows]

    def find_assignee_tasks_by_name(self, name: str, limit: int = 5) -> list[Task]:
        rows = self.conn.execute(
            """SELECT * FROM tasks WHERE assignee_name LIKE ?
                   ORDER BY created_at DESC, id DESC LIMIT ?""",
            (f"%{name}%", limit),
        ).fetchall()
        return [_task(r) for r in rows]

    # ---- drafts ----
    def save_draft(self, payload: dict) -> int:
        cur = self.conn.execute(
            "INSERT INTO drafts (payload, created_at) VALUES (?, ?)",
            (json.dumps(payload, ensure_ascii=False), datetime.now(ZoneInfo("UTC")).isoformat()),
        )
        self.conn.commit()
        return cur.lastrowid

    def get_draft(self, draft_id: int) -> tuple[dict, str] | None:
        row = self.conn.execute("SELECT payload, status FROM drafts WHERE id=?", (draft_id,)).fetchone()
        return (json.loads(row["payload"]), row["status"]) if row else None

    def latest_pending_draft(self) -> int | None:
        row = self.conn.execute(
            "SELECT id FROM drafts WHERE status='pending' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return row["id"] if row else None

    def set_draft_status(self, draft_id: int, status: str) -> None:
        self.conn.execute("UPDATE drafts SET status=? WHERE id=?", (status, draft_id))
        self.conn.commit()


def _task(row: sqlite3.Row) -> Task:
    return Task(
        id=row["id"],
        description=row["description"],
        assignee_id=row["assignee_id"],
        assignee_name=row["assignee_name"],
        due_date=row["due_date"],
        due_time=row["due_time"],
        remind_at=row["remind_at"],
        reminded=bool(row["reminded"]),
        status=row["status"],
        message_text=row["message_text"],
        language=row["language"],
        created_at=row["created_at"],
        sent_at=row["sent_at"],
    )
