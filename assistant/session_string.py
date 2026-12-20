"""Telegram sessiyasini bitta satrga (TELEGRAM_SESSION) aylantiradi.

Serverda (masalan Railway) telefon kodini kiritib bo'lmaydi. Shuning uchun kompyuteringizda:

    python -m assistant.session_string

Avval kirgan bo'lsangiz (data/userbot.session) kod so'ralmaydi. Chiqqan satrni server
o'zgaruvchilariga TELEGRAM_SESSION sifatida qo'ying. Bu satr akkauntingiz kaliti:
hech kimga bermang, gitga qo'shmang.
"""
from __future__ import annotations

import asyncio

from telethon import TelegramClient
from telethon.sessions import StringSession

from .config import load_settings


async def main() -> None:
    s = load_settings()
    client = TelegramClient(s.session_path, s.api_id, s.api_hash)
    await client.start(phone=s.phone)
    me = await client.get_me()
    value = StringSession.save(client.session)
    await client.disconnect()
    print(f"\nAkkaunt: {me.first_name} (id {me.id})")
    print("Quyidagi satrni TELEGRAM_SESSION ga qo'ying (sir saqlang):\n")
    print(value)


if __name__ == "__main__":
    asyncio.run(main())
