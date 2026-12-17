"""Namoz vaqtlari va Ramazon eslatmalari."""
import asyncio
from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from assistant import prayer as pr
from tests.test_pipeline import make

TZ = ZoneInfo("Asia/Tashkent")
# namoz-vaqti.uz (O'zbekiston musulmonlari idorasi) jadvali: bomdod quyosh peshin asr shom xufton
REFERENCE = {
    date(2026, 3, 1): "05:40 06:58 12:35 16:30 18:17 19:32",
    date(2026, 6, 21): "03:04 04:50 12:25 17:40 20:04 21:46",
    date(2026, 9, 15): "04:43 06:03 12:18 16:43 18:37 19:52",
    date(2027, 1, 15): "06:23 07:47 12:32 15:37 17:22 18:42",
}


def _min(hm: str) -> int:
    return int(hm[:2]) * 60 + int(hm[3:])


@pytest.mark.parametrize("day", list(REFERENCE))
def test_times_match_official_table(day):
    t = pr.PrayerTimes(TZ).day(day)
    for key, ref in zip(("bomdod", "quyosh", "peshin", "asr", "shom", "xufton"), REFERENCE[day].split()):
        assert abs(_min(t[key].strftime("%H:%M")) - _min(ref)) <= 1, (day, key)


def test_ramadan_day():
    assert pr.ramadan_day(date(2026, 3, 1)) > 0
    assert pr.ramadan_day(date(2026, 12, 17)) == 0
    assert pr.ramadan_day(date(2026, 2, 19), start=date(2026, 2, 19)) == 1
    assert pr.ramadan_day(date(2026, 3, 21), start=date(2026, 2, 19)) == 0
    assert pr.ramadan_start(date(2026, 12, 17)) == date(2027, 2, 8)


def _assistant(tmp_path, **kw):
    a = make(tmp_path)
    a.s = replace(a.s, **kw)
    a.prayer = pr.PrayerTimes(a.s.tz)
    return a


def test_events_outside_and_inside_ramadan(tmp_path):
    a = _assistant(tmp_path)
    normal = [text for _, text in a.prayer_events(date(2026, 12, 17))]
    assert len(normal) == 5 and not any("🌙" in x for x in normal)

    a = _assistant(tmp_path, ramadan_start=date(2027, 2, 9))
    eve = [text for _, text in a.prayer_events(date(2027, 2, 8))]
    assert any("Ertaga Ramazon" in x for x in eve)
    fast = a.prayer_events(date(2027, 2, 10))
    texts = [x for _, x in fast]
    assert not any("Shom" in x for x in texts)
    assert any("Saharlik" in x and "Ramazonning 2-kuni" in x for x in texts)
    assert any("Iftorlik vaqti" in x for x in texts)
    sahar = next(at for at, x in fast if "Saharlik" in x)
    bomdod = next(at for at, x in fast if "Bomdod" in x)
    assert bomdod - sahar == timedelta(minutes=30)


def test_tick_sends_each_reminder_once(tmp_path, monkeypatch):
    a = _assistant(tmp_path)
    peshin = a.prayer.day(date(2026, 12, 17))["peshin"]
    clock = {"now": peshin - timedelta(minutes=1)}

    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"].astimezone(tz) if tz else clock["now"]

    monkeypatch.setattr("assistant.app.datetime", FakeDT)
    asyncio.run(a.prayer_tick())
    assert not any("Peshin" in t for _, t in a.user.sent)
    clock["now"] = peshin + timedelta(seconds=20)
    asyncio.run(a.prayer_tick())
    asyncio.run(a.prayer_tick())
    assert sum("Peshin vaqti kirdi" in str(t) for _, t in a.user.sent) == 1


def test_show_prayer_times(tmp_path):
    a = _assistant(tmp_path)
    asyncio.run(a.show_prayer_times("today"))
    text = a.user.sent[-1][1]
    assert "Namoz vaqtlari" in text and "Bomdod" in text and "Keyingi Ramazon" in text
