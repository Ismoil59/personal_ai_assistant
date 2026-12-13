"""ElevenLabs: matndan ovoz (TTS) va ovozdan matn (STT)."""
from __future__ import annotations

import httpx

API = "https://api.elevenlabs.io/v1"


class VoiceError(RuntimeError):
    pass


class ElevenLabs:
    def __init__(self, api_key: str, voice_id: str | None, tts_model: str, stt_model: str):
        self.api_key = api_key
        self.voice_id = voice_id
        self.tts_model = tts_model
        self.stt_model = stt_model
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
        if lang and len(lang) == 2:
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
        if r.status_code >= 400:
            raise VoiceError(f"ElevenLabs TTS xatosi {r.status_code}: {r.text[:200]}")
        return r.content

    async def speech_to_text(self, audio: bytes, filename: str = "voice.ogg") -> str:
        r = await self.http.post(
            f"{API}/speech-to-text",
            data={"model_id": self.stt_model},
            files={"file": (filename, audio, "audio/ogg")},
        )
        if r.status_code >= 400:
            raise VoiceError(f"ElevenLabs STT xatosi {r.status_code}: {r.text[:200]}")
        return (r.json().get("text") or "").strip()

    async def close(self) -> None:
        await self.http.aclose()
