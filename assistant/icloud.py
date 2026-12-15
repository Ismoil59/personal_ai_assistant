"""iCloud kalendari (CalDAV): vaqti bor vazifalar iPhone kalendarida ko'rinadi."""
from __future__ import annotations

import hashlib
import logging
import re
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlsplit
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import httpx

from .db import Store, Task

log = logging.getLogger(__name__)

ICLOUD = "https://caldav.icloud.com/"
D, C = "{DAV:}", "{urn:ietf:params:xml:ns:caldav}"
APP_PASSWORD = re.compile(r"[a-z]{4}-[a-z]{4}-[a-z]{4}-[a-z]{4}")
EVENT_MINUTES = 30


class CalendarError(RuntimeError):
    pass


class CalendarAuthError(CalendarError):
    pass


def _text(value: str) -> str:
    return (value.replace("\\", r"\\").replace(";", r"\;").replace(",", r"\,")
            .replace("\r", "").replace("\n", r"\n"))


def _fold(line: str) -> str:
    """RFC 5545: qator 75 baytdan oshmasin, harf o'rtasidan bo'linmasin."""
    out, cur = [], ""
    for ch in line:
        if len((cur + ch).encode()) > 73:
            out.append(cur)
            cur = ""
        cur += ch
    return "\r\n ".join(out + [cur])


def event_uid(task: Task) -> str:
    # Baza qayta yaratilsa ham eski vazifaning hodisasi ustiga yozilmasin
    return "yordamchi-" + hashlib.sha256(f"{task.id}|{task.created_at}".encode()).hexdigest()[:32]


def event_ics(task: Task, tz: ZoneInfo, alert_minutes: int) -> str:
    start = datetime.strptime(f"{task.due_date} {task.due_time}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    start = start.astimezone(timezone.utc)
    fmt = "%Y%m%dT%H%M%SZ"
    title = task.description if task.is_personal else f"{task.assignee_name}: {task.description}"
    done = task.status == "done"
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//personal-ai-assistant//UZ", "BEGIN:VEVENT",
        f"UID:{event_uid(task)}",
        f"DTSTAMP:{datetime.now(timezone.utc).strftime(fmt)}",
        f"DTSTART:{start.strftime(fmt)}",
        f"DTEND:{(start + timedelta(minutes=EVENT_MINUTES)).strftime(fmt)}",
        "SUMMARY:" + _text(("✅ " if done else "") + title),
        "DESCRIPTION:" + _text(f"Vazifa #{task.id} (Telegram yordamchi)"),
    ]
    if not done:
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:" + _text(title),
                  f"TRIGGER:-PT{alert_minutes}M", "END:VALARM"]
    lines += ["END:VEVENT", "END:VCALENDAR", ""]
    return "\r\n".join(_fold(x) for x in lines)


class CalDav:
    def __init__(self, email: str, password: str, name: str, base: str = ICLOUD, transport=None):
        self.base, self.name = base, name
        self.url: str | None = None
        self.http = httpx.AsyncClient(auth=(email, password), timeout=30, transport=transport)

    async def close(self) -> None:
        await self.http.aclose()

    def _trusted(self, url: str) -> bool:
        """Parol faqat o'sha xizmatning o'z serverlariga yuborilsin."""
        a, b = urlsplit(self.base), urlsplit(url)
        if a.hostname and a.hostname.endswith(".icloud.com"):
            return b.scheme == "https" and (b.hostname or "").endswith(".icloud.com")
        return (a.scheme, a.netloc) == (b.scheme, b.netloc)

    async def _request(self, method: str, url: str, body: str | None = None, ok=(200, 201, 204, 207), **headers):
        for _ in range(4):
            if not self._trusted(url):
                raise CalendarError("Kalendar serveri notanish manzilga yo'naltirdi")
            try:
                r = await self.http.request(method, url, content=body.encode() if body else None, headers=headers)
            except httpx.HTTPError as e:
                raise CalendarError(f"iCloud kalendariga ulanib bo'lmadi ({type(e).__name__})") from e
            if r.status_code in {301, 302, 307, 308} and r.headers.get("location"):
                url = urljoin(url, r.headers["location"])
                continue
            break
        if r.status_code == 401:
            raise CalendarAuthError("iCloud email yoki app-specific password noto'g'ri")
        if r.status_code not in ok:
            raise CalendarError(f"iCloud kalendar xatosi: {method} {r.status_code}")
        return r, url

    async def _propfind(self, url: str, props: str, depth: str = "0"):
        body = (f'<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:" '
                f'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>{props}</d:prop></d:propfind>')
        r, url = await self._request("PROPFIND", url, body, Depth=depth, **{"Content-Type": "application/xml; charset=utf-8"})
        try:
            return ET.fromstring(r.content), url
        except ET.ParseError as e:
            raise CalendarError("iCloud javobini o'qib bo'lmadi") from e

    async def _find(self, home: str) -> str | None:
        tree, url = await self._propfind(home, "<d:displayname/><d:resourcetype/>", "1")
        for item in tree.iter(f"{D}response"):
            if item.find(f".//{D}resourcetype/{C}calendar") is None:
                continue
            if (item.findtext(f".//{D}displayname") or "").strip() == self.name:
                return urljoin(url, item.findtext(f"{D}href").strip()).rstrip("/") + "/"
        return None

    async def connect(self) -> str:
        """Alohida kalendarni topadi, bo'lmasa yaratadi."""
        if self.url:
            return self.url
        tree, url = await self._propfind(self.base, "<d:current-user-principal/>")
        href = tree.findtext(f".//{D}current-user-principal/{D}href")
        if not href:
            raise CalendarError("iCloud hisobi topilmadi")
        tree, url = await self._propfind(urljoin(url, href.strip()), "<c:calendar-home-set/>")
        href = tree.findtext(f".//{C}calendar-home-set/{D}href")
        if not href:
            raise CalendarError("iCloud kalendarlari topilmadi. iPhone'da iCloud > Calendars yoqilganini tekshiring")
        home = urljoin(url, href.strip()).rstrip("/") + "/"
        found = await self._find(home)
        if not found:
            new = urljoin(home, f"{uuid.uuid4()}/")
            await self._request("MKCALENDAR", new, (
                '<?xml version="1.0" encoding="utf-8"?><c:mkcalendar xmlns:d="DAV:" '
                'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:set><d:prop>'
                f"<d:displayname>{escape(self.name)}</d:displayname>"
                '<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>'
                "</d:prop></d:set></c:mkcalendar>"), **{"Content-Type": "application/xml; charset=utf-8"})
            found = new
        self.url = found
        return found

    async def put(self, uid: str, ics: str) -> None:
        await self._request("PUT", f"{await self.connect()}{uid}.ics", ics, **{"Content-Type": "text/calendar; charset=utf-8"})

    async def delete(self, uid: str) -> None:
        await self._request("DELETE", f"{await self.connect()}{uid}.ics", ok=(200, 204, 404))


class CalendarSync:
    """Bazadagi vazifalarni kalendar bilan tenglashtiradi. Internet uzilsa, keyingi safar davom etadi."""

    def __init__(self, dav: CalDav, store: Store, tz: ZoneInfo, alert_minutes: int):
        self.dav, self.store, self.tz, self.alert = dav, store, tz, alert_minutes
        self.disabled = False

    def _signature(self, t: Task) -> str:
        if t.status == "cancelled":
            return "deleted"
        return "|".join((t.status, t.due_date, t.due_time, t.assignee_name if t.assignee_id else "",
                         t.description, str(self.alert)))

    async def sync(self) -> None:
        if self.disabled:
            return
        now = datetime.now(self.tz).strftime("%Y-%m-%d %H:%M")
        for task, synced in self.store.calendar_tasks():
            want = self._signature(task)
            if synced == want:
                continue
            if synced is None and (task.status != "open" or f"{task.due_date} {task.due_time}" < now):
                continue  # kalendarda bo'lmagan eski yoki yopilgan vazifa
            if want == "deleted":
                await self.dav.delete(event_uid(task))
            else:
                await self.dav.put(event_uid(task), event_ics(task, self.tz, self.alert))
            self.store.set_calendar_state(task.id, want)
