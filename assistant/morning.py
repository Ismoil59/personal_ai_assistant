"""Har kuni ertalab egasiga boradigan xabar: ob-havo, bugungi reja, muhim vazifalar va tavsiya."""
from __future__ import annotations

import logging
from datetime import datetime, time

from . import formatting as fmt
from . import weather
from .db import Task
from .llm import ClaudeError
from .prayer import TASHKENT

log = logging.getLogger(__name__)

SENT_KEY = "morning_brief"  # oxirgi yuborilgan kun
LATEST = time(12, 0)  # bot o'chiq bo'lib, shundan keyin yonsa, ertalabki xabar yuborilmaydi
MAX_IMPORTANT = 3

QUOTES = (
    "Band bo'lishga emas, natijaga intiling.",
    "Katta ish kichik qadamdan boshlanadi.",
    "Eng qiyin ishni birinchi qiling, kunning qolgani yengil o'tadi.",
    "Bugun qilingan ish ertangi tashvishni kamaytiradi.",
    "Reja bo'lsa, vaqt ham topiladi.",
    "Tartib kuchni tejaydi.",
    "Mukammal bo'lishini kutmang, boshlang.",
    "Har kuni bir oz yaxshiroq bo'lish yetarli.",
    "Diqqatingiz qayerda bo'lsa, natija ham o'sha yerda.",
    "Muhim ishga vaqt ajratilmasa, uni shoshilinch ishlar egallaydi.",
    "Intizom kayfiyatga qarab ishlamaydi.",
    "Yo'q deya olish ham ishning bir qismi.",
    "Sabr bilan qilingan ish pishiq bo'ladi.",
    "Bitta tugagan ish o'nta boshlangan ishdan afzal.",
    "Xatodan qo'rqmang, undan o'rganmaslikdan qo'rqing.",
    "Yaxshi savol ishning yarmini hal qiladi.",
    "Ishonch va'da bilan emas, bajarilgan ish bilan qozoniladi.",
    "Kuningizni siz boshqaring, kun sizni boshqarmasin.",
    "Jamoa kuchi aniq topshiriqdan boshlanadi.",
    "Bugungi mehnat ertangi imkoniyatdir.",
    "Oddiy yechim ko'pincha eng yaxshisidir.",
    "Dam olish ham ishning davomi.",
    "Maqsad aniq bo'lsa, yo'l qisqaradi.",
    "Kichik g'alabalarni ham qadrlang.",
    "Vaqtida aytilgan gap ko'p muammoning oldini oladi.",
    "Tezlik emas, to'g'ri yo'nalish muhim.",
    "Odat natijani belgilaydi.",
    "O'lchanmagan ishni yaxshilash qiyin.",
    "Boshlagan ishingizni oxiriga yetkazing.",
    "Bugungi kun qaytmaydi, undan unumli foydalaning.",
    "Yaxshi kun yaxshi niyatdan boshlanadi.",
)


def important_first(tasks: list[Task], now: datetime) -> list[Task]:
    """Claude javob bermasa ishlatiladigan tartib: kechikkan, bugungi, muddatsiz, keyingi kunlar."""
    today = now.date().isoformat()

    def rank(t: Task) -> int:
        if fmt.is_overdue(t, now):
            return 0
        if t.due_date == today:
            return 1
        return 3 if t.due_date else 2
    return sorted(tasks, key=lambda t: (rank(t), t.due_date or "", t.due_time or "99:99", t.id))


class MorningMixin:
    async def morning_tick(self) -> None:
        now = datetime.now(self.s.tz)
        today = now.date().isoformat()
        latest = max(LATEST, self.s.morning_brief_time.replace(minute=59))
        if not self.s.morning_brief_time <= now.time() <= latest or self.store.get_value(SENT_KEY) == today:
            return
        text = await self.morning_text(now)
        await self.notify(text)  # yuborilmasa xato chiqadi va keyingi daqiqada qayta urinamiz
        self.store.set_value(SENT_KEY, today)

    async def show_morning(self) -> None:
        await self.notify(await self.morning_text(datetime.now(self.s.tz)))

    async def morning_text(self, now: datetime) -> str:
        try:
            sky = await weather.current(*TASHKENT)
        except Exception as e:  # noqa: BLE001 - ob-havosiz ham xabar ketaversin
            log.warning("Ob-havo olinmadi: %s", e)
            sky = None
        tasks = self.store.open_tasks(200)
        important, advice = await self._morning_advice(tasks, now)
        name = self.s.morning_brief_name or (self.owner_name.split() or [""])[0]
        return fmt.morning_brief(
            name=name, now=now, sky=sky, plan=self.store.tasks_on(now.date().isoformat()),
            important=important, advice=advice, quote=QUOTES[now.date().toordinal() % len(QUOTES)],
        )

    async def _morning_advice(self, tasks: list[Task], now: datetime) -> tuple[list[Task], str]:
        if not tasks:
            return [], "Ochiq vazifa yo'q. Bugungi eng muhim ishingizni menga yozib qo'ying."
        ordered = important_first(tasks, now)
        try:
            data = await self.claude.morning_advice(tasks=fmt.open_tasks_summary(ordered[:50]), now=now)
            by_id = {t.id: t for t in ordered}
            chosen = [by_id[i] for i in dict.fromkeys(data["important_ids"]) if i in by_id][:MAX_IMPORTANT]
            advice = data["advice"].strip()
            if chosen and advice:
                return chosen, advice
        except ClaudeError as e:
            log.warning("Ertalabki tavsiya olinmadi: %s", e)
        return (ordered[:MAX_IMPORTANT],
                f"Bugun \"{ordered[0].description}\"ni birinchi navbatda bajarish tavsiya etiladi.")
