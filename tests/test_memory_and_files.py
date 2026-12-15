"""Xotira (profil, "eslab qol") va fayl agenti testlari."""
import asyncio
import io
from datetime import datetime, timezone
from types import SimpleNamespace

import docx
import openpyxl

from assistant import files as filesmod
from assistant.directory import Candidate
from tests.test_pipeline import make


def _cmd(**kw):
    base = {"action": "question", "recipient_query": "", "task": "", "due_date": "", "due_time": "",
            "list_scope": "", "task_id": 0, "file_query": "", "file_count": 0, "days": 0,
            "memory_fact": "", "reply": ""}
    return {**base, **kw}


def _with_command(a, cmd, calls=None):
    async def parse(text, now, summary, **kw):
        if calls is not None:
            calls.append(kw)
        return {"understood": text, "learned": [], "commands": [cmd]}
    a.claude.parse_command = parse


def test_remember_goes_to_profile_and_profile_reaches_parser(tmp_path):
    a = make(tmp_path)
    _with_command(a, _cmd(action="remember", memory_fact="Nodira — buxgalter"))
    asyncio.run(a.handle_command("eslab qol: Nodira buxgalter"))
    assert "Nodira — buxgalter" in a.store.get_memory("profile")

    calls = []
    _with_command(a, _cmd(reply="ok"), calls)
    asyncio.run(a.handle_command("salom"))
    assert "Nodira — buxgalter" in calls[0]["profile"]


def test_profile_update_from_dialog(tmp_path):
    a = make(tmp_path)

    async def upd(current, entries):
        assert "Egasi: Sardor haydovchi" in entries
        return "- Sardor — haydovchi"
    a.claude.update_profile = upd
    a.store.add_dialog("owner", "Sardor haydovchi")
    asyncio.run(a.update_profile())
    assert a.store.get_memory("profile") == "- Sardor — haydovchi"
    assert int(a.store.get_memory("profile_upto")) == a.store.last_dialog_id()


# ---------------------------------------------------------------- fayllar
def _ref(name, mime="application/octet-stream", kind="document"):
    return filesmod.FileRef(1, name, mime, 100, datetime.now(timezone.utc), "Bekzod", kind)


async def _stt(data, name="x"):
    return "ovoz matni"


def test_extraction():
    d = docx.Document()
    d.add_paragraph("Shartnoma summasi 10 000 000 so'm")
    buf = io.BytesIO()
    d.save(buf)
    assert "10 000 000" in asyncio.run(filesmod.to_claude_content(_ref("s.docx"), buf.getvalue(), _stt))[0]["text"]

    wb = openpyxl.Workbook()
    wb.active.append(["Un", 25])
    buf = io.BytesIO()
    wb.save(buf)
    assert "Un,25" in asyncio.run(filesmod.to_claude_content(_ref("o.xlsx"), buf.getvalue(), _stt))[0]["text"]

    assert "Привет" in asyncio.run(filesmod.to_claude_content(_ref("i.txt", "text/plain"), "Привет".encode("cp1251"), _stt))[0]["text"]
    assert asyncio.run(filesmod.to_claude_content(_ref("a.pdf", "application/pdf"), b"%PDF", _stt))[0]["type"] == "document"
    assert asyncio.run(filesmod.to_claude_content(_ref("r.jpg", "image/jpeg", "photo"), b"\xff", _stt))[0]["type"] == "image"
    assert "ovoz matni" in asyncio.run(filesmod.to_claude_content(_ref("v.ogg", "audio/ogg", "voice"), b"x", _stt))[0]["text"]
    assert asyncio.run(filesmod.to_claude_content(_ref("x.exe"), b"MZ", _stt)) is None


def test_matches_type_words_and_suffixes():
    assert filesmod.matches(_ref("oylik.xlsx"), "excel")
    assert not filesmod.matches(_ref("oylik.pdf"), "excel")
    assert filesmod.matches(_ref("Smeta_ombor.pdf"), "smetani")
    assert filesmod.matches(_ref("Смета_ремонт.xlsx"), "смету")
    assert filesmod.is_type_only("excel fayl") and not filesmod.is_type_only("smeta")


class Msg:
    def __init__(self, mid, name, mime="text/plain", body=b"Shartnoma: 10 mln"):
        self.id, self.out, self.sender_id = mid, False, 9
        self.date = datetime.now(timezone.utc)
        self.photo = self.voice = self.audio = self.video = self.video_note = self.sticker = self.gif = None
        self.file = SimpleNamespace(name=name, mime_type=mime, size=10, ext="." + name.rsplit(".", 1)[-1])
        self.body = body

    async def get_sender(self):
        return SimpleNamespace(first_name="Bekzod", last_name=None, title=None)

    async def download_media(self, file=None):
        return self.body


def _wire(a, chats):
    def iter_messages(peer, limit=1000, **kw):
        async def gen():
            for m in chats.get(peer, []):
                yield m
        return gen()
    a.user.iter_messages = iter_messages
    calls = []

    async def summarize_file(**kw):
        calls.append(kw)
        return "Xulosa: 10 mln so'm"

    async def summarize_overview(**kw):
        return "Umumiy."
    a.claude.summarize_file, a.claude.summarize_overview = summarize_file, summarize_overview
    return calls


def test_smeta_from_contact(tmp_path):
    a = make(tmp_path)
    calls = _wire(a, {42: [Msg(3, "smeta_dekabr.txt"), Msg(2, "boshqa.txt"), Msg(1, "smeta_eski.txt")]})
    _with_command(a, _cmd(action="summarize_files", recipient_query="Alisher", file_query="smetani"))
    asyncio.run(a.handle_command("Alisherdan kelgan smetani o'qib ber"))
    assert [c["file_label"].split(" ")[0] for c in calls] == ["smeta_dekabr.txt"]  # faqat eng oxirgisi
    assert any("10 mln" in t for _, t in a.user.sent)


def test_role_not_in_contacts_searches_recent_chats(tmp_path):
    a = make(tmp_path)

    async def no_match(q, limit=5):
        return []
    a.directory.search = no_match
    calls = _wire(a, {1: [Msg(5, "rasm.txt")], 2: [Msg(9, "dekabr_balans.csv", "text/csv", b"Kirim,1000")]})

    def iter_dialogs(limit=60):
        async def gen():
            for cid, name in ((1, "Akmal"), (2, "Nodira")):
                yield SimpleNamespace(id=cid, name=name, is_channel=False, is_group=False)
        return gen()
    a.user.iter_dialogs = iter_dialogs
    _with_command(a, _cmd(action="summarize_files", recipient_query="buxgalter", file_query="excel", file_count=1))
    asyncio.run(a.handle_command("Buxgalterdan kelgan excelni o'qib ber"))
    assert len(calls) == 1 and "dekabr_balans.csv" in calls[0]["file_label"]


def test_choose_chat_then_pick(tmp_path):
    a = make(tmp_path)

    async def two(q, limit=5):
        return [Candidate(42, "Alisher A", None, "user", True, 0.9), Candidate(43, "Alisher B", None, "user", True, 0.89)]
    a.directory.search = two
    calls = _wire(a, {43: [Msg(1, "smeta.txt")]})
    _with_command(a, _cmd(action="summarize_files", recipient_query="Alisher", file_query="smeta"))
    asyncio.run(a.handle_command("Alisherdan kelgan smeta"))
    assert asyncio.run(a._handle_quick_reply("2"))
    assert len(calls) == 1
