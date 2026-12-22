"""ElevenLabs: matndan ovoz (TTS) va ovozdan matn (STT)."""
from __future__ import annotations

import asyncio
import logging
import re

import httpx

log = logging.getLogger(__name__)

API = "https://api.elevenlabs.io/v1"


class VoiceError(RuntimeError):
    pass


class ElevenLabs:
    def __init__(self, api_key: str, voice_id: str | None, tts_model: str, stt_model: str,
                 stt_language: str | None = None, stt_second_model: str | None = None):
        self.api_key = api_key
        self.voice_id = voice_id
        self.tts_model = tts_model
        self.stt_model = stt_model
        self.stt_language = stt_language
        self.stt_second_model = stt_second_model
        self._no_lang: set[str] = set()  # TTS modeli qabul qilmagan til kodlari
        self.http = httpx.AsyncClient(timeout=120, headers={"xi-api-key": api_key})

    @property
    def tts_enabled(self) -> bool:
        return bool(self.voice_id)

    async def text_to_speech(self, text: str, language: str | None = None) -> bytes:
        """Telegram ovozli xabari uchun OGG/Opus qaytaradi."""
        if not self.voice_id:
            raise VoiceError("ELEVENLABS_VOICE_ID ko'rsatilmagan")
        body: dict = {"text": text, "model_id": self.tts_model}
        lang = (language or "").split("-")[0].lower()
        if len(lang) == 2 and lang not in self._no_lang:
            body["language_code"] = lang
        r = await self.http.post(
            f"{API}/text-to-speech/{self.voice_id}",
            params={"output_format": "opus_48000_64"},
            json=body,
        )
        if r.status_code >= 400 and "language_code" in body:
            # Ba'zi modellar language_code ni qabul qilmaydi — usiz qayta urinamiz
            body.pop("language_code")
            r = await self.http.post(
                f"{API}/text-to-speech/{self.voice_id}",
                params={"output_format": "opus_48000_64"},
                json=body,
            )
            if r.status_code < 400:
                self._no_lang.add(lang)
        if r.status_code >= 400:
            raise VoiceError(f"ElevenLabs TTS xatosi {r.status_code}: {r.text[:200]}")
        return r.content

    async def transcribe_variants(self, audio: bytes, names: list[str] | None = None, context: str = "") -> list[str]:
        """Bir ovozni ikki modelda o'qiydi: xatolari har xil bo'lgani uchun solishtirish aniqroq.

        context ishlatilmaydi: ElevenLabs faqat so'zlar ro'yxatini qabul qiladi.
        """
        models = [self.stt_model]
        if self.stt_second_model and self.stt_second_model != self.stt_model:
            models.append(self.stt_second_model)
        results = await asyncio.gather(
            *(self.speech_to_text(audio, names=names, model=m) for m in models), return_exceptions=True
        )
        texts = [r for r in results if isinstance(r, str)]
        if not texts:
            raise results[0]
        for r in results:
            if isinstance(r, BaseException):
                log.warning("Qo'shimcha ovoz modeli ishlamadi: %s", r)
        return list(dict.fromkeys(t for t in texts if t))

    async def speech_to_text(self, audio: bytes, filename: str = "voice.ogg", names: list[str] | None = None,
                             model: str | None = None) -> str:
        model = model or self.stt_model
        # Til aniq berilsa va odam ismlari kalit so'z bo'lsa, tanib olish aniqroq bo'ladi
        data: dict = {"model_id": model, "tag_audio_events": "false"}
        if self.stt_language:
            data["language_code"] = self.stt_language
        if model != "scribe_v1":
            data["no_verbatim"] = "true"
            terms = [re.sub(r"[^\w' -]", "", n).strip() for n in names or []]
            terms = [n for n in dict.fromkeys(terms) if n and len(n) <= 50 and len(n.split()) <= 5]
            if terms:
                data["keyterms"] = terms[:90]  # 100 dan oshsa narx ko'payadi
        r = await self.http.post(
            f"{API}/speech-to-text",
            data=data,
            files={"file": (filename, audio, "audio/ogg")},
        )
        if r.status_code >= 400:
            raise VoiceError(f"ElevenLabs STT xatosi {r.status_code}: {r.text[:200]}")
        return (r.json().get("text") or "").strip()

    async def close(self) -> None:
        await self.http.aclose()
