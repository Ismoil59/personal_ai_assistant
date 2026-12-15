import asyncio
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from assistant.db import Store
from assistant.icloud import CalDav, CalendarAuthError, CalendarError, CalendarSync, event_ics

TZ = ZoneInfo("Asia/Tashkent")


class FakeICloud:
    """iCloud kabi: hisob bir serverda, kalendarlar pNN- serverida."""

    def __init__(self):
        self.calendars, self.events, self.writes, self.password_ok = {}, {}, 0, True

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if not self.password_ok:
            return httpx.Response(401)
        path, body = req.url.path, req.content.decode()

        def multi(inner, href=path):
            return httpx.Response(207, text=f'<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">{inner}</d:multistatus>')

        def prop(href, p):
            return f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{p}</d:prop></d:propstat></d:response>"
        if req.method == "PROPFIND" and path == "/":
            return multi(prop("/", "<d:current-user-principal><d:href>/1/principal/</d:href></d:current-user-principal>"))
        if req.method == "PROPFIND" and path == "/1/principal/":
            return multi(prop(path, "<c:calendar-home-set><d:href>https://p42-caldav.icloud.com:443/1/calendars/</d:href></c:calendar-home-set>"))
        assert req.url.host == "p42-caldav.icloud.com"
        if req.method == "PROPFIND":
            return multi("".join(prop(h, f"<d:displayname>{n}</d:displayname><d:resourcetype><d:collection/><c:calendar/></d:resourcetype>")
                                 for h, n in {"/1/calendars/home/": "Home", **self.calendars}.items()))
        if req.method == "MKCALENDAR":
            self.calendars[path] = re.search("<d:displayname>(.*?)<", body)[1]
            return httpx.Response(201)
        self.writes += 1
        if req.method == "PUT":
            self.events[path] = body
            return httpx.Response(201)
        return httpx.Response(204 if self.events.pop(path, None) else 404)


def make(tmp_path):
    server, store = FakeICloud(), Store(tmp_path / "db")
    dav = CalDav("a@b.c", "x", "Yordamchi", transport=httpx.MockTransport(server))
    return server, store, CalendarSync(dav, store, TZ, 10)


def add(store, desc="Bankka borish", days=1, time="10:00", who=None):
    day = (datetime.now(TZ) + timedelta(days=days)).strftime("%Y-%m-%d")
    return store.add_task(description=desc, assignee_id=who, assignee_name="Alisher", due_date=day, due_time=time, remind_at=None)


def test_task_lifecycle_in_calendar(tmp_path):
    server, store, sync = make(tmp_path)

    async def run():
        t = add(store)
        add(store, "Vaqtsiz", time=None)
        add(store, "O'tib ketgan", days=-1)
        await sync.sync()
        await sync.sync()
        assert len(server.calendars) == 1 and server.writes == 1  # takror yozilmaydi
        (ics,) = server.events.values()
        assert "SUMMARY:Bankka borish" in ics and "TRIGGER:-PT10M" in ics and "T050000Z" in ics
        store.set_status(t.id, "done")
        await sync.sync()
        (ics,) = server.events.values()
        assert "SUMMARY:✅ Bankka borish" in ics and "VALARM" not in ics
        store.set_status(t.id, "cancelled")
        await sync.sync()
        assert not server.events
        # qayta ishga tushganda mavjud kalendar topiladi
        again = CalDav("a@b.c", "x", "Yordamchi", transport=httpx.MockTransport(server))
        assert await again.connect() == sync.dav.url and len(server.calendars) == 1

    asyncio.run(run())


def test_long_and_special_text(tmp_path):
    _, store, _ = make(tmp_path)
    ics = event_ics(add(store, "Smeta, hisobot; \n" + "ўқ🗿" * 40, who=5), TZ, 10)
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))
    assert r"SUMMARY:Alisher: Smeta\, hisobot\; \n" in ics.replace("\r\n ", "")


def test_auth_error_and_foreign_host(tmp_path):
    server, store, sync = make(tmp_path)
    add(store)
    server.password_ok = False
    with pytest.raises(CalendarAuthError):
        asyncio.run(sync.sync())
    evil = CalDav("a@b.c", "x", "n", transport=httpx.MockTransport(
        lambda r: httpx.Response(302, headers={"location": "https://evil.example/"})))
    with pytest.raises(CalendarError, match="notanish"):
        asyncio.run(evil.connect())
