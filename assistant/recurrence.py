"""Takrorlanish qoidalari: har kuni, har hafta (kunlari bilan), har oy."""
from __future__ import annotations

import calendar
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

WEEKDAYS = ("dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba", "yakshanba")


def is_valid(repeat: dict | None) -> bool:
    return bool(repeat) and repeat.get("freq") in {"daily", "weekly", "monthly"}


def normalize(repeat: dict, now: datetime) -> dict:
    """Aytilmagan hafta kuni yoki oy kuni bugungi kun deb olinadi."""
    days = sorted({d for d in repeat.get("weekdays") or [] if 1 <= d <= 7})
    month_day = repeat.get("month_day") or 0
    return {
        "freq": repeat["freq"],
        "weekdays": (days or [now.isoweekday()]) if repeat["freq"] == "weekly" else [],
        "month_day": (month_day if 1 <= month_day <= 31 else now.day) if repeat["freq"] == "monthly" else 0,
    }


def next_occurrence(repeat: dict, clock: str, after: datetime, tz: ZoneInfo) -> datetime:
    """`after` dan keyingi birinchi takrorlanish (mahalliy vaqtda)."""
    after = after.astimezone(tz)
    at = time(*(int(x) for x in clock.split(":")))
    day = after.date()
    for _ in range(400):
        if repeat["freq"] == "daily":
            match = True
        elif repeat["freq"] == "weekly":
            match = day.isoweekday() in repeat["weekdays"]
        else:  # 31-kun yo'q oyda oyning oxirgi kuni
            match = day.day == min(repeat["month_day"], calendar.monthrange(day.year, day.month)[1])
        moment = datetime.combine(day, at, tzinfo=tz)
        if match and moment > after:
            return moment
        day += timedelta(days=1)
    raise ValueError(f"Takrorlanish qoidasi noto'g'ri: {repeat}")


def describe(repeat: dict, clock: str) -> str:
    if repeat["freq"] == "daily":
        when = "Har kuni"
    elif repeat["freq"] == "weekly":
        when = "Har " + ", ".join(WEEKDAYS[d - 1] for d in repeat["weekdays"])
    else:
        when = f"Har oyning {repeat['month_day']}-kuni"
    return f"{when}, soat {clock}"
