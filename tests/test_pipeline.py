"""Vazifa topshirish oqimini soxta Telegram/Claude bilan tekshirish."""
import asyncio
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

from assistant.app import Assistant
from assistant.config import Settings
from assistant.db import Store
from assistant.directory import Candidate


class FakeUser:
    def __init__(self):
        self.sent = []

    async def send_message(self, peer, text, **kw):
        self.sent.append((peer, text))

    async def send_file(self, peer, f, **kw):
        self.sent.append((peer, "<voice>"))

    def iter_messages(self, peer, limit=30):
        async def gen():
            if False:
                yield None
        return gen()


BASE_INTENT = {"action": "assign_task", "recipient_query": "Alisher", "task": "Hisobotni tayyorla",
               "due_date": "2030-01-02", "due_time": "15:00", "list_scope": "", "task_id": 0,
               "file_query": "", "file_count": 0, "days": 0, "memory_fact": "", "reply": ""}


class FakeClaude:
    def __init__(self):
        self.intent = dict(BASE_INTENT)
        self.calls = []

    async def parse_command(self, text, now, summary, **kw):
        self.calls.append(("parse", text, kw))
        return dict(self.intent)

    async def compose_task_message(self, **kw):
        return {"language": "uz", "message": "Alisher, ertaga 15:00 gacha hisobotni tayyorlab bering."}

    async def summarize_file(self, **kw):
        self.calls.append(("file", kw))
        return "Shartnoma: 10 mln so'm, muddat 20-dekabr."

    async def summarize_overview(self, **kw):
        return "Umumiy: bitta shartnoma."

    async def update_profile(self, current, entries):
        return "- Alisher — omborchi"

    async def quality_check(self, **kw):
        return {"approved": True, "issues": [], "final_message": kw["message"]}


class FakeDirectory:
    async def search(self, q, limit=5):
        return [Candidate(42, "Alisher Karimov", "alisher", "user", True, 0.95)]

    async def refresh(self):
        pass


class FakeVoice:
    tts_enabled = False

    async def speech_to_text(self, data, name="voice.ogg"):
        return "ovoz matni"


def make(tmp_path: Path, policy="confirm") -> Assistant:
    s = Settings(
        api_id=1, api_hash="x", phone="+1", bot_token=None, anthropic_api_key="x",
        claude_model="claude-opus-5-5", claude_effort="medium", elevenlabs_api_key="x",
        elevenlabs_voice_id=None, elevenlabs_tts_model="eleven_v3", elevenlabs_stt_model="scribe_v1",
        tz=ZoneInfo("Asia/Tashkent"), morning_time=time(8), digest_time=time(21),
        remind_before_minutes=10, send_policy=policy, delivery_mode="text", remind_assignees=True,
        worker_tasks_command=True, default_language="uz", data_dir=tmp_path,
    )
    a = Assistant.__new__(Assistant)
    a.s, a.user, a.bot = s, FakeUser(), None
    a.store, a.claude, a.voice, a.directory = Store(tmp_path / "db"), FakeClaude(), FakeVoice(), FakeDirectory()
    a.stt = a.voice
    a.owner_id, a.owner_name = 1, "Sanjar"
    a.bot_username = None
    a._profile_lock = asyncio.Lock()
    return a


def test_confirm_flow(tmp_path):
    a = make(tmp_path)

    async def run():
        await a.handle_command("Alisherga ertaga soat 3 gacha hisobotni tayyorlashni ayt")
        # Hali hech narsa ishchiga yuborilmagan, faqat egaga qoralama
        assert all(peer == "me" for peer, _ in a.user.sent)
        assert await a._handle_quick_reply("ha")
        assert (42, "Alisher, ertaga 15:00 gacha hisobotni tayyorlab bering.") in a.user.sent
        task = a.store.last_tasks_for(42)[0]
        assert task.due_time == "15:00" and task.remind_at

    asyncio.run(run())


def test_auto_flow_and_cancel(tmp_path):
    a = make(tmp_path, policy="auto")
    asyncio.run(a.handle_command("..."))
    assert any(peer == 42 for peer, _ in a.user.sent)

    (tmp_path / "b").mkdir()
    b = make(tmp_path / "b")

    async def run():
        await b.handle_command("...")
        assert await b._handle_quick_reply("yo'q")
        assert not any(peer == 42 for peer, _ in b.user.sent)

    asyncio.run(run())
