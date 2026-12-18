import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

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
            c = MagicMock(start=AsyncMock(), send_message=AsyncMock())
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


def test_string_session_for_server(tmp_path, monkeypatch):
    for k in ("TELEGRAM_API_HASH", "ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY"):
        monkeypatch.setenv(k, "x")
    monkeypatch.setenv("TELEGRAM_API_ID", "1")
    monkeypatch.delenv("TELEGRAM_PHONE", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setenv("TELEGRAM_SESSION", " abc\n")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    s = load_settings()
    assert s.telegram_session == "abc" and s.phone is None
    assert "abc" not in repr(s)

    async def run():
        made = []

        def make(session, *_a, **_k):
            c = MagicMock(connect=AsyncMock(), is_user_authorized=AsyncMock(return_value=False), start=AsyncMock())
            made.append((session, c))
            return c

        with patch.object(app, "TelegramClient", make), patch.object(app, "StringSession", lambda x: ("str", x)):
            a = app.Assistant(s)
            try:
                await a.start()
            except SystemExit as e:
                assert "TELEGRAM_SESSION" in str(e)
            else:
                raise AssertionError("seanssiz ishga tushmasligi kerak")
            finally:
                await a.voice.close()
        assert made[0][0] == ("str", "abc")
        made[0][1].start.assert_not_awaited()

    asyncio.run(run())
