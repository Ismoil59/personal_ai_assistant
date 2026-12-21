"""Vazifa topshirish oqimini soxta Telegram/Claude bilan tekshirish."""
import asyncio
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

from assistant.app import Assistant
from assistant.config import Settings
from assistant.context import ContextAgent
from assistant.db import Store
from assistant.directory import Candidate


class FakeUser:
    def __init__(self):
        self.sent = []

    async def send_message(self, peer, text, **kw):
        self.sent.append((peer, text))

    async def send_file(self, peer, f, **kw):
        self.sent.append((peer, "<voice>"))

    def iter_messages(self, peer, **kw):
        async def gen():
            if False:
                yield None
        return gen()


class FakeClaude:
    async def parse_command(self, text, now, summary, **kw):
        return {"understood": text, "learned": [], "commands": [{"action": "assign_task", "recipient_query": "Alisher", "task": "Hisobotni tayyorla",
                "due_date": "2030-01-02", "due_time": "15:00", "list_scope": "", "task_id": 0, "reply": ""}]}

    @staticmethod
    def patch(parsed, **changes):
        return {**parsed, "commands": [{**c, **changes} for c in parsed["commands"]]}

    async def compose_task_message(self, **kw):
        return {"language": "uz", "message": "Alisher, ertaga 15:00 gacha hisobotni tayyorlab bering."}

    async def quality_check(self, **kw):
        return {"approved": True, "issues": [], "final_message": kw["message"]}


class FakeDirectory:
    async def search(self, q, limit=5):
        return [Candidate(42, "Alisher Karimov", "alisher", "user", True, 0.95)]

    async def refresh(self):
        pass

    async def recent_names(self):
        return ["Alisher Karimov", "."]


class FakeVoice:
    tts_enabled = False

    async def speech_to_text(self, data, name="voice.ogg", **kw):
        return "ovoz matni"


def make(tmp_path: Path, policy="confirm") -> Assistant:
    s = Settings(
        api_id=1, api_hash="x", phone="+1", bot_token=None, anthropic_api_key="x",
        claude_model="claude-opus-5-5", claude_effort="medium", elevenlabs_api_key="x",
        elevenlabs_voice_id=None, elevenlabs_tts_model="eleven_v3", elevenlabs_stt_model="scribe_v1",
        tz=ZoneInfo("Asia/Tashkent"), morning_time=time(8), digest_time=time(21),
        remind_before_minutes=10, send_policy=policy, remind_assignees=True, human_typing=False,
        worker_tasks_command=True, default_language="uz", data_dir=tmp_path,
    )
    a = Assistant.__new__(Assistant)
    a.s, a.user, a.bot = s, FakeUser(), None
    a.store, a.claude, a.voice, a.directory = Store(tmp_path / "db"), FakeClaude(), FakeVoice(), FakeDirectory()
    a.stt = a.voice
    a.context = ContextAgent(a.user, a.store, a.claude, a.voice, s.tz)
    a.owner_id, a.owner_name = 1, "Sanjar"
    a.bot_username = None
    a._profile_lock = asyncio.Lock()
    a._init_autoreply()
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
    assert not any(peer == 42 for peer, _ in a.user.sent)  # avval faqat egasiga ko'rsatiladi
    assert "1 daqiqadan keyin" in a.user.sent[-1][1]
    _drafts_due(a, 0)
    asyncio.run(a.auto_send_tick())
    assert any(peer == 42 for peer, _ in a.user.sent)

    (tmp_path / "b").mkdir()
    b = make(tmp_path / "b", policy="auto")

    async def run():
        await b.handle_command("...")
        assert await b._handle_quick_reply("yo'q")
        _drafts_due(b, 0)
        await b.auto_send_tick()
        assert not any(peer == 42 for peer, _ in b.user.sent)

    asyncio.run(run())


def _drafts_due(a, minutes_ago):
    from datetime import datetime, timedelta, timezone
    for i, p in a.store.pending_drafts():
        p["auto_send_at"] = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
        a.store.update_draft(i, p)


def _to_worker(a):
    return [t for peer, t in a.user.sent if peer == 42]


def test_unanswered_draft_is_sent_once_after_timeout(tmp_path):
    a = make(tmp_path)

    async def run():
        await a.handle_command("...")
        await a.auto_send_tick()
        assert not _to_worker(a)  # vaqti kelmagan
        _drafts_due(a, 1)
        await a.auto_send_tick()
        await a.auto_send_tick()
        assert len(_to_worker(a)) == 1

    asyncio.run(run())


def test_stale_rejected_or_unapproved_drafts_are_not_auto_sent(tmp_path):
    async def run():
        for i, case in enumerate(("stale", "rejected", "qc")):
            (tmp_path / str(i)).mkdir()
            a = make(tmp_path / str(i))
            if case == "qc":
                async def bad(**kw):
                    return {"approved": False, "issues": ["x"], "final_message": kw["message"]}
                a.claude.quality_check = bad
            await a.handle_command("...")
            if case == "stale":
                _drafts_due(a, 60)
            elif case == "rejected":
                _drafts_due(a, 1)
                a._drop_rejected_draft("Yo'q, Abdullohga ayt")
            else:
                assert "auto_send_at" not in a.store.pending_drafts()[0][1]
            await a.auto_send_tick()
            assert not _to_worker(a), case

    asyncio.run(run())


def test_spoken_yes_with_punctuation(tmp_path):
    a = make(tmp_path)

    async def run():
        await a.handle_command("...")
        assert await a._handle_quick_reply("Ha.")
        assert len(_to_worker(a)) == 1

    asyncio.run(run())


def test_task_list_layout(tmp_path):
    from datetime import datetime
    from assistant import formatting as fmt
    s = Store(tmp_path / "db")
    for d, day, tm, who in (("Kechikkan", "2030-01-01", None, None), ("Bugungi", "2030-01-02", "19:00", None),
                            ("Ertangi", "2030-01-03", None, 42), ("Sanasiz", None, None, 42)):
        s.add_task(description=d, assignee_id=who, assignee_name="Alisher", due_date=day, due_time=tm, remind_at=None)
    text = fmt.task_list("Ochiq vazifalar", s.open_tasks(), datetime(2030, 1, 2, 12, 0))
    order = [text.index(x) for x in ("(4 ta)", "🔴", "Kechikkan", "📅 Bugun, 2-yanvar", "#2 Bugungi (soat 19:00)",
                                     "📅 Ertaga, 3-yanvar", "📂 Muddatsiz", "Sanasiz")]
    assert order == sorted(order)
    assert all(len(p) <= 4000 for p in fmt.split_message("a" * 9000 + "\n" + text))


class RealishVoice:
    tts_enabled = True

    async def text_to_speech(self, text, language=None):
        return b"ogg"


def test_messages_to_chats_are_always_text(tmp_path):
    async def run():
        # "ovozli yubor" desa ham, "matn qilib yubor" desa ham ishchiga faqat matn ketadi
        for i, reply in enumerate(["ha", "Matn qilib yubor.", "ha, matn ko'rinishida jo'nat"]):
            (tmp_path / str(i)).mkdir()
            a = make(tmp_path / str(i))
            a.voice = RealishVoice()
            await a.handle_command("...")
            assert await a._handle_quick_reply(reply), reply
            sent = _to_worker(a)
            assert len(sent) == 1 and sent != ["<voice>"], (reply, sent)
        # Yangi buyruq qoralamaga javob deb olinmasin
        await a.handle_command("...")
        assert not await a._handle_quick_reply("Sanjarga matn tayyorlashni ayt")

    asyncio.run(run())


def test_auto_sends_after_a_minute_without_confirmation_and_shows_copy(tmp_path):
    a = make(tmp_path, policy="auto")

    async def fix(**kw):
        return {"approved": False, "issues": ["imlo"], "final_message": "Tuzatilgan matn"}
    a.claude.quality_check = fix
    asyncio.run(a.handle_command("..."))
    assert "Bekor qilish" in a.user.sent[-1][1]
    _drafts_due(a, 0)
    asyncio.run(a.auto_send_tick())
    assert (42, "Tuzatilgan matn") in a.user.sent
    copy = [t for p, t in a.user.sent if p == "me"][-1]
    assert "Yuborildi" in copy and "Tuzatilgan matn" in copy


def test_start_clears_old_reply_keyboard(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from telethon.tl.types import ReplyKeyboardHide

    a = make(tmp_path)
    event = SimpleNamespace(raw_text="/start", reply=AsyncMock())
    asyncio.run(a._on_bot_message(event))
    markup = event.reply.call_args.kwargs["buttons"]
    assert isinstance(markup, ReplyKeyboardHide)
