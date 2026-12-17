"""Namoz vaqtlari (Toshkent) va Ramazon kunlari.

Vaqtlar internetsiz, quyosh holatidan hisoblanadi. Parametrlar O'zbekiston musulmonlari idorasi
jadvaliga moslangan (namoz-vaqti.uz bilan 2026-2027 yillar bo'yicha solishtirilgan, farq 1 daqiqagacha):
bomdod va xufton 15.5°, asr Hanafiy (soya 2 baravar), shom quyosh botgandan 3.5 daqiqa keyin.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from hijridate import Gregorian, Hijri

TASHKENT = (41.2995, 69.2401)
NAMES = {
    "bomdod": "Bomdod",
    "quyosh": "Quyosh chiqishi",
    "peshin": "Peshin",
    "asr": "Asr",
    "shom": "Shom",
    "xufton": "Xufton",
}
PRAYERS = ("bomdod", "peshin", "asr", "shom", "xufton")


def _sun(jd: float) -> tuple[float, float]:
    """Quyosh og'ishi (radian) va vaqt tenglamasi (soat)."""
    d = jd - 2451545.0
    g = math.radians((357.529 + 0.98560028 * d) % 360)
    q = (280.459 + 0.98564736 * d) % 360
    lon = math.radians((q + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g)) % 360)
    e = math.radians(23.439 - 0.00000036 * d)
    ra = math.degrees(math.atan2(math.cos(e) * math.sin(lon), math.cos(lon))) / 15
    decl = math.asin(math.sin(e) * math.sin(lon))
    eqt = (q / 15 - ra % 24 + 12) % 24 - 12
    return decl, eqt


@dataclass
class PrayerTimes:
    tz: ZoneInfo
    lat: float = TASHKENT[0]
    lng: float = TASHKENT[1]
    fajr_angle: float = 15.5
    isha_angle: float = 15.5
    maghrib_delay: float = 3.5  # daqiqa

    def day(self, d: date) -> dict[str, datetime]:
        midnight = datetime(d.year, d.month, d.day, tzinfo=self.tz)
        offset = midnight.utcoffset().total_seconds() / 3600
        decl, eqt = _sun(d.toordinal() + 1721424.5 - self.lng / 360 + 0.5)
        noon = 12 + offset - self.lng / 15 - eqt
        lat = math.radians(self.lat)

        def hours(altitude_rad: float) -> float:
            cos_h = (-math.sin(altitude_rad) - math.sin(lat) * math.sin(decl)) / (math.cos(lat) * math.cos(decl))
            return math.degrees(math.acos(max(-1.0, min(1.0, cos_h)))) / 15

        horizon = math.radians(0.833)
        asr_alt = -math.atan(1 / (2 + math.tan(abs(lat - decl))))  # Hanafiy
        raw = {
            "bomdod": noon - hours(math.radians(self.fajr_angle)),
            "quyosh": noon - hours(horizon),
            "peshin": noon,
            "asr": noon + hours(asr_alt),
            "shom": noon + hours(horizon) + self.maghrib_delay / 60,
            "xufton": noon + hours(math.radians(self.isha_angle)),
        }
        return {k: midnight + timedelta(minutes=round(h * 60)) for k, h in raw.items()}


def ramadan_day(d: date, start: date | None = None) -> int:
    """Ramazonning nechanchi kuni (1..30), Ramazon bo'lmasa 0.

    start berilsa (RAMADAN_START), o'sha sanadan 30 kun. Aks holda Ummul-Quro taqvimi bo'yicha:
    O'zbekistonda boshlanish bir kun farq qilishi mumkin.
    """
    if start:
        n = (d - start).days + 1
        return n if 1 <= n <= 30 else 0
    h = Gregorian(d.year, d.month, d.day).to_hijri()
    return h.day if h.month == 9 else 0


def ramadan_start(year_of: date) -> date:
    """Shu yoki keyingi Ramazonning taxminiy boshlanish sanasi."""
    h = Gregorian(year_of.year, year_of.month, year_of.day).to_hijri()
    y = h.year if h.month <= 9 else h.year + 1
    return Hijri(y, 9, 1).to_gregorian()
