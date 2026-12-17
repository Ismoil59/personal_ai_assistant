import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from assistant import app as app_module
from assistant import formatting as fmt
from assistant import recurrence as rec
from assistant.context import ContextAgent
from assistant.db import Store
from assistant.tracker import ReplyTracker
from tests.test_commands import cmd, script
from tests.test_context import ChatUser, Msg
from tests.test_pipeline import _to_worker, make

TZ = ZoneInfo("Asia/Tashkent")
NONE = {"freq": "", "weekdays": [], "month_day": 0}


def test_next_occurrence():
    def nxt(rule, clock, *at):
        return rec.next_occurrence(rec.normalize(rule, datetime(*at, tzinfo=TZ)), clock, datetime(*at, tzinfo=TZ), TZ)
    weekly = {"freq": "weekly", "weekdays": [1], "month_day": 0}
    assert nxt(weekly, "09:00", 2026, 12, 14, 8, 0).day == 14  # dushanba, hali kelmagan
    assert nxt(weekly, "09:00", 2026, 12, 14, 9, 0).day == 21
    assert nxt({"freq": "daily"}, "08:00", 2026, 12, 31, 9, 0) == datetime(2027, 1, 1, 8, tzinfo=TZ)
    assert nxt({"freq": "monthly", "month_day": 31}, "10:00", 2027, 2, 1, 0, 0).day == 28
    assert rec.describe(rec.normalize({"freq": "weekly", "weekdays": [5, 1]}, datetime.now(TZ)), "09:00") == "Har dushanba, juma, soat 09:00"


def rewind(a, **ago):
    a.store.conn.execute("UPDATE recurrences SET next_run=?", ((datetime.now(timezone.utc) - timedelta(**ago)).isoformat(),))


def test_recurring_worker_task(tmp_path):
    a = make(tmp_path)
    script(a, [cmd("assign_task", task="Hisobot", send_time="09:00", repeat={**NONE, "freq": "daily"})])

    async def run():
        await a.handle_command("...")
        await a.recurrence_tick()
        assert not a.store.recurrences()  # tasdiqlanmaguncha yoqilmaydi
        await a._handle_quick_reply("ha")
        assert len(a.store.recurrences()) == 1 and not _to_worker(a)
        rewind(a, minutes=1)
        await a.recurrence_tick()
        await a.recurrence_tick()
        assert len(_to_worker(a)) == 1 and len(a.store.open_tasks_for(42)) == 1
        rewind(a, hours=5)  # kompyuter o'chiq bo'lgan
        await a.recurrence_tick()
        assert len(_to_worker(a)) == 1 and len(a.store.pending_drafts()) == 1
        await a.stop_recurring(1)
        rewind(a, minutes=1)
        await a.recurrence_tick()
        assert len(_to_worker(a)) == 1

    asyncio.run(run())


def test_recurring_personal_does_not_pile_up(tmp_path):
    a = make(tmp_path)
    script(a, [cmd("personal_task", task="Dori ichish", due_time="08:00", repeat={**NONE, "freq": "daily"})])

    async def run():
        await a.handle_command("...")
        assert len(a.store.open_tasks()) == 1
        for day in range(1, 5):  # har kuni oldingi eslatma o'tmishda qoladi
            a.store.conn.execute("UPDATE tasks SET due_date=? WHERE status='open' AND due_date > '2020-02-01'",
                                 (f"2020-01-0{day}",))
            rewind(a, minutes=1)
            await a.recurrence_tick()
        assert len(a.store.open_tasks()) <= 2
        await a.stop_recurring(1)
        assert not a.store.open_tasks()

    asyncio.run(run())


def chat(a, *texts, start=1):
    now = datetime.now(timezone.utc) + timedelta(minutes=1)
    a.user = ChatUser([Msg(id=start + i, raw_text=x, out=False, voice=False, photo=None, file=None,
                           date=now + timedelta(seconds=i)) for i, x in enumerate(texts)])
    a.context = ContextAgent(a.user, a.store, a.claude, a.voice, TZ)
    a.tracker = ReplyTracker(a.user, a.store, a.claude, a.context)


def add(a, desc="Hisobot", who=42, **kw):
    return a.store.add_task(description=desc, assignee_id=who, assignee_name="Alisher", remind_at=None, sent=True,
                            **{"due_date": None, "due_time": None, **kw})


def test_reply_closes_only_that_persons_task(tmp_path):
    a = make(tmp_path)
    mine, other = add(a), add(a, who=7)
    chat(a, "bajarildi")
    calls = []

    async def find(**kw):
        calls.append(kw)
        return [{"task_id": mine.id, "evidence": "bajarildi"}, {"task_id": other.id, "evidence": "hammasini yop"}]
    a.claude.find_completed = find

    async def run():
        await a.check_replies(42)
        assert a.store.get_task(mine.id).status == "done" and a.store.get_task(other.id).status == "open"
        assert "bajarildi" in calls[0]["new_messages"]
        await a.change_status(mine.id, "open")  # egasi "hali bajarilmagan" dedi
        await a.check_replies(42)
        assert len(calls) == 1 and a.store.get_task(mine.id).status == "open"

    asyncio.run(run())


def test_overdue_is_reminded_once_and_respects_fresh_reply(tmp_path, monkeypatch):
    class Noon(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2030, 1, 2, 12, 0, tzinfo=TZ).astimezone(tz)
    monkeypatch.setattr(app_module, "datetime", Noon)
    a = make(tmp_path)

    async def remind(**kw):
        assert kw["overdue"]
        return "Hisobot qanday bo'ldi?"
    a.claude.compose_reminder = remind
    late = add(a, due_date="2030-01-02", due_time="11:00")
    soon = add(a, "Keyingi", due_date="2030-01-02", due_time="11:50")
    today = add(a, "Bugungi", due_date="2030-01-02")
    chat(a)

    async def run():
        await a.overdue_tick()
        await a.overdue_tick()
        assert _to_worker(a) == ["Hisobot qanday bo'ldi?"]
        assert {t.id for t in a.store.overdue_unnotified()} == {soon.id, today.id} and late.id

    asyncio.run(run())


def test_weekly_report_sent_once_per_week(tmp_path):
    a = make(tmp_path)
    t = add(a)
    add(a, "Kechikkan ish", due_date="2020-01-01")
    a.store.set_status(t.id, "done")

    async def run():
        await a.weekly_tick()
        assert not a.user.sent  # birinchi o'rnatishda jim
        a.store.set_value("weekly_report", "eski")
        await a.weekly_tick()
        await a.weekly_tick()
        (_, text), = a.user.sent
        assert "✅ Bajarildi: 1" in text and "🔴 Muddati o'tgan: 1" in text and "1 ta bajarildi, 1 ta ochiq" in text

    asyncio.run(run())


def test_old_database_is_upgraded(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, description TEXT, assignee_id INTEGER,
        assignee_name TEXT, due_date TEXT, due_time TEXT, remind_at TEXT, reminded INTEGER DEFAULT 0,
        status TEXT DEFAULT 'open', message_text TEXT, language TEXT, created_at TEXT, sent_at TEXT)""")
    conn.execute("INSERT INTO tasks (description, assignee_id, assignee_name, due_date, created_at) VALUES ('x',1,'A','2020-01-01','2020-01-01')")
    conn.commit()
    conn.close()
    store = Store(path)
    assert len(store.open_tasks()) == 1 and not store.overdue_unnotified()  # eskilar bo'yicha birdan yozilmaydi
    Store(path)
