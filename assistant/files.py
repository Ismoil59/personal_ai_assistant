"""Telegram fayllarini Claude o'qiy oladigan ko'rinishga keltirish."""
from __future__ import annotations

import base64
import csv
import io
import logging
import mimetypes
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Awaitable, Callable

log = logging.getLogger(__name__)

MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024   # 20 MB dan katta fayllar o'tkazib yuboriladi
MAX_TEXT_CHARS = 60_000                 # bitta fayldan Claude'ga beriladigan matn chegarasi
IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
TEXT_EXT = {
    ".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm", ".log", ".yaml", ".yml",
    ".py", ".js", ".ts", ".sql", ".ini", ".cfg", ".rtf",
}


@dataclass
class FileRef:
    msg_id: int
    name: str
    mime: str
    size: int
    date: datetime
    sender: str
    kind: str  # document | photo | voice | audio | video

    def label(self) -> str:
        kb = max(1, self.size // 1024)
        return f"{self.name} ({kb} KB, {self.date.strftime('%Y-%m-%d %H:%M')}, {self.sender})"


def describe_message(msg, sender_name: str) -> FileRef | None:
    """Telethon xabaridan fayl ma'lumotini oladi (fayl bo'lmasa None)."""
    f = msg.file
    if f is None:
        return None
    if msg.photo:
        kind, mime, name = "photo", "image/jpeg", f"rasm_{msg.id}.jpg"
    elif msg.voice:
        kind, mime, name = "voice", f.mime_type or "audio/ogg", f"ovoz_{msg.id}.ogg"
    elif msg.audio:
        kind, mime, name = "audio", f.mime_type or "audio/mpeg", f.name or f"audio_{msg.id}"
    elif msg.video or msg.video_note or msg.sticker or msg.gif:
        return None  # video va stikerlar o'qilmaydi
    else:
        kind, mime = "document", f.mime_type or "application/octet-stream"
        name = f.name or f"fayl_{msg.id}{f.ext or ''}"
    return FileRef(msg.id, name, mime, f.size or 0, msg.date, sender_name, kind)


# "excel", "word", "pdf", "rasm" kabi so'zlar fayl turiga ishora qiladi
TYPE_WORDS: dict[str, set[str]] = {
    "excel": {".xlsx", ".xls", ".xlsm", ".csv"}, "эксель": {".xlsx", ".xls", ".xlsm", ".csv"},
    "jadval": {".xlsx", ".xls", ".xlsm", ".csv"}, "таблица": {".xlsx", ".xls", ".xlsm", ".csv"},
    "xlsx": {".xlsx"}, "csv": {".csv"},
    "word": {".docx", ".doc"}, "ворд": {".docx", ".doc"}, "docx": {".docx"},
    "pdf": {".pdf"}, "пдф": {".pdf"},
    "prezentatsiya": {".pptx"}, "презентация": {".pptx"}, "pptx": {".pptx"},
    "rasm": {"photo"}, "foto": {"photo"}, "фото": {"photo"}, "skrinshot": {"photo"},
    "ovoz": {"voice", "audio"}, "audio": {"voice", "audio"}, "голос": {"voice", "audio"},
}
_STOP = {"fayl", "fayli", "faylni", "файл", "hujjat", "hujjatni", "документ", "kelgan", "yuborgan", "tashlagan"}


def _query_words(query: str) -> list[str]:
    import re

    return [w for w in re.split(r"[\s,.;:!?'\"`ʻʼ‘’]+", query.lower()) if w]


def matches(ref: FileRef, query: str) -> bool:
    """Fayl nomi yoki turi so'rovga mos keladimi.

    "excel" -> .xlsx/.xls/.csv; "smetani" -> nomida "smeta" bo'lgan fayl (qo'shimchalar e'tiborga olinmaydi).
    """
    words = [w for w in _query_words(query) if w not in _STOP]
    if not words:
        return True
    name = ref.name.lower()
    ext = _ext(name)
    for w in words:
        types = TYPE_WORDS.get(w)
        if types and (ext in types or ref.kind in types):
            return True
        # qo'shimchalarni tashlash: "smetani" -> "smeta", "смету" -> "смет"
        stem = w[: min(5, len(w) - 1)] if len(w) > 4 else w
        if len(stem) >= 3 and stem in name:
            return True
    return False


def is_type_only(query: str) -> bool:
    words = [w for w in _query_words(query) if w not in _STOP]
    return bool(words) and all(w in TYPE_WORDS for w in words)


def _ext(name: str) -> str:
    i = name.rfind(".")
    return name[i:].lower() if i >= 0 else ""


def _truncate(text: str) -> str:
    text = text.strip()
    if len(text) > MAX_TEXT_CHARS:
        return text[:MAX_TEXT_CHARS] + "\n\n[... fayl uzun, qolgan qismi qisqartirildi ...]"
    return text


def _docx_text(data: bytes) -> str:
    import docx

    d = docx.Document(io.BytesIO(data))
    parts = [p.text for p in d.paragraphs if p.text.strip()]
    for table in d.tables:
        for row in table.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts)


def _xlsx_text(data: bytes) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out: list[str] = []
    for ws in wb.worksheets[:10]:
        out.append(f"### Varaq: {ws.title}")
        buf = io.StringIO()
        writer = csv.writer(buf)
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= 2000:
                buf.write("... (qatorlar qisqartirildi)\n")
                break
            if any(v is not None for v in row):
                writer.writerow(["" if v is None else v for v in row])
        out.append(buf.getvalue())
    return "\n".join(out)


def _pptx_text(data: bytes) -> str:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    out = []
    for i, slide in enumerate(prs.slides, 1):
        texts = [sh.text_frame.text for sh in slide.shapes if sh.has_text_frame and sh.text_frame.text.strip()]
        out.append(f"--- Slayd {i} ---\n" + "\n".join(texts))
    return "\n".join(out)


def _decode(data: bytes) -> str:
    for enc in ("utf-8", "cp1251", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


async def to_claude_content(
    ref: FileRef, data: bytes, transcribe: Callable[[bytes, str], Awaitable[str]]
) -> list[dict[str, Any]] | None:
    """Fayl baytlarini Claude content bloklariga aylantiradi. O'qib bo'lmasa None."""
    ext = _ext(ref.name)
    mime = ref.mime or mimetypes.guess_type(ref.name)[0] or ""

    if ref.kind in {"voice", "audio"} or mime.startswith("audio/"):
        text = await transcribe(data, ref.name)
        return [{"type": "text", "text": f"Audio yozuv matni:\n{_truncate(text) or '(bo`sh)'}"}]

    if mime == "application/pdf" or ext == ".pdf":
        return [{
            "type": "document",
            "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(data).decode()},
        }]

    if mime in IMAGE_TYPES or ref.kind == "photo":
        media = mime if mime in IMAGE_TYPES else "image/jpeg"
        return [{"type": "image", "source": {"type": "base64", "media_type": media, "data": base64.b64encode(data).decode()}}]

    try:
        if ext == ".docx":
            text = _docx_text(data)
        elif ext in {".xlsx", ".xlsm"}:
            text = _xlsx_text(data)
        elif ext == ".pptx":
            text = _pptx_text(data)
        elif ext in TEXT_EXT or mime.startswith("text/"):
            text = _decode(data)
        else:
            return None
    except Exception:  # noqa: BLE001 — buzilgan fayl
        log.exception("Faylni o'qib bo'lmadi: %s", ref.name)
        return None
    return [{"type": "text", "text": f"Fayl matni:\n{_truncate(text) or '(bo`sh)'}"}]
