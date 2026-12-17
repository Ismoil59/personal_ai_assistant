"""Egaga ovozli javob: "ovozli xabar qilib o'qib ber"."""
import asyncio

from assistant import formatting as fmt
from tests.test_memory_and_files import _cmd, _with_command
from tests.test_pipeline import make


class TTS:
    tts_enabled = True

    def __init__(self):
        self.spoken = []

    async def text_to_speech(self, text, language=None):
        self.spoken.append(text)
        return b"OggS"


def test_read_last_answer_aloud(tmp_path):
    a = make(tmp_path)
    a.voice = TTS()
    a.store.add_dialog("assistant", "Siz haqingizda bilganlarim. Ismingiz Ismoil, dasturchisiz.")
    a.store.add_dialog("assistant", "🎙 Tushundim: ovozli qilib o'qib ber")
    _with_command(a, _cmd(action="read_aloud"))
    asyncio.run(a.handle_command("Ovozli xabar qilib o'qib ber"))
    assert a.voice.spoken == ["Siz haqingizda bilganlarim. Ismingiz Ismoil, dasturchisiz."]
    assert ("me", "<voice>") in a.user.sent


def test_answer_with_voice_reply_flag_and_policy(tmp_path):
    a = make(tmp_path)
    a.voice = TTS()
    _with_command(a, _cmd(reply="✅ Ertaga **3 ta** vazifa bor.", voice_reply=True))
    asyncio.run(a.handle_command("ovozda ayt, ertaga nima bor"))
    assert a.voice.spoken == ["Ertaga 3 ta vazifa bor."]

    a.voice.spoken.clear()
    _with_command(a, _cmd(reply="Salom"))
    asyncio.run(a.handle_command("salom"))
    assert a.voice.spoken == []  # standart: faqat so'ralganda

    # Ovozli buyruq berilgan bo'lsa ham, so'ralmasa javob matn bo'ladi
    asyncio.run(a.handle_command("salom", from_voice=True))
    assert a.voice.spoken == []


def test_list_tasks_read_aloud_on_request(tmp_path):
    a = make(tmp_path)
    a.voice = TTS()
    _with_command(a, _cmd(action="list_tasks", list_scope="all", voice_reply=True))
    asyncio.run(a.handle_command("vazifalarni ovozli xabarda jo'nat"))
    assert len(a.voice.spoken) == 1 and a.voice.spoken[0]

    a.voice.spoken.clear()
    _with_command(a, _cmd(action="list_tasks", list_scope="all"))
    asyncio.run(a.handle_command("vazifalarni ko'rsat"))
    assert a.voice.spoken == []


def test_speech_chunks_split_long_text():
    text = "Bu gap. " * 800
    parts = fmt.speech_chunks(text, 2500)
    assert len(parts) > 1 and all(len(p) <= 2500 for p in parts)
