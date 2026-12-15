import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from assistant.directory import Candidate, Directory
from assistant.voice import ElevenLabs, VoiceError
from tests.test_pipeline import _to_worker, make


def cmd(action, **kw):
    return {"action": action, "recipient_query": "Alisher", "task": "Nima gap?", "due_date": "", "due_time": "",
            "send_date": "", "send_time": "", "draft_id": 0, "replaces_task_id": 0, "list_scope": "", "task_id": 0,
            "reply": "", "delivery": "", **kw}


def script(a, *rounds, learned=()):
    it = iter(rounds)

    async def parse(text, *args, **kw):
        return {"understood": text, "learned": list(learned), "commands": next(it)}
    a.claude.parse_command = parse


def test_several_commands_in_one_message(tmp_path):
    a = make(tmp_path)
    script(a, [cmd("send_message"), cmd("personal_task", task="Bankka borish"), cmd("assign_task", task="Hisobot")])

    async def run():
        await a.handle_command("...")
        assert len(a.store.pending_drafts()) == 2
        assert await a._handle_quick_reply("ha")  # bitta "ha" ikkala xabarga tegishli
        assert len(_to_worker(a)) == 2
        # oddiy xabar vazifalar ro'yxatiga tushmaydi
        assert sorted(t.description for t in a.store.open_tasks()) == ["Bankka borish", "Hisobot"]

    asyncio.run(run())


def test_no_cancels_whole_batch(tmp_path):
    a = make(tmp_path)
    script(a, [cmd("send_message"), cmd("assign_task")])

    async def run():
        await a.handle_command("...")
        await a._handle_quick_reply("yo'q")
        assert not a.store.pending_drafts() and not _to_worker(a)

    asyncio.run(run())


@pytest.mark.parametrize("confirm", [True, False])
def test_message_is_sent_at_requested_time(tmp_path, confirm):
    a = make(tmp_path)
    day = (datetime.now(a.s.tz) + timedelta(days=1)).strftime("%Y-%m-%d")
    script(a, [cmd("send_message", send_date=day, send_time="12:00")])

    async def run():
        await a.handle_command("...")
        if confirm:
            await a._handle_quick_reply("ha")
        status = "scheduled" if confirm else "pending"
        await a.auto_send_tick()
        assert not _to_worker(a)
        (i, p), = a.store.pending_drafts(status)
        assert datetime.fromisoformat(p["auto_send_at"]).astimezone(a.s.tz).strftime("%Y-%m-%d %H:%M") == f"{day} 12:00"
        past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        a.store.update_draft(i, {**p, "send_at": past, "auto_send_at": past})
        await a.auto_send_tick()
        await a.auto_send_tick()
        assert len(_to_worker(a)) == 1

    asyncio.run(run())


def test_scheduled_message_can_be_cancelled(tmp_path):
    a = make(tmp_path)
    day = (datetime.now(a.s.tz) + timedelta(days=1)).strftime("%Y-%m-%d")
    script(a, [cmd("send_message", send_date=day, send_time="12:00")], [cmd("cancel_draft", draft_id=1)])

    async def run():
        await a.handle_command("...")
        await a._handle_quick_reply("ha")
        assert "Xabar 1 (rejalashtirilgan" in a._pending_text()
        await a.handle_command("ertangi xabarni yuborma")
        assert not a.store.pending_drafts("scheduled")

    asyncio.run(run())


def test_corrections_are_remembered(tmp_path):
    a = make(tmp_path)
    script(a, [cmd("question", reply="ok")], learned=[{"heard": "Gref", "meant": "review"}])
    asyncio.run(a.handle_command("gref emas, review dedim"))
    assert a.store.vocabulary() == [("gref", "review")]


def test_group_named_with_symbol_is_found():
    d = Directory(None)
    d._cache = [Candidate(1, ".", None, "group", False), Candidate(2, "Alisher", None, "user", True)]
    found = asyncio.run(d.search("."))
    assert [c.peer_id for c in found] == [1] and Directory.is_confident(found)


def test_second_voice_model_failure_is_tolerated():
    v = ElevenLabs("x", None, "", "a", None, "b")

    async def stt(audio, names=None, model=None):
        if model == "b":
            raise VoiceError("x")
        return "salom"
    v.speech_to_text = stt
    assert asyncio.run(v.transcribe_variants(b"")) == ["salom"]
