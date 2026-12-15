import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from assistant.context import ContextAgent
from assistant.db import Store
from tests.test_pipeline import FakeClaude, FakeUser, make


class Msg(SimpleNamespace):
    async def get_sender(self):
        return None

    async def download_media(self, file=None):
        return b"ogg"


def msg(i, text="", out=False, voice=False):
    return Msg(id=i, raw_text=text, out=out, voice=voice, photo=None,
               file=SimpleNamespace(duration=5, name=None) if voice else None,
               date=datetime(2030, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=i))


class ChatUser(FakeUser):
    def __init__(self, msgs):
        super().__init__()
        self.msgs, self.reads = msgs, []

    def iter_messages(self, peer, limit=None, min_id=0):
        found = [m for m in reversed(self.msgs) if m.id > min_id][:limit]
        self.reads.append(len(found))

        async def gen():
            for m in found:
                yield m
        return gen()


class Summarizer:
    def __init__(self):
        self.calls = []

    async def summarize_chat(self, *, previous, messages):
        self.calls.append((previous, messages))
        return f"xulosa-{len(self.calls)}"


class Stt:
    calls = 0

    async def speech_to_text(self, audio):
        self.calls += 1
        return "omborga boring"


def test_old_messages_are_summarized_once_and_recent_kept_verbatim(tmp_path):
    user = ChatUser([msg(i, f"xabar{i}") for i in range(1, 101)] + [msg(101, voice=True)])
    store, claude, voice = Store(tmp_path / "db"), Summarizer(), Stt()
    agent = ContextAgent(user, store, claude, voice, ZoneInfo("Asia/Tashkent"))

    async def run():
        first = await agent.get(42)
        assert "xulosa-1" in first and "xabar100" in first and "omborga boring" in first
        assert "xabar5\n" not in first and "xabar5\n" in claude.calls[0][1]
        user.msgs.append(msg(102, "yangi gap"))
        second = await agent.get(42)
        assert "xulosa-1" in second and "yangi gap" in second
        assert len(claude.calls) == 1 and voice.calls == 1  # qayta to'lanmaydi
        assert user.reads[1] == 31  # faqat xulosadan keyingi xabarlar

    asyncio.run(run())


def test_followup_gets_dialog_and_replaces_pending_draft(tmp_path):
    a = make(tmp_path)
    seen = []
    parse = a.claude.parse_command

    async def spy(*args, **kw):
        seen.append(kw)
        return FakeClaude.patch(await parse(*args), draft_id=len(seen) - 1)
    a.claude.parse_command = spy

    async def run():
        await a.handle_command("Alisherga hisobotni ayt")
        await a.handle_command("vaqtini 5 ga o'zgartir")
        assert ("owner", "Alisherga hisobotni ayt") in seen[1]["dialog"]
        assert "Hisobotni tayyorla" in seen[1]["pending"]
        assert [i for i, _ in a.store.pending_drafts()] == [2]  # eskisi o'zi ketib qolmaydi

    asyncio.run(run())


def test_changed_task_closes_old_one(tmp_path):
    a = make(tmp_path)

    async def run():
        await a.handle_command("...")
        await a._handle_quick_reply("ha")
        parse = a.claude.parse_command

        async def change(*args, **kw):
            return FakeClaude.patch(await parse(*args), replaces_task_id=1)
        a.claude.parse_command = change
        await a.handle_command("vaqtini o'zgartir")
        assert a.store.get_task(1).status == "open"  # yangisi yuborilmaguncha eskisi turadi
        await a._handle_quick_reply("ha")
        assert [t.id for t in a.store.open_tasks()] == [2]

    asyncio.run(run())
