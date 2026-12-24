"""Bitta bot, bir nechta akkaunt.

Har bir akkaunt alohida Assistant: o'z Telegram seansi, bazasi va sozlamalari bilan. Umumiysi faqat bot
ulanishi va Instagram fayl serveri. Botga kim yozsa, o'sha odamning Assistant'i javob beradi.
Bitta akkauntning xatosi qolganlarini to'xtatmaydi.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time

from telethon import TelegramClient, events
from telethon.errors import AuthKeyError, AuthKeyNotFound, UnauthorizedError

from .app import AccountError, Assistant
from .config import Settings
from .db import Store
from .instagram import MediaServer
from .logctx import current_account

log = logging.getLogger(__name__)

# Bekor qilingan seans bilan qayta urinish foydasiz: egasi yangisini olishi kerak
PERMANENT = (AccountError, UnauthorizedError, AuthKeyError, AuthKeyNotFound)
RETRY_FIRST, RETRY_MAX = 30, 900  # soniya


class Accounts:
    def __init__(self, accounts: list[Settings]):
        self.accounts = accounts
        main = accounts[0]
        if not main.bot_token:
            raise SystemExit("EXTRA_ACCOUNTS uchun TELEGRAM_BOT_TOKEN kerak")
        # Nomida bot id si bor: controlbot.session'da avvalgi, boshqa botning seansi qolgan bo'lishi mumkin
        path = main.data_dir / f"bot-{main.bot_token.partition(':')[0]}"
        self.bot = TelegramClient(str(path), main.api_id, main.api_hash)
        self.media = MediaServer(main.media_port)
        self.online: dict[int, str] = {}
        self.offline: dict[int, str] = {}  # Telegram id -> nega ulanmagani

    async def run_forever(self) -> None:
        await self.bot.start(bot_token=self.accounts[0].bot_token)
        self.bot.add_event_handler(self._on_offline_owner, events.NewMessage(
            incoming=True, func=lambda e: e.is_private and e.sender_id in self.offline))
        bot = asyncio.ensure_future(self.bot.run_until_disconnected())
        people = [asyncio.create_task(self._supervise(s)) for s in self.accounts]
        everyone = asyncio.gather(*people)
        try:
            await asyncio.wait({bot, everyone}, return_when=asyncio.FIRST_COMPLETED)
            if bot.done():
                bot.result()
                raise RuntimeError("Bot Telegram'dan uzildi")
            everyone.result()
            raise SystemExit("Birorta ham akkaunt ulanmadi")
        finally:
            for task in people:
                task.cancel()
            await asyncio.gather(*people, return_exceptions=True)
            await self.bot.disconnect()
            await asyncio.gather(bot, everyone, return_exceptions=True)
            self.media.stop()

    async def _supervise(self, s: Settings) -> None:
        """Bitta akkauntni ishlatib turadi: tarmoq uzilsa qayta ulaydi, seans bekor bo'lsa to'xtaydi."""
        current_account.set(s.account)
        delay = RETRY_FIRST
        while True:
            started = time.monotonic()
            try:
                await self._create(s).run_forever()
                log.warning("Akkaunt uzildi")
            except PERMANENT as e:
                log.error("Akkaunt to'xtatildi: %s", e)
                await self._give_up(s, e)
                return
            except Exception:  # noqa: BLE001
                log.exception("Akkaunt ishlamay qoldi")
            if time.monotonic() - started > RETRY_MAX:
                delay = RETRY_FIRST
            log.info("%s soniyadan keyin qayta ulanaman", delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, RETRY_MAX)

    def _create(self, s: Settings) -> Assistant:
        try:
            return Assistant(s, bot=self.bot, media=self.media, online=self.online)
        except Exception as e:  # noqa: BLE001
            log.exception("Akkaunt sozlanmadi")
            raise AccountError("sozlama yoki TELEGRAM_SESSION noto'g'ri") from e

    async def _give_up(self, s: Settings, error: Exception) -> None:
        """Egasiga (faqat uning o'ziga) aytadi. Server qayta ishga tushaversa ham bir seans uchun bir marta."""
        reason = str(error) if isinstance(error, AccountError) else "Telegram seansni bekor qilgan"
        text = (f"⚠️ Akkauntingiz yordamchiga ulanmagan: {reason}.\n"
                "Eslatmalar va avto-javob to'xtab turibdi. Qayta yoqish uchun yangi seans kerak.")
        try:
            store = Store(s.db_path)
            try:
                owner = int(store.get_value("owner_id") or 0)
                mark = hashlib.sha256((s.telegram_session or "file").encode()).hexdigest()[:16]
                told = store.get_value("session_error") == mark
                if not owner or owner in self.online:
                    return
                self.offline[owner] = text
                if not told:
                    await self.bot.send_message(owner, text)
                    store.set_value("session_error", mark)
            finally:
                store.conn.close()
        except Exception:  # noqa: BLE001
            log.exception("Egasiga xabar berilmadi")

    async def _on_offline_owner(self, event) -> None:
        await event.reply(self.offline[event.sender_id])
