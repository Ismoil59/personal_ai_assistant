"""Ertalabki 9:00 xabari."""
import asyncio
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from assistant import morning, weather
from assistant.llm import ClaudeError
from tests.test_pipeline import make

TZ = ZoneInfo("Asia/Tashkent")


@pytest.fixture
def bot(tmp_path, monkeypatch):
    a = make(tmp_path)
    a.clock = datetime(2026, 11, 19, 9, 0, tzinfo=TZ)

    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return a.clock.astimezone(tz)

    async def sky(lat, lng):
        return weather.parse({"current": {"temperature_2m": 17.6, "weather_code": 3}})

    async def advice(**kw):
        raise ClaudeError("limit")
    monkeypatch.setattr(morning, "datetime", FakeDT)
    monkeypatch.setattr(weather, "current", sky)
    a.claude.morning_advice = advice
    return a


def add(a, desc, day=None, clock=None, who=None):
    return a.store.add_task(description=desc, assignee_id=who, assignee_name="Alisher" if who else "Sanjar",
                            due_date=day, due_time=clock, remind_at=None)


def test_layout_matches_requested_message(bot):
    add(bot, "Uchrashuv")
    asyncio.run(bot.morning_tick())
    (_, text), = bot.user.sent
    parts = [p.strip() for p in text.removeprefix("🤖 ").split("━" * 14)]
    assert parts[0] == "🌅 Xayrli tong, Sanjar!\n\n📅 Payshanba | 19-noyabr\n\n☁️ 18°C\nBulutli"
    assert parts[1] == "🗓 Bugungi reja\n\nBugunga reja belgilanmagan."
    assert parts[2] == "🔥 Muhim vazifalar\n\n• Uchrashuv"
    assert parts[3] == "💡 AI tavsiya\n\nBugun \"Uchrashuv\"ni birinchi navbatda bajarish tavsiya etiladi."
    assert parts[4].startswith("💬") and len(parts) == 5


def test_sent_once_a_day_and_only_in_the_morning(bot):
    async def at(day, hour, minute=0):
        bot.clock = datetime(2026, 11, day, hour, minute, tzinfo=TZ)
        await bot.morning_tick()
        return len(bot.user.sent)

    async def run():
        assert await at(19, 8, 59) == 0
        assert await at(19, 9) == 1
        assert await at(19, 9, 1) == 1
        assert await at(20, 14) == 1  # kechqurun yoqilgan bo'lsa jim
        assert await at(21, 10, 30) == 2  # 9:00 da o'chiq bo'lgan, 10:30 da yondi

    asyncio.run(run())


def test_late_configured_time_still_works(bot):
    bot.s = replace(bot.s, morning_brief_time=bot.s.digest_time)
    bot.clock = bot.clock.replace(hour=21)
    asyncio.run(bot.morning_tick())
    assert len(bot.user.sent) == 1


def test_failed_send_is_retried(bot):
    real, calls = bot.notify, []

    async def flaky(text, buttons=None):
        calls.append(text)
        if len(calls) == 1:
            raise ConnectionError
        await real(text, buttons)
    bot.notify = flaky

    async def run():
        with pytest.raises(ConnectionError):
            await bot.morning_tick()
        await bot.morning_tick()
        await bot.morning_tick()

    asyncio.run(run())
    assert len(calls) == 2 and len(bot.user.sent) == 1


def test_claude_picks_important_and_unknown_ids_are_ignored(bot):
    late = add(bot, "Ijara to'lovi", "2026-11-17")
    today = add(bot, "Smeta", "2026-11-19", "15:00", who=42)
    seen = {}

    async def advice(**kw):
        seen.update(kw)
        return {"important_ids": [999, today.id, today.id, late.id], "advice": "Smetani Alisherdan so'rang."}
    bot.claude.morning_advice = advice
    text = asyncio.run(bot.morning_text(bot.clock))
    assert "• 15:00 Smeta (Alisher)" in text
    assert "🔥 Muhim vazifalar\n\n• Smeta (Alisher)\n• Ijara to'lovi" in text
    assert "Smetani Alisherdan so'rang." in text and "Ijara" in seen["tasks"]


def test_overdue_comes_first_without_claude(bot):
    add(bot, "Muddatsiz")
    add(bot, "Keyingi hafta", "2026-11-26")
    add(bot, "Bugungi", "2026-11-19")
    add(bot, "Kechikkan", "2026-11-10")
    order = [t.description for t in morning.important_first(bot.store.open_tasks(), bot.clock)]
    assert order == ["Kechikkan", "Bugungi", "Muddatsiz", "Keyingi hafta"]


def test_works_without_weather_and_tasks(bot, monkeypatch):
    async def down(lat, lng):
        raise OSError
    monkeypatch.setattr(weather, "current", down)
    bot.s = replace(bot.s, morning_brief_name="Ismoil")
    text = asyncio.run(bot.morning_text(bot.clock))
    assert "Xayrli tong, Ismoil!" in text and "°C" not in text and "Muhim vazifa yo'q." in text


def test_command_shows_it_now(bot):
    assert asyncio.run(bot.handle_owner_command("/ertalab"))
    assert "Xayrli tong" in bot.user.sent[-1][1]
