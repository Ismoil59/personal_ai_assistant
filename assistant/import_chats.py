"""Telegram Desktop eksportidan (HTML) egasining yozish uslubini o'rganish.

Ishlatish:  python -m assistant.import_chats Char_History [--owner "Ismoil"]

Eksport papkalaridagi messages*.html fayllar o'qiladi. Egasining o'zi yozgan xabarlaridan uslub namunalari
va qisqa uslub qo'llanmasi tuziladi va data/assistant.db ga yoziladi. Xabarlarning o'zi hech qayerga
yuborilmaydi. Karta raqami, havola, kod, uzun nusxa-ko'chirma matnlar namunaga olinmaydi.
"""
from __future__ import annotations

import argparse
import collections
import glob
import html
import os
import random
import re
from pathlib import Path

_FROM = re.compile(r'<div class="from_name">\s*(.*?)\s*</div>', re.S)
_TEXT = re.compile(r'<div class="text">\s*(.*?)\s*</div>', re.S)
_TITLE = re.compile(r'<div class="text bold">\s*(.*?)\s*</div>', re.S)
_LINK = re.compile(r"https?://|t\.me/|www\.|@\w{4,}", re.I)
_SECRET = re.compile(r"\d[\d \-]{7,}\d|token|password|parol|kod\b|code\b", re.I)
_WORD = re.compile(r"[^\W\d_][\w'ʻ’‘`]*", re.U)
_CODE = re.compile(r"[{};=<>#\[\]]|\b(print|printf|def|int|return|import|the|for|thread)\b|\(\)", re.I)
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def _clean(fragment: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", fragment)
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def read_export(folder: Path) -> tuple[str, list[tuple[str, str]]]:
    """Bitta chat eksporti: (chat nomi, [(kimdan, matn), ...])."""
    def order(p: str) -> int:
        m = re.search(r"messages(\d*)\.html$", p)
        return int(m.group(1) or 1) if m else 0

    title, messages, sender = folder.name, [], ""
    for path in sorted(glob.glob(str(folder / "messages*.html")), key=order):
        src = Path(path).read_text(encoding="utf-8", errors="replace")
        if title == folder.name:
            m = _TITLE.search(src)
            if m:
                title = _clean(m.group(1))
        for block in re.split(r'<div class="message (?:default|service)', src)[1:]:
            f = _FROM.search(block)
            if f:
                sender = _clean(f.group(1))
            t = _TEXT.search(block)
            if t and sender:
                text = _clean(t.group(1))
                if text:
                    messages.append((sender, text))
    return title, messages


def guess_owner(chats: list[tuple[str, list[tuple[str, str]]]]) -> str:
    """Egasi: shaxsiy chatlarda chat nomi bo'lmagan va eng ko'p chatda yozgan odam."""
    seen: collections.Counter = collections.Counter()
    for title, msgs in chats:
        for name in {s for s, _ in msgs if s != title}:
            seen[name] += 1
    return seen.most_common(1)[0][0] if seen else ""


def is_chat(text: str) -> bool:
    """Odam yozgan oddiy gap: kod, havola yoki nusxa ko'chirilgan uzun matn emas."""
    return not _LINK.search(text) and not _CODE.search(text) and len(text) <= 400


def good_sample(text: str) -> bool:
    return (2 <= len(text) <= 160 and not _CODE.search(text) and not text.startswith("/") and not _LINK.search(text)
            and not _SECRET.search(text) and sum(c.isdigit() for c in text) < 5 and text.count("\n") <= 2)


def style_guide(texts: list[str]) -> str:
    """Egasining xabarlaridan raqamli uslub belgilari."""
    if not texts:
        return ""
    lens = sorted(len(t) for t in texts)
    median = lens[len(lens) // 2]
    upper = sum(t[:1].isupper() for t in texts) / len(texts)
    period = sum(t.rstrip()[-1:] == "." for t in texts) / len(texts)
    question = sum(t.rstrip().endswith("?") for t in texts if re.search(r"\b(mi|nima|qachon|qayer|nech)", t.lower()))
    cyr = sum(bool(re.search("[а-яА-Я]", t)) for t in texts) / len(texts)
    emoji = collections.Counter(e for t in texts for e in _EMOJI.findall(t))
    with_emoji = sum(bool(_EMOJI.search(t)) for t in texts) / len(texts)
    words = collections.Counter(w.lower() for t in texts for w in _WORD.findall(t) if len(w) > 1)
    apos = len(re.findall(r"\b\w*[oOgG]['ʻ’‘`]\w*", " ".join(texts)))
    plain = len(re.findall(r"\b(ozi|ozim|boldi|boladi|bomidi|yoq|kop|togri|soz|bosa|bolsa|qoyib|korishamiz|ozbek)\b",
                           " ".join(texts).lower()))
    lines = [
        f"- Xabar uzunligi: odatda {median} belgi atrofida, juda qisqa. Uzun gapni bir necha qisqa xabarga bo'ladi.",
        f"- Katta harf bilan boshlaydi: {round(upper * 100)}% hollarda. Oxiriga nuqta deyarli qo'ymaydi ({round(period * 100)}%).",
        f"- Savol belgisini {'kam' if question < len(texts) * 0.05 else 'odatdagidek'} qo'yadi.",
        "- Tutuq belgisi: " + ("ko'pincha tashlab yozadi (ozi, boldi, yoq)" if plain > apos * 1.5 else
                               "goh qo'yadi, goh tashlab yozadi (o'zi / ozi)" if plain > apos / 1.5 else
                               "odatda qo'yadi (o'zi, bo'ldi)") + ".",
        f"- Kirill yozuvi: {round(cyr * 100)}% xabarda (asosan lotin).",
        f"- Smayl: {round(with_emoji * 100)}% xabarda; eng ko'p: {' '.join(e for e, _ in emoji.most_common(5)) or 'yo`q'}.",
        f"- Ko'p ishlatadigan so'zlari: {', '.join(w for w, _ in words.most_common(40))}.",
    ]
    return "\n".join(lines)


def build(folder: Path, owner: str | None, count: int = 80, seed: int = 7):
    chats = [read_export(p) for p in sorted(folder.iterdir()) if p.is_dir() and any(p.glob("messages*.html"))]
    owner = owner or guess_owner(chats)
    per_chat: dict[str, list[str]] = {}
    all_texts: list[str] = []
    for title, msgs in chats:
        mine = [t for s, t in msgs if s == owner]
        all_texts += mine
        uniq = list(dict.fromkeys(t.replace("\n", " / ") for t in mine if good_sample(t)))
        per_chat[title] = uniq
    rng = random.Random(seed)
    samples: list[str] = []
    # Har chatdan teng ulush; kam chiqqan chatning qolgan ulushi boshqalarga o'tadi
    chats_left = [t for t in per_chat.values() if t]
    for texts in chats_left:
        rng.shuffle(texts)
    for i, texts in enumerate(sorted(chats_left, key=len)):
        quota = (count - len(samples)) // (len(chats_left) - i)
        samples += texts[:quota]
    rng.shuffle(samples)
    return owner, samples[:count], style_guide([t for t in all_texts if is_chat(t)]), \
        {t: len(m) for t, m in per_chat.items()}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder", nargs="?", default="Char_History")
    ap.add_argument("--owner", help="Eksportdagi sizning ismingiz (bo'lmasa avtomatik topiladi)")
    ap.add_argument("--count", type=int, default=80)
    ap.add_argument("--db", default=str(Path(os.getenv("DATA_DIR") or "data") / "assistant.db"))
    args = ap.parse_args()
    owner, samples, guide, stats = build(Path(args.folder), args.owner, args.count)
    if not samples:
        raise SystemExit(f"{args.folder} ichida sizning xabarlaringiz topilmadi.")
    from .db import Store
    store = Store(args.db)
    store.set_memory("style_samples_export", "\n".join(f'- "{s}"' for s in samples))
    store.set_memory("style_guide", guide)
    print(f"Egasi: {owner}. Chatlar: {', '.join(f'{k} ({v})' for k, v in stats.items())}")
    print(f"{len(samples)} ta namuna va uslub qo'llanmasi saqlandi.\n\n{guide}")


if __name__ == "__main__":
    main()
