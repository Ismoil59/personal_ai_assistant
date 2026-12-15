import asyncio

from assistant.app import _current_controller
from tests.test_pipeline import make


class FakeBot:
    def __init__(self, blocked=()):
        self.sent, self.blocked = [], set(blocked)

    async def send_message(self, target, text, buttons=None):
        if target in self.blocked:
            raise RuntimeError("bot was blocked by the user")
        self.sent.append((target, text))


def test_reply_goes_to_sender_and_broadcast_goes_to_all(tmp_path):
    a = make(tmp_path)
    a.bot = FakeBot(blocked={77})
    a.controllers = {1: "Sanjar", 55: "Yordamchi", 77: "Hali /start yozmagan"}

    async def as_controller():
        _current_controller.set(55)
        await a.notify("javob")

    asyncio.run(as_controller())
    assert a.bot.sent == [(55, "javob")]

    a.bot.sent.clear()
    asyncio.run(a.notify("⏰ eslatma"))  # rejalashtiruvchidan: kontekstsiz
    assert sorted(t for t, _ in a.bot.sent) == [1, 55]  # 77 xatosi boshqalarni to'xtatmaydi
