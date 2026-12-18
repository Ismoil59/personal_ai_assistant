"""Server (Railway) uchun Telegram seansini matn (TELEGRAM_SESSION) ko'rinishida chiqaradi.

Ishlatish (kompyuterda, loyiha papkasida):
    .venv\\Scripts\\python -m assistant.make_session

- data/userbot.session bo'lsa (yordamchi shu kompyuterda allaqachon kirgan), undan nusxa oladi: kod so'ralmaydi.
- Bo'lmasa, telefon raqam va Telegram kodini so'rab yangi kirish qiladi.
Natija data/telegram_session.txt ga yoziladi. Uni Railway -> Variables -> TELEGRAM_SESSION ga qo'ying.
Bu matn akkauntga to'liq kirish beradi: chatga, git'ga yoki boshqa joyga qo'ymang.

Diqqat: bitta seans bir vaqtda ikki joyda ishlasa, Telegram uni o'chirib yuboradi.
Railway'da ishga tushirishdan oldin kompyuterdagi yordamchini to'xtating.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.sessions import StringSession


async def _export(api_id: int, api_hash: str, data_dir: Path, phone: str | None) -> str:
    file_session = data_dir / "userbot.session"
    if file_session.exists():
        client = TelegramClient(str(data_dir / "userbot"), api_id, api_hash)
        await client.connect()
        try:
            if await client.is_user_authorized():
                return StringSession.save(client.session)
            print("data/userbot.session eskirgan, yangidan kiramiz.")
        finally:
            await client.disconnect()
    client = TelegramClient(StringSession(), api_id, api_hash)
    await client.start(phone=phone or (lambda: input("Telefon raqam (+998...): ")))
    try:
        return client.session.save()
    finally:
        await client.disconnect()


def main() -> None:
    load_dotenv()
    api_id = int((os.getenv("TELEGRAM_API_ID") or input("TELEGRAM_API_ID: ")).strip())
    api_hash = (os.getenv("TELEGRAM_API_HASH") or input("TELEGRAM_API_HASH: ")).strip()
    data_dir = Path(os.getenv("DATA_DIR") or "./data")
    data_dir.mkdir(parents=True, exist_ok=True)
    text = asyncio.run(_export(api_id, api_hash, data_dir, (os.getenv("TELEGRAM_PHONE") or "").strip() or None))
    out = data_dir / "telegram_session.txt"
    out.write_text(text, encoding="utf-8")
    print(f"\nTayyor. Seans matni {out} fayliga yozildi.")
    print("Uni Railway -> Variables -> TELEGRAM_SESSION ga qo'ying, keyin faylni o'chiring.")


if __name__ == "__main__":
    main()
