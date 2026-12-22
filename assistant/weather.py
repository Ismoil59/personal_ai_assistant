"""Hozirgi ob-havo (Open-Meteo, API kalit kerak emas)."""
from __future__ import annotations

from dataclasses import dataclass

import httpx

API = "https://api.open-meteo.com/v1/forecast"

# WMO ob-havo kodlari
_CODES: dict[int, tuple[str, str]] = {
    0: ("☀️", "Ochiq havo"),
    1: ("🌤", "Asosan ochiq"),
    2: ("⛅", "Qisman bulutli"),
    3: ("☁️", "Bulutli"),
    **dict.fromkeys((45, 48), ("🌫", "Tuman")),
    **dict.fromkeys((51, 53, 55), ("🌦", "Mayda yomg'ir")),
    **dict.fromkeys((56, 57, 66, 67), ("🌧", "Muzlaydigan yomg'ir")),
    61: ("🌧", "Yengil yomg'ir"),
    63: ("🌧", "Yomg'ir"),
    65: ("🌧", "Kuchli yomg'ir"),
    71: ("🌨", "Yengil qor"),
    73: ("🌨", "Qor"),
    75: ("🌨", "Kuchli qor"),
    77: ("🌨", "Qor donalari"),
    **dict.fromkeys((80, 81), ("🌧", "Jala")),
    82: ("🌧", "Kuchli jala"),
    **dict.fromkeys((85, 86), ("🌨", "Qor yog'ib o'tadi")),
    **dict.fromkeys((95, 97), ("⛈", "Momaqaldiroq")),
    **dict.fromkeys((96, 99), ("⛈", "Do'l va momaqaldiroq")),
}


@dataclass(frozen=True)
class Weather:
    temperature: int
    emoji: str
    text: str


def parse(data: dict) -> Weather:
    current = data["current"]
    emoji, text = _CODES.get(int(current["weather_code"]), ("🌡", ""))
    return Weather(round(current["temperature_2m"]), emoji, text)


async def current(lat: float, lng: float) -> Weather:
    async with httpx.AsyncClient(timeout=10) as http:
        resp = await http.get(API, params={
            "latitude": lat, "longitude": lng, "current": "temperature_2m,weather_code",
        })
        resp.raise_for_status()
        return parse(resp.json())
