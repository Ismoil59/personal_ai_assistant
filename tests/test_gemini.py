"""Gemini: ovozni ikki model eshitadi, ishlamasa zaxiraga o'tadi."""
import asyncio
import dataclasses

import pytest

from assistant.gemini import GeminiSTT
from assistant.voice import VoiceError
from tests.test_pipeline import make

LISTEN, TRANSCRIBE, LITE, FALLBACK = "gemini-helium", "gemini-transcribe-1", "gemini-flash-lite-latest", "gemini-3.8-flash"


class Resp:
    def __init__(self, code, text=""):
        self.status_code, self._text, self.text = code, text, text

    def json(self):
        return {"candidates": [{"content": {"parts": [{"text": self._text}]}}]}


def _stt(answers):
    stt = GeminiSTT("k")
    calls = {}

    async def post(url, json):
        model = url.split("/models/")[1].split(":")[0]
        calls[model] = json
        return answers[model]
    stt.http.post = post
    return stt, calls


def test_context_goes_only_to_listener_and_it_comes_first():
    stt, calls = _stt({LISTEN: Resp(200, "Alisherga smetani yubor"), TRANSCRIBE: Resp(200, "Alisherga smeta yubor")})
    got = asyncio.run(stt.transcribe_variants(b"x", names=["Alisher"], context="Egasi: smeta qani"))
    assert got == ["Alisherga smetani yubor", "Alisherga smeta yubor"]
    assert set(calls) == {LISTEN, TRANSCRIBE}
    assert "smeta qani" in calls[LISTEN]["contents"][0]["parts"][1]["text"]
    assert "temperature" not in calls[LISTEN]["generationConfig"]
    assert len(calls[TRANSCRIBE]["contents"][0]["parts"]) == 1
    config = calls[TRANSCRIBE]["generationConfig"]["audioTranscriptionConfig"]
    assert config == {"languageCodes": ["uz-UZ", "ru-RU"], "customVocabulary": ["Alisher"]}


def test_same_text_once():
    stt, _ = _stt({LISTEN: Resp(200, "salom"), TRANSCRIBE: Resp(200, "salom")})
    assert asyncio.run(stt.transcribe_variants(b"x")) == ["salom"]


def test_new_models_refused_uses_old_pair():
    stt, calls = _stt({LISTEN: Resp(400, "bad"), TRANSCRIBE: Resp(404, "no"),
                       LITE: Resp(200, "bir"), FALLBACK: Resp(200, "ikki")})
    assert asyncio.run(stt.transcribe_variants(b"x")) == ["bir", "ikki"]
    assert calls[LITE]["generationConfig"] == {"temperature": 0}


def test_silence_is_empty_and_total_failure_is_error():
    stt, _ = _stt({m: Resp(200, "") for m in (LISTEN, TRANSCRIBE, LITE, FALLBACK)})
    assert asyncio.run(stt.transcribe_variants(b"x")) == []
    stt, _ = _stt({m: Resp(403, "denied") for m in (LISTEN, TRANSCRIBE, LITE, FALLBACK)})
    with pytest.raises(VoiceError, match="denied"):
        asyncio.run(stt.transcribe_variants(b"x"))


def test_chat_voice_moves_on_when_answer_is_blank():
    stt, _ = _stt({TRANSCRIBE: Resp(200, ""), LITE: Resp(200, "salom")})
    assert asyncio.run(stt.speech_to_text(b"x")) == "salom"


def test_listening_context_has_recent_dialog_and_learned_words(tmp_path):
    a = make(tmp_path)
    a.store.add_dialog("owner", "Nodiraga review haqida yoz")
    a.store.learn_word("gref", "review")
    context = a._listening_context()
    assert "Egasi: Nodiraga review haqida yoz" in context and "gref -> review" in context
    a.s = dataclasses.replace(a.s, share_chat_names=False)
    assert a._listening_context() == ""


def test_voice_message_passes_context_to_the_listener(tmp_path):
    a = make(tmp_path)
    a.store.add_dialog("owner", "smeta qani")
    a.s = dataclasses.replace(a.s, share_chat_names=True)
    seen = {}

    async def variants(audio, names=None, context=""):
        seen["context"] = context
        return ["salom"]

    async def names():
        return ["Alisher"]

    class Msg:
        voice, audio = True, None

        async def download_media(self, file):
            return b"x"

    a.stt = type("Stt", (), {"transcribe_variants": staticmethod(variants)})()
    a._known_names = names
    assert asyncio.run(a._message_variants(Msg())) == ["salom"]
    assert "smeta qani" in seen["context"]
