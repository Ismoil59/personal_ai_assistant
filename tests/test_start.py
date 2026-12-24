import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from assistant import app
from assistant.config import load_settings


def test_start_registers_handlers_for_owner_only(tmp_path, monkeypatch):
    for k in ("TELEGRAM_API_HASH", "TELEGRAM_BOT_TOKEN", "ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY"):
        monkeypatch.setenv(k, "x")
    monkeypatch.setenv("TELEGRAM_API_ID", "1")
    monkeypatch.setenv("TELEGRAM_PHONE", "+1")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    async def run():
        clients = []

        def make(*_a, **_k):
            c = MagicMock(start=AsyncMock(), connect=AsyncMock(), send_message=AsyncMock())
            c.get_me = AsyncMock(return_value=SimpleNamespace(id=42, username="b"))
            clients.append(c)
            return c

        with patch.object(app, "TelegramClient", make), patch.object(app.utils, "get_display_name", lambda _m: "Ega"):
            a = app.Assistant(load_settings())
            await a.start()
            a.scheduler.shutdown(wait=False)
            await a.voice.close()
        bot = clients[1]
        callback = next(c.args[1] for c in bot.add_event_handler.call_args_list
                        if isinstance(c.args[1], app.events.CallbackQuery))
        assert callback.func(SimpleNamespace(sender_id=42))
        assert not callback.func(SimpleNamespace(sender_id=7))
        bot.send_message.assert_awaited_once()

    asyncio.run(run())


@pytest.mark.parametrize("terminal", [False, True])
def test_code_is_requested_only_in_a_terminal(monkeypatch, terminal):
    """Serverda bekor qilingan seans egasiga qayta-qayta kod yubortirmasin."""
    monkeypatch.setattr(app.sys, "stdin", SimpleNamespace(isatty=lambda: terminal))
    a = app.Assistant.__new__(app.Assistant)
    a.s = SimpleNamespace(phone="+1")
    a.user = MagicMock(start=AsyncMock(), connect=AsyncMock(), get_me=AsyncMock(return_value=None))
    if terminal:
        asyncio.run(a._connect_user())
        a.user.start.assert_awaited_once()
    else:
        with pytest.raises(app.AccountError):
            asyncio.run(a._connect_user())
        a.user.start.assert_not_awaited()
