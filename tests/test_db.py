from datetime import datetime, time
from zoneinfo import ZoneInfo

from assistant.db import Store, compute_remind_at

TZ = ZoneInfo("Asia/Tashkent")
UTC = ZoneInfo("UTC")


def test_remind_at_with_time_is_10_minutes_before():
    at = compute_remind_at("2026-12-14", "15:00", TZ, time(8, 0), 10)
    assert at.astimezone(TZ) == datetime(2026, 12, 14, 14, 50, tzinfo=TZ)


def test_remind_at_without_time_is_morning():
    at = compute_remind_at("2026-12-14", None, TZ, time(8, 0), 10)
    assert at.astimezone(TZ) == datetime(2026, 12, 14, 8, 0, tzinfo=TZ)


def test_remind_at_without_date_is_none():
    assert compute_remind_at(None, None, TZ, time(8, 0), 10) is None


def test_store_reminders_and_history(tmp_path):
    s = Store(tmp_path / "t.db")
    past = datetime(2026, 1, 1, tzinfo=UTC)
    future = datetime(2030, 1, 1, tzinfo=UTC)
    a = s.add_task(description="Hisobot", assignee_id=42, assignee_name="Alisher",
                   due_date="2026-01-01", due_time=None, remind_at=past, sent=True)
    s.add_task(description="Uchrashuv", assignee_id=42, assignee_name="Alisher",
               due_date="2030-01-01", due_time="10:00", remind_at=future, sent=True)
    s.add_task(description="Bank", assignee_id=None, assignee_name="Men",
               due_date="2026-01-01", due_time=None, remind_at=past)

    due = s.due_reminders(datetime(2026, 6, 1, tzinfo=UTC))
    assert {t.description for t in due} == {"Hisobot", "Bank"}
    s.mark_reminded(a.id)
    assert {t.description for t in s.due_reminders(datetime(2026, 6, 1, tzinfo=UTC))} == {"Bank"}

    last = s.last_tasks_for(42)
    assert [t.description for t in last] == ["Uchrashuv", "Hisobot"]
    assert [t.description for t in s.tasks_on("2026-01-01")] == ["Hisobot", "Bank"]

    s.set_status(a.id, "done")
    assert [t.description for t in s.tasks_on("2026-01-01")] == ["Bank"]


def test_drafts(tmp_path):
    s = Store(tmp_path / "t.db")
    d = s.save_draft({"stage": "confirm", "message": "Salom"})
    assert s.latest_pending_draft() == d
    s.set_draft_status(d, "sent")
    assert s.latest_pending_draft() is None
    assert s.get_draft(d) == ({"stage": "confirm", "message": "Salom"}, "sent")
