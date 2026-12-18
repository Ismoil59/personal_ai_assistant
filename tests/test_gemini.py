"""Gemini STT: ikki modelda parallel o'qish."""
import asyncio

from assistant.gemini import GeminiSTT


class Resp:
    def __init__(self, code, text=""):
        self.status_code, self._text, self.text = code, text, text

    def json(self):
        return {"candidates": [{"content": {"parts": [{"text": self._text}]}}]}


def _stt(answers):
    stt = GeminiSTT("k")
    calls = []

    async def post(url, json):
        model = url.split("/models/")[1].split(":")[0]
        calls.append(model)
        return answers[model]
    stt.http.post = post
    return stt, calls


def test_two_models_give_two_variants_strong_first():
    stt, calls = _stt({"gemini-flash-lite-latest": Resp(200, "Alisherga smeta yubor"),
                       "gemini-3.5-flash": Resp(200, "Alisherga smetani yubor")})
    assert asyncio.run(stt.transcribe_variants(b"x")) == ["Alisherga smetani yubor", "Alisherga smeta yubor"]
    assert sorted(calls) == ["gemini-3.5-flash", "gemini-flash-lite-latest"]


def test_same_text_once_and_one_model_failing():
    stt, _ = _stt({"gemini-flash-lite-latest": Resp(200, "salom"), "gemini-3.5-flash": Resp(200, "salom")})
    assert asyncio.run(stt.transcribe_variants(b"x")) == ["salom"]
    stt, _ = _stt({"gemini-flash-lite-latest": Resp(200, "salom"), "gemini-3.5-flash": Resp(400, "bad")})
    assert asyncio.run(stt.transcribe_variants(b"x")) == ["salom"]
