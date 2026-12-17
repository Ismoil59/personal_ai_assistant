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

-- Egasi va yordamchi o'rtasidagi suhbat
CREATE TABLE IF NOT EXISTS dialog (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,             -- owner | assistant
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Kontekst agenti xotirasi: har bir chat xulosasi va qaysi xabargacha o'qilgani
CREATE TABLE IF NOT EXISTS chat_summaries (
    peer_id INTEGER PRIMARY KEY,
    summary TEXT NOT NULL,
    last_message_id INTEGER NOT NULL
);

-- Egasi tuzatgan so'zlar: bot nima deb eshitgan -> aslida nima
CREATE TABLE IF NOT EXISTS vocabulary (
    heard TEXT PRIMARY KEY,
    meant TEXT NOT NULL
);

-- Takrorlanuvchi vazifa va xabarlar
CREATE TABLE IF NOT EXISTS recurrences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,             -- personal | task | message
    payload TEXT NOT NULL,          -- matn, qabul qiluvchi va h.k.
    repeat TEXT NOT NULL,           -- {"freq", "weekdays", "month_day"}
    clock TEXT NOT NULL,            -- HH:MM
    next_run TEXT NOT NULL,         -- ISO datetime (UTC)
    active INTEGER NOT NULL DEFAULT 1
);

-- Ishchi javoblari qaysi xabargacha tekshirilgani
CREATE TABLE IF NOT EXISTS reply_checks (
    peer_id INTEGER PRIMARY KEY,
    last_message_id INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- iCloud kalendariga qaysi holatda yozilgani
CREATE TABLE IF NOT EXISTS calendar_state (
    task_id INTEGER PRIMARY KEY,
    signature TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS voice_texts (
    peer_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (peer_id, message_id)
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
    closed_at: str | None = None
    recurrence_id: int | None = None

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
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        have = {r["name"] for r in self.conn.execute("PRAGMA table_info(tasks)")}
        for name, kind in (("closed_at", "TEXT"), ("recurrence_id", "INTEGER"), ("overdue_notified", "INTEGER")):
            if name not in have:
                self.conn.execute(f"ALTER TABLE tasks ADD COLUMN {name} {kind}")
        if "overdue_notified" not in have:
            # Yangilanishdan oldin muddati o'tganlar bo'yicha ishchilarga birdan yozib yubormaslik uchun
            self.conn.execute("UPDATE tasks SET overdue_notified=1 WHERE due_date < date('now', 'localtime')")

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
        recurrence_id: int | None = None,
    ) -> Task:
        now = datetime.now(ZoneInfo("UTC")).isoformat()
        cur = self.conn.execute(
            """INSERT INTO tasks (description, assignee_id, assignee_name, due_date, due_time,
                   remind_at, message_text, language, created_at, sent_at, recurrence_id)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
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
                recurrence_id,
            ),
        )
        self.conn.commit()
        return self.get_task(cur.lastrowid)

    def get_task(self, task_id: int) -> Task | None:
        row = self.conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return _task(row) if row else None

    def set_status(self, task_id: int, status: str) -> None:
        closed = None if status == "open" else datetime.now(ZoneInfo("UTC")).isoformat()
        self.conn.execute("UPDATE tasks SET status=?, closed_at=? WHERE id=?", (status, closed, task_id))
        self.conn.commit()

    def mark_reminded(self, task_id: int) -> None:
        self.conn.execute("UPDATE tasks SET reminded=1 WHERE id=?", (task_id,))
        self.conn.commit()

    def open_tasks_for(self, peer_id: int) -> list[Task]:
        rows = self.conn.execute("SELECT * FROM tasks WHERE status='open' AND assignee_id=? ORDER BY id", (peer_id,))
        return [_task(r) for r in rows]

    def assignees_with_open_tasks(self) -> list[int]:
        rows = self.conn.execute("SELECT DISTINCT assignee_id FROM tasks WHERE status='open' AND assignee_id IS NOT NULL")
        return [r["assignee_id"] for r in rows]

    def overdue_unnotified(self) -> list[Task]:
        """Ishchilarning muddati bor ochiq vazifalari; muddat o'tganini chaqiruvchi tekshiradi."""
        rows = self.conn.execute(
            """SELECT * FROM tasks WHERE status='open' AND assignee_id IS NOT NULL AND due_date IS NOT NULL
                   AND COALESCE(overdue_notified, 0)=0 ORDER BY due_date, id"""
        )
        return [_task(r) for r in rows]

    def mark_overdue_notified(self, task_id: int) -> None:
        self.conn.execute("UPDATE tasks SET overdue_notified=1, reminded=1 WHERE id=?", (task_id,))
        self.conn.commit()

    def closed_between(self, start: datetime, end: datetime) -> list[Task]:
        rows = self.conn.execute(
            "SELECT * FROM tasks WHERE status='done' AND closed_at >= ? AND closed_at < ? ORDER BY closed_at",
            (start.astimezone(ZoneInfo("UTC")).isoformat(), end.astimezone(ZoneInfo("UTC")).isoformat()),
        )
        return [_task(r) for r in rows]

    # ---- recurrences ----
    def add_recurrence(self, kind: str, payload: dict, repeat: dict, clock: str, next_run: datetime) -> int:
        cur = self.conn.execute(
            "INSERT INTO recurrences (kind, payload, repeat, clock, next_run) VALUES (?,?,?,?,?)",
            (kind, json.dumps(payload, ensure_ascii=False), json.dumps(repeat), clock,
             next_run.astimezone(ZoneInfo("UTC")).isoformat()),
        )
        self.conn.commit()
        return cur.lastrowid

    def recurrences(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM recurrences WHERE active=1 ORDER BY id").fetchall()
        return [{**dict(r), "payload": json.loads(r["payload"]), "repeat": json.loads(r["repeat"])} for r in rows]

    def set_next_run(self, rec_id: int, next_run: datetime) -> None:
        self.conn.execute("UPDATE recurrences SET next_run=? WHERE id=?",
                          (next_run.astimezone(ZoneInfo("UTC")).isoformat(), rec_id))
        self.conn.commit()

    def stop_recurrence(self, rec_id: int) -> None:
        self.conn.execute("UPDATE recurrences SET active=0 WHERE id=?", (rec_id,))
        self.conn.commit()

    def open_occurrences(self, rec_id: int) -> list[Task]:
        rows = self.conn.execute("SELECT * FROM tasks WHERE status='open' AND recurrence_id=?", (rec_id,))
        return [_task(r) for r in rows]

    # ---- kv / reply checks ----
    def get_value(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set_value(self, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, value))
        self.conn.commit()

    def last_checked_reply(self, peer_id: int) -> int:
        row = self.conn.execute("SELECT last_message_id FROM reply_checks WHERE peer_id=?", (peer_id,)).fetchone()
        return row["last_message_id"] if row else 0

    def set_checked_reply(self, peer_id: int, message_id: int) -> None:
        self.conn.execute("INSERT OR REPLACE INTO reply_checks VALUES (?,?)", (peer_id, message_id))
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

    def assignee_names(self, limit: int = 50) -> list[str]:
        rows = self.conn.execute(
            """SELECT assignee_name FROM tasks WHERE assignee_id IS NOT NULL
                   GROUP BY assignee_name ORDER BY MAX(id) DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [r["assignee_name"] for r in rows]

    # ---- calendar ----
    def calendar_tasks(self) -> list[tuple[Task, str | None]]:
        rows = self.conn.execute(
            """SELECT t.*, c.signature FROM tasks t LEFT JOIN calendar_state c ON c.task_id = t.id
                   WHERE t.due_date IS NOT NULL AND t.due_time IS NOT NULL ORDER BY t.id"""
        ).fetchall()
        return [(_task(r), r["signature"]) for r in rows]

    def set_calendar_state(self, task_id: int, signature: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO calendar_state VALUES (?,?)", (task_id, signature))
        self.conn.commit()

    # ---- context ----
    def add_dialog(self, role: str, text: str) -> None:
        self.conn.execute(
            "INSERT INTO dialog (role, text, created_at) VALUES (?,?,?)",
            (role, text, datetime.now(ZoneInfo("UTC")).isoformat()),
        )
        self.conn.execute("DELETE FROM dialog WHERE id <= (SELECT MAX(id) FROM dialog) - 200")
        self.conn.commit()

    def dialog_since(self, after_id: int, limit: int = 200) -> list[tuple[int, str, str, str]]:
        rows = self.conn.execute(
            "SELECT id, role, text, created_at FROM dialog WHERE id > ? ORDER BY id LIMIT ?", (after_id, limit)
        ).fetchall()
        return [(r["id"], r["role"], r["text"], r["created_at"]) for r in rows]

    def last_dialog_id(self) -> int:
        return self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM dialog").fetchone()[0]

    def recent_dialog(self, limit: int = 24) -> list[tuple[str, str]]:
        rows = self.conn.execute("SELECT role, text FROM dialog ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [(r["role"], r["text"]) for r in reversed(rows)]

    def learn_word(self, heard: str, meant: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO vocabulary VALUES (?,?)", (heard.strip().lower(), meant.strip()))
        self.conn.commit()

    def vocabulary(self, limit: int = 100) -> list[tuple[str, str]]:
        rows = self.conn.execute("SELECT heard, meant FROM vocabulary ORDER BY rowid DESC LIMIT ?", (limit,))
        return [(r["heard"], r["meant"]) for r in rows]

    def chat_summary(self, peer_id: int) -> tuple[str, int]:
        row = self.conn.execute("SELECT * FROM chat_summaries WHERE peer_id=?", (peer_id,)).fetchone()
        return (row["summary"], row["last_message_id"]) if row else ("", 0)

    def save_chat_summary(self, peer_id: int, summary: str, last_message_id: int) -> None:
        self.conn.execute("INSERT OR REPLACE INTO chat_summaries VALUES (?,?,?)", (peer_id, summary, last_message_id))
        self.conn.commit()

    def voice_text(self, peer_id: int, message_id: int) -> str | None:
        row = self.conn.execute(
            "SELECT text FROM voice_texts WHERE peer_id=? AND message_id=?", (peer_id, message_id)
        ).fetchone()
        return row["text"] if row else None

    def sent_message_texts(self, limit: int = 500) -> set[str]:
        """Bot egasi nomidan yuborgan xabarlar matni (uslub namunalariga kirmasin)."""
        rows = self.conn.execute(
            "SELECT payload FROM drafts WHERE status='sent' ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        texts = {(json.loads(r["payload"]).get("message") or "").strip() for r in rows}
        texts |= {r["message_text"].strip() for r in self.conn.execute(
            "SELECT message_text FROM tasks WHERE message_text IS NOT NULL ORDER BY id DESC LIMIT ?", (limit,))}
        return {t for t in texts if t}

    def save_voice_text(self, peer_id: int, message_id: int, text: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO voice_texts VALUES (?,?,?)", (peer_id, message_id, text))
        self.conn.commit()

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

    def pending_drafts(self, status: str = "pending") -> list[tuple[int, dict]]:
        rows = self.conn.execute("SELECT id, payload FROM drafts WHERE status=? ORDER BY id", (status,)).fetchall()
        return [(r["id"], json.loads(r["payload"])) for r in rows]

    def update_draft(self, draft_id: int, payload: dict) -> None:
        self.conn.execute(
            "UPDATE drafts SET payload=? WHERE id=?", (json.dumps(payload, ensure_ascii=False), draft_id)
        )
        self.conn.commit()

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
        closed_at=row["closed_at"],
        recurrence_id=row["recurrence_id"],
    )
