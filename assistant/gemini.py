"""Google Gemini orqali ovozni matnga o'girish (STT)."""
from __future__ import annotations

import asyncio
import base64

import httpx

from .voice import VoiceError

API = "https://generativelanguage.googleapis.com/v1beta"

TRANSCRIBE_PROMPT = (
    "Bu audio yozuvni so'zma-so'z matnga o'gir. Qaysi tilda gapirilgan bo'lsa, o'sha tilda va "
    "o'sha yozuvda yoz (o'zbekcha bo'lsa lotin yozuvida, ruscha bo'lsa kirillda). "
    "Odatda gapiruvchi o'zbek tadbirkori: u yordamchisiga vazifa beradi, xodimlar ismini, vaqt va sanalarni aytadi. "
    "O'zbekcha gap orasidagi ruscha so'zlarni (смета, отчёт, договор) o'zbekcha lotin yozuvida eshitilganidek yoz "
    "(smeta, otchyot, dogovor). Shevadagi so'zlarni adabiy shaklga keltirma, lekin aniq eshitilmagan so'zni "
    "o'ylab topma. Raqam, vaqt va sanalarni raqam bilan yoz (soat 15:30, 3-yanvar). "
    "Hech qanday izoh, sarlavha yoki tarjima qo'shma — faqat aytilgan matnni qaytar. "
    "Vaqt belgilarini yozma. Audioda nutq bo'lmasa yoki tushunarsiz bo'lsa, bo'sh javob qaytar."
)

_MIME = {".ogg": "audio/ogg", ".oga": "audio/ogg", ".mp3": "audio/mp3", ".wav": "audio/wav",
         ".m4a": "audio/aac", ".aac": "audio/aac", ".flac": "audio/flac", ".opus": "audio/ogg"}


class GeminiSTT:
    def __init__(self, api_key: str, model: str = "gemini-flash-lite-latest", fallback_model: str = "gemini-3.5-flash"):
        self.models = [m for m in dict.fromkeys([model, fallback_model]) if m]
        self.http = httpx.AsyncClient(timeout=45, headers={"x-goog-api-key": api_key})

    async def transcribe_variants(self, audio: bytes, names: list[str] | None = None) -> list[str]:
        """Ikki modelda parallel o'qiydi: farq bo'lsa, Claude ikkalasini solishtirib to'g'risini tanlaydi."""
        if len(self.models) < 2:
            text = await self.speech_to_text(audio, names=names)
            return [text] if text else []
        results = await asyncio.gather(
            *(self.speech_to_text(audio, names=names, models=[m]) for m in self.models), return_exceptions=True
        )
        texts = [r for r in results if isinstance(r, str) and r]
        if not texts:
            # Ikkalasi ham ishlamasa, odatdagi qayta urinish va zaxira bilan bir marta
            text = await self.speech_to_text(audio, names=names)
            return [text] if text else []
        # Kuchliroq model (oxirgisi) birinchi bo'lsin
        texts.reverse()
        return list(dict.fromkeys(texts))

    async def speech_to_text(self, audio: bytes, filename: str = "voice.ogg", names: list[str] | None = None,
                             models: list[str] | None = None, **_: object) -> str:
        ext = filename[filename.rfind("."):].lower() if "." in filename else ".ogg"
        prompt = TRANSCRIBE_PROMPT
        if names:
            # Ismlarni to'g'ri yozishi uchun tanish odamlar va guruhlar ro'yxati
            prompt += "\nGapda shu ismlar uchrashi mumkin, ularni aynan shunday yoz: " + ", ".join(names[:60])
        body = {
            "contents": [{
                "parts": [
                    {"inline_data": {"mime_type": _MIME.get(ext, "audio/ogg"), "data": base64.b64encode(audio).decode()}},
                    {"text": prompt},
                ]
            }],
            "generationConfig": {"temperature": 0},
        }
        r = None
        last_error = ""
        # Band bo'lsa (429/503) yoki javob kechiksa, qayta urinamiz, keyin zaxira modelga o'tamiz
        for model in models or self.models:
            for attempt in range(2):
                try:
                    r = await self.http.post(f"{API}/models/{model}:generateContent", json=body)
                except httpx.HTTPError as e:
                    r, last_error = None, f"{model}: {type(e).__name__}"
                    break
                if r.status_code not in (429, 500, 503):
                    break
                last_error = f"{model}: {r.status_code}"
                await asyncio.sleep(2 * (attempt + 1))
            if r is not None and r.status_code < 400:
                break
            if r is not None and r.status_code not in (404, 429, 500, 503):
                break
        if r is None or r.status_code >= 400:
            detail = r.text[:200] if r is not None else last_error
            raise VoiceError(f"Gemini STT xatosi: {detail}")
        data = r.json()
        try:
            parts = data["candidates"][0]["content"].get("parts", [])
        except (KeyError, IndexError):
            return ""
        return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()

    async def close(self) -> None:
        await self.http.aclose()
