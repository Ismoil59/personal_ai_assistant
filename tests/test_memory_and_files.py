import asyncio
import io
from datetime import datetime, timezone
from types import SimpleNamespace

import docx
import openpyxl

from assistant import files as filesmod
from assistant.app import _split
from assistant.directory import Candidate
from tests.test_pipeline import make


def test_owner_messages_are_logged_and_given_as_context(tmp_path):
    a = make(tmp_path)

    async def run():
        a.store.add_log("owner", "Alisher bizning omborchi", kind="voice")
        a.store.add_log("assistant", "Tushundim")
        a.store.add_log("owner", "unga ertaga hisobot tayyorlashni ayt")
        await a.handle_command("unga ertaga hisobot tayyorlashni ayt")

    asyncio.run(run())
    _, _, kw = a.claude.calls[0]
    assert "Alisher bizning omborchi" in kw["conversation"]
    assert "(ovozli)" in kw["conversation"]
    # Yangi xabarning o'zi kontekstda takrorlanmaydi
    assert "unga ertaga" not in kw["conversation"]


def test_remember_updates_profile(tmp_path):
    a = make(tmp_path)
    a.claude.intent.update(action="remember", memory_fact="Sardor — haydovchi, ruscha yoziladi")
    asyncio.run(a.handle_command("eslab qol"))
    assert "Sardor — haydovchi" in a.store.get_memory("profile")


def test_profile_update_consumes_log(tmp_path):
    a = make(tmp_path)
    for i in range(5):
        a.store.add_log("owner", f"xabar {i}")
    asyncio.run(a.update_profile())
    assert a.store.get_memory("profile") == "- Alisher — omborchi"
    assert int(a.store.get_memory("profile_upto")) == a.store.last_log_id()


def test_log_dedup_by_telegram_id(tmp_path):
    a = make(tmp_path)
    assert a.store.add_log("owner", "salom", tg_msg_id=7)
    assert not a.store.add_log("owner", "salom", tg_msg_id=7)
    assert a.store.log_count() == 1


def test_split_long_text():
    parts = _split("a" * 5000 + "\nb", 3900)
    assert all(len(p) <= 3900 for p in parts) and "".join(parts).replace("\n", "") == "a" * 5000 + "b"


# ---------------------------------------------------------------- file extraction
def _ref(name, mime="application/octet-stream", kind="document"):
    return filesmod.FileRef(1, name, mime, 100, datetime.now(timezone.utc), "Bekzod", kind)


async def _no_stt(data, name):
    return "ovoz matni"


def test_docx_xlsx_txt_pdf_image_extraction():
    d = docx.Document()
    d.add_paragraph("Shartnoma summasi 10 000 000 so'm")
    buf = io.BytesIO()
    d.save(buf)
    out = asyncio.run(filesmod.to_claude_content(_ref("shartnoma.docx"), buf.getvalue(), _no_stt))
    assert "10 000 000" in out[0]["text"]

    wb = openpyxl.Workbook()
    wb.active.append(["Mahsulot", "Soni"])
    wb.active.append(["Un", 25])
    buf = io.BytesIO()
    wb.save(buf)
    out = asyncio.run(filesmod.to_claude_content(_ref("ombor.xlsx"), buf.getvalue(), _no_stt))
    assert "Un,25" in out[0]["text"]

    out = asyncio.run(filesmod.to_claude_content(_ref("izoh.txt", "text/plain"), "Привет".encode("cp1251"), _no_stt))
    assert "Привет" in out[0]["text"]

    out = asyncio.run(filesmod.to_claude_content(_ref("a.pdf", "application/pdf"), b"%PDF-1.4", _no_stt))
    assert out[0]["type"] == "document"

    out = asyncio.run(filesmod.to_claude_content(_ref("r.jpg", "image/jpeg", "photo"), b"\xff\xd8", _no_stt))
    assert out[0]["type"] == "image"

    out = asyncio.run(filesmod.to_claude_content(_ref("v.ogg", "audio/ogg", "voice"), b"x", _no_stt))
    assert "ovoz matni" in out[0]["text"]

    assert asyncio.run(filesmod.to_claude_content(_ref("x.exe"), b"MZ", _no_stt)) is None


def test_summarize_files_flow(tmp_path):
    a = make(tmp_path)

    class Msg:
        def __init__(self, mid, name):
            self.id, self.out, self.sender_id = mid, False, 9
            self.date = datetime.now(timezone.utc)
            self.photo = self.voice = self.audio = self.video = self.video_note = self.sticker = self.gif = None
            self.file = SimpleNamespace(name=name, mime_type="text/plain", size=10, ext=".txt")

        async def get_sender(self):
            return SimpleNamespace(first_name="Bekzod", last_name=None, title=None)

        async def download_media(self, file=None):
            return "Shartnoma: 10 mln".encode()

    msgs = [Msg(3, "shartnoma.txt"), Msg(2, "rasm_izoh.txt"), Msg(1, "eski_shartnoma.txt")]

    def iter_messages(peer, limit=1000):
        async def gen():
            for m in msgs:
                yield m
        return gen()

    a.user.iter_messages = iter_messages
    intent = {"file_query": "shartnoma", "file_count": 5, "days": 0, "task": ""}
    asyncio.run(a.summarize_files(intent, Candidate(5, "Bekzod", None, "user", True)))
    file_calls = [c for c in a.claude.calls if c[0] == "file"]
    assert len(file_calls) == 2  # faqat nomida "shartnoma" bor fayllar
    sent = "\n".join(t for _, t in a.user.sent)
    assert "Umumiy xulosa" in sent and "10 mln" in sent


def test_matches_type_words_and_suffixes():
    assert filesmod.matches(_ref("oylik_hisobot.xlsx"), "excel")
    assert not filesmod.matches(_ref("oylik_hisobot.pdf"), "excel")
    assert filesmod.matches(_ref("Smeta_ombor.pdf"), "smetani")
    assert filesmod.matches(_ref("Смета_ремонт.xlsx"), "смету")
    assert filesmod.matches(_ref("r.jpg", "image/jpeg", "photo"), "rasm")
    assert filesmod.matches(_ref("x.docx"), "faylni")  # faqat umumiy so'z -> filtr yo'q
    assert filesmod.is_type_only("excel fayl") and not filesmod.is_type_only("smeta")


def test_role_not_in_contacts_searches_recent_chats(tmp_path):
    a = make(tmp_path)

    async def no_match(q, limit=5):
        return []
    a.directory.search = no_match

    class Msg:
        def __init__(self, mid, name):
            self.id, self.out, self.sender_id = mid, False, 9
            self.date = datetime.now(timezone.utc)
            self.photo = self.voice = self.audio = self.video = self.video_note = self.sticker = self.gif = None
            self.file = SimpleNamespace(name=name, mime_type="text/csv", size=10, ext=".csv")

        async def get_sender(self):
            return SimpleNamespace(first_name="Nodira", last_name=None, title=None)

        async def download_media(self, file=None):
            return b"Kirim,1000\nChiqim,800"

    chats = {1: [Msg(5, "rasm.txt")], 2: [Msg(9, "dekabr_balans.csv")]}

    def iter_dialogs(limit=60):
        async def gen():
            for cid, name in ((1, "Akmal"), (2, "Nodira")):
                yield SimpleNamespace(id=cid, name=name, is_channel=False, is_group=False)
        return gen()

    def iter_messages(peer, limit=1000):
        async def gen():
            for m in chats[peer]:
                yield m
        return gen()

    a.user.iter_dialogs, a.user.iter_messages = iter_dialogs, iter_messages
    a.claude.intent.update(action="summarize_files", recipient_query="buxgalter", file_query="excel", file_count=1)
    asyncio.run(a.handle_command("Buxgalterdan kelgan excel faylni o'qib ber"))
    file_calls = [c for c in a.claude.calls if c[0] == "file"]
    assert len(file_calls) == 1 and "dekabr_balans.csv" in file_calls[0][1]["file_label"]
