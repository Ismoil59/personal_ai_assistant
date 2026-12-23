"""Bitta bot, bir nechta akkaunt: sozlamalar, ajratish va xatolarni chegaralash."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from telethon import events
from telethon.errors import AuthKeyDuplicatedError
from telethon.sessions import StringSession
from telethon.tl import types

from assistant import accounts, app
from assistant.autoreply import AutoReplyMixin
from assistant.claude_cli import build_env
from assistant.config import load_accounts, load_settings
from assistant.db import Store

MAIN, OTHER, STRANGER, BOT = 11, 22, 33, 99


@pytest.fixture
def env(monkeypatch, tmp_path):
    values = {
        "TELEGRAM_API_ID": "1", "TELEGRAM_API_HASH": "h" * 32, "TELEGRAM_BOT_TOKEN": f"{BOT}:token",
        "TELEGRAM_PHONE": "+99811", "TELEGRAM_SESSION": "main-session", "ANTHROPIC_API_KEY": "x",
        "ELEVENLABS_API_KEY": "y", "STT_PROVIDER": "elevenlabs", "DATA_DIR": str(tmp_path / "data"),
        "AUTO_REPLY": "auto", "SEND_POLICY": "auto", "AUTO_SEND_MINUTES": "1", "INSTAGRAM_ACCESS_TOKEN": "IGmain",
        "INSTAGRAM_USERNAME": "main", "MORNING_BRIEF_NAME": "Ismoil",
        "BACKFILL_LIMIT": "0", "STYLE_SAMPLES": "0", "PRAYER_REMINDERS": "false", "RAMADAN_REMINDERS": "false",
        "MORNING_BRIEF": "false", "TRACK_COMPLETION": "false",
        "EXTRA_ACCOUNTS": "ramziddin", "RAMZIDDIN__TELEGRAM_PHONE": "+998 22",
        "RAMZIDDIN__TELEGRAM_SESSION": "other-session",
    }
    for k, v in values.items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(tmp_path)
    return monkeypatch


# ---------------------------------------------------------------- sozlamalar
def test_extra_account_shares_keys_but_not_personal_values(env, tmp_path):
    main, other = load_accounts()
    assert (main.telegram_session, main.auto_reply, main.data_dir) == ("main-session", "auto", tmp_path / "data")
    assert other.telegram_session == "other-session" and other.phone == "+998 22"
    assert other.data_dir == tmp_path / "data" / "ramziddin"
    assert (other.elevenlabs_api_key, other.bot_token) == ("y", main.bot_token)
    assert (other.instagram_token, other.instagram_username, other.morning_brief_name) == (None, None, None)
    # Asosiy akkauntdagi avtomatik rejim boshqa odamga o'tmaydi
    assert (other.auto_reply, other.send_policy, other.auto_send_minutes) == ("preview", "confirm", 0)


def test_auto_mode_of_extra_account_keeps_time_to_cancel(env):
    env.setenv("RAMZIDDIN__AUTO_REPLY", "auto")
    assert load_accounts()[1].auto_send_minutes == 1


def test_missing_session_is_not_replaced_by_the_main_one(env):
    env.delenv("RAMZIDDIN__TELEGRAM_SESSION")
    assert load_accounts()[1].telegram_session is None


@pytest.mark.parametrize("key,value", [
    ("RAMZIDDIN__TELEGRAM_SESSION", "main-session"),
    ("RAMZIDDIN__TELEGRAM_PHONE", "+998-11"),
    ("RAMZIDDIN__TELEGRAM_PHONE", ""),
    ("RAMZIDDIN__AUTO_REPLY", "xato"),
    ("RAMZIDDIN__TELEGRAM_BOT_TOKEN", "5:other"),
])
def test_bad_extra_account_is_skipped_and_main_continues(env, key, value):
    env.setenv(key, value)
    assert [s.account for s in load_accounts()] == ["asosiy"]


def test_shared_data_dir_is_rejected(env, tmp_path):
    env.setenv("RAMZIDDIN__DATA_DIR", str(tmp_path / "data"))
    assert len(load_accounts()) == 1


def test_without_extra_accounts_nothing_changes(env):
    env.delenv("EXTRA_ACCOUNTS")
    assert load_accounts() == [load_settings()]


def test_account_secrets_do_not_reach_the_claude_process(env):
    env.setenv("RAMZIDDIN__ANTHROPIC_API_KEY", "k")
    child = build_env(None)
    assert not [k for k in child if "SESSION" in k and "TELEGRAM" in k or "PHONE" in k or "ANTHROPIC" in k]


# ---------------------------------------------------------------- ishlash
class FakeBot:
    """Telethon'ning haqiqiy filtrlari bilan ishlaydigan soxta bot."""

    def __init__(self):
        self.handlers, self.sent, self.unreachable = [], [], set()
        self.closed = asyncio.get_running_loop().create_future()

    async def start(self, **_k):
        return self

    async def get_me(self):
        return SimpleNamespace(id=BOT, username="umumiy_bot")

    def add_event_handler(self, callback, builder):
        self.handlers.append((callback, builder))

    def remove_event_handler(self, callback):
        self.handlers = [h for h in self.handlers if h[0] != callback]

    async def send_message(self, peer, text, **_k):
        if peer in self.unreachable:
            raise ValueError("Could not find the input entity")
        self.sent.append((peer, text))

    async def run_until_disconnected(self):
        await self.closed

    async def disconnect(self):
        if not self.closed.done():
            self.closed.set_result(None)

    async def write(self, sender, text, group=None):
        peer = types.PeerChat(group) if group else types.PeerUser(sender)
        update = types.UpdateNewMessage(types.Message(
            id=1, peer_id=peer, from_id=types.PeerUser(sender), message=text, date=None), 1, 1)
        for callback, builder in list(self.handlers):
            if isinstance(builder, events.NewMessage):
                await self._run(callback, builder, builder.build(update, None, BOT), update.message)

    async def press(self, sender, data):
        update = types.UpdateBotCallbackQuery(1, sender, types.PeerUser(sender), 1, 1, data.encode())
        for callback, builder in list(self.handlers):
            if isinstance(builder, events.CallbackQuery):
                event = builder.build(update, None, BOT)
                event.answer = AsyncMock()
                await self._run(callback, builder, event)

    async def _run(self, callback, builder, event, message=None):
        await builder.resolve(self)
        if message is not None:
            message._sender_id = message.from_id.user_id
        event.reply = AsyncMock(side_effect=lambda text, **_k: self.sent.append((event.sender_id, text)))
        if builder.filter(event):
            await callback(event)

    def texts(self, peer):
        return [t for p, t in self.sent if p == peer]


class FakeUser:
    def __init__(self, me, error=None):
        self.me, self.error, self.sent = me, error, []
        self.gone = asyncio.get_running_loop().create_future()

    async def connect(self):
        if self.error:
            raise self.error

    async def get_me(self):
        return self.me

    def add_event_handler(self, *_a):
        pass

    async def send_message(self, peer, text, **_k):
        self.sent.append((peer, text))

    async def run_until_disconnected(self):
        await self.gone

    async def disconnect(self):
        pass


def person(user_id, phone):
    return types.User(id=user_id, first_name=f"U{user_id}", phone=phone)


async def launch(env, main=None, other=None, unreachable=(), parse=str):
    """Ikkala akkauntni soxta Telegram bilan ishga tushiradi."""
    bot = FakeBot()
    bot.unreachable = set(unreachable)
    users = {"main-session": main or FakeUser(person(MAIN, "99811")),
             "other-session": other or FakeUser(person(OTHER, "99822"))}
    env.setattr(accounts, "TelegramClient", lambda *_a: bot)
    env.setattr(app, "StringSession", parse)
    env.setattr(app, "TelegramClient", lambda session, *_a: users[session])
    hub = accounts.Accounts(load_accounts())
    task = asyncio.create_task(hub.run_forever())
    await asyncio.sleep(0.2)
    return hub, bot, users, task


async def stop(task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def test_each_person_reaches_only_their_own_account(env, tmp_path):
    async def run():
        for name, text in (("", "Ismoil siri"), ("ramziddin", "Ramziddin siri")):
            (tmp_path / "data" / name).mkdir(parents=True, exist_ok=True)
            Store(tmp_path / "data" / name / "assistant.db").add_task(
                description=text, assignee_id=None, assignee_name="x", due_date=None, due_time=None, remind_at=None)
        env.setattr(app.Assistant, "handle_command",
                    lambda self, *_a, **_k: self.list_tasks("all"))
        hub, bot, _, task = await launch(env)
        assert hub.online == {MAIN: "asosiy", OTHER: "ramziddin"}
        bot.sent.clear()

        await bot.write(OTHER, "vazifalarimni ko'rsat")
        assert "Ramziddin siri" in bot.texts(OTHER)[0] and not bot.texts(MAIN)
        await bot.write(MAIN, "vazifalarimni ko'rsat")
        assert "Ismoil siri" in bot.texts(MAIN)[0] and len(bot.texts(OTHER)) == 1

        # Ikkala bazada ham #1 bor: tugma faqat bosgan odamnikini yopadi
        await bot.press(OTHER, "done:1")
        db = {n: Store(tmp_path / "data" / n / "assistant.db").get_task(1).status for n in ("", "ramziddin")}
        assert db == {"": "open", "ramziddin": "done"}

        bot.sent.clear()
        await bot.write(STRANGER, "vazifalarni ko'rsat")
        await bot.press(STRANGER, "done:1")
        await bot.write(MAIN, "vazifalarni ko'rsat", group=5)
        assert not bot.sent
        await stop(task)
        assert not hub.online
    asyncio.run(run())


def test_revoked_session_stops_only_that_account(env, tmp_path):
    async def run():
        folder = tmp_path / "data"
        folder.mkdir()
        Store(folder / "assistant.db").set_value("owner_id", str(MAIN))
        for attempt in range(2):  # server qayta ishga tushsa ham egasiga bir marta aytiladi
            hub, bot, _, task = await launch(env, main=FakeUser(None, AuthKeyDuplicatedError(None)))
            assert not task.done() and hub.online == {OTHER: "ramziddin"}
            told = bot.texts(MAIN)
            assert len(told) == (1 if attempt == 0 else 0)
            assert not any("ulanmagan" in t for t in bot.texts(OTHER))
            bot.sent.clear()
            await bot.write(MAIN, "salom")
            assert "yangi seans kerak" in bot.texts(MAIN)[0]
            await bot.write(OTHER, "/holat")
            assert "Holat" in bot.texts(OTHER)[0]
            await stop(task)
    asyncio.run(run())


def test_session_revoked_while_running(env):
    async def run():
        hub, bot, users, task = await launch(env)
        users["main-session"].gone.set_exception(AuthKeyDuplicatedError(None))
        await asyncio.sleep(0.1)
        assert not task.done() and hub.online == {OTHER: "ramziddin"}
        assert "ulanmagan" in bot.texts(MAIN)[-1]
        await stop(task)
    asyncio.run(run())


@pytest.mark.parametrize("me", [None, person(OTHER, "99877"), person(MAIN, "99822")])
def test_wrong_account_is_refused(env, me):
    """Seans yo'q, boshqa raqamniki yoki asosiy akkauntning o'zi."""
    async def run():
        hub, _, _, task = await launch(env, other=FakeUser(me))
        assert hub.online == {MAIN: "asosiy"}
        await stop(task)
    asyncio.run(run())


def test_network_failure_is_retried(env):
    async def run():
        env.setattr(accounts, "RETRY_FIRST", 0.05)
        broken = FakeUser(person(OTHER, "99822"), ConnectionError("x"))
        hub, _, _, task = await launch(env, other=broken)
        assert hub.online == {MAIN: "asosiy"} and not hub.offline
        broken.error = None
        await asyncio.sleep(0.6)
        assert hub.online == {MAIN: "asosiy", OTHER: "ramziddin"}
        await stop(task)
    asyncio.run(run())


def test_exits_when_no_account_is_left(env):
    async def run():
        _, _, _, task = await launch(env, main=FakeUser(None), other=FakeUser(None))
        return task.exception()
    # SystemExit vazifa ichidan event loop'ga ham chiqadi
    with pytest.raises(SystemExit):
        asyncio.run(run())


def test_new_person_gets_start_pressed_for_them(env):
    async def run():
        hub, _, users, task = await launch(env, unreachable=[OTHER])
        assert OTHER in hub.online
        assert users["other-session"].sent == [("umumiy_bot", "/start")]
        assert not users["main-session"].sent
        await stop(task)
    asyncio.run(run())


def test_accounts_do_not_auto_reply_to_each_other():
    async def run(sender_id):
        a = MagicMock(online={MAIN: "asosiy", OTHER: "ramziddin"}, _bot_id=BOT, _ar_tasks={})
        a.s.auto_reply = "auto"
        a._auto_reply_later = AsyncMock()
        event = SimpleNamespace(chat_id=sender_id, message=SimpleNamespace(id=1),
                                get_sender=AsyncMock(return_value=types.User(id=sender_id, first_name="x")))
        await AutoReplyMixin._on_private_incoming(a, event)
        return bool(a._ar_tasks)
    assert not asyncio.run(run(OTHER))
    assert asyncio.run(run(STRANGER))


def test_invalid_session_string_stops_only_that_account(env):
    async def run():
        hub, _, _, task = await launch(env, parse=lambda v: v if v == "main-session" else StringSession("buzuq"))
        assert hub.online == {MAIN: "asosiy"}
        await stop(task)
    asyncio.run(run())
