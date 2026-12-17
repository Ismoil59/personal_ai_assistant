"""Qabul qiluvchini (shaxs yoki guruh) egasining kontaktlari va dialoglari orasidan topish."""
from __future__ import annotations

import difflib
import re
import time
from dataclasses import dataclass

from telethon import TelegramClient, functions, utils
from telethon.tl.types import User

# Kirill -> lotin (o'zbekcha) — "Алишер" va "Alisher" bir xil topilishi uchun
_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "x", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh",
    "ъ": "", "ы": "i", "ь": "", "э": "e", "ю": "yu", "я": "ya", "ў": "o", "қ": "q", "ғ": "g",
    "ҳ": "h",
}
# O'zbekcha qo'shimchalar: "Alisherga", "Alisherni", "Alisherdan" ...
_SUFFIXES = ("ga", "ka", "qa", "ni", "ning", "dan", "da", "ham", "akaga", "opaga", "aka", "opa", "jon")


def normalize(text: str) -> str:
    text = text.lower().strip().lstrip("@")
    text = "".join(_CYR.get(ch, ch) for ch in text)
    text = re.sub(r"[`'ʻʼ‘’]", "", text)
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _strip_suffix(word: str) -> str:
    for suf in sorted(_SUFFIXES, key=len, reverse=True):
        if word.endswith(suf) and len(word) - len(suf) >= 3:
            return word[: -len(suf)]
    return word


@dataclass
class Candidate:
    peer_id: int
    name: str
    username: str | None
    kind: str  # user | group | channel
    is_contact: bool
    score: float = 0.0

    def label(self) -> str:
        extra = f" (@{self.username})" if self.username else ""
        kind = {"user": "", "group": " [guruh]", "channel": " [kanal]"}[self.kind]
        return f"{self.name}{extra}{kind}"


def score_candidate(query: str, cand: Candidate) -> float:
    q = normalize(query)
    if not q:
        return 0.0
    q_words = [_strip_suffix(w) for w in q.split()]
    q_join = " ".join(q_words)
    fields = [normalize(cand.name)]
    if cand.username:
        fields.append(normalize(cand.username))
    best = 0.0
    for f in fields:
        if not f:
            continue
        if f == q_join or f == q:
            best = max(best, 1.0)
            continue
        f_words = f.split()
        # Har bir so'rov so'zi nomdagi biror so'zning boshlanishi bo'lsa — kuchli moslik
        if all(any(fw.startswith(qw) for fw in f_words) for qw in q_words):
            best = max(best, 0.9)
        ratio = difflib.SequenceMatcher(None, q_join, f).ratio()
        word_ratio = max(
            (difflib.SequenceMatcher(None, qw, fw).ratio() for qw in q_words for fw in f_words),
            default=0.0,
        )
        best = max(best, ratio, word_ratio * 0.85)
    if cand.is_contact:
        best += 0.05
    return min(best, 1.0)


class Directory:
    def __init__(self, client: TelegramClient):
        self.client = client
        self._cache: list[Candidate] | None = None
        self._recent: list[str] = []
        self._loaded_at = 0.0

    async def refresh(self) -> None:
        cands: dict[int, Candidate] = {}
        recent: list[str] = []
        contacts = await self.client(functions.contacts.GetContactsRequest(hash=0))
        for u in getattr(contacts, "users", []):
            if isinstance(u, User) and not u.bot and not u.is_self:
                cands[u.id] = Candidate(u.id, utils.get_display_name(u), u.username, "user", True)
        async for d in self.client.iter_dialogs(limit=500):
            ent = d.entity
            pid = utils.get_peer_id(ent)
            if d.name and (d.is_group or (isinstance(ent, User) and not ent.bot and not ent.is_self)):
                recent.append(d.name)
            if isinstance(ent, User):
                if ent.bot or ent.is_self or ent.id in cands:
                    continue
                cands[ent.id] = Candidate(ent.id, d.name, ent.username, "user", bool(ent.contact))
            else:
                kind = "channel" if d.is_channel and not d.is_group else "group"
                cands[pid] = Candidate(pid, d.name, getattr(ent, "username", None), kind, False)
        self._cache = list(cands.values())
        self._recent = recent
        self._loaded_at = time.monotonic()

    async def recent_names(self, limit: int = 70) -> list[str]:
        """Oxirgi yozishilgan odam va guruhlar: ismlarni ovozdan to'g'ri tanish uchun."""
        if self._cache is None or time.monotonic() - self._loaded_at > 1800:
            await self.refresh()
        return list(dict.fromkeys(self._recent))[:limit]

    async def search(self, query: str, limit: int = 5) -> list[Candidate]:
        if self._cache is None:
            await self.refresh()
        assert self._cache is not None
        # Nomi aynan mos (shu jumladan "." kabi belgili guruh nomlari)
        exact = [c for c in self._cache if c.name.strip().lower() == query.strip().lower()]
        if len(exact) == 1:
            return [Candidate(**{**exact[0].__dict__, "score": 1.0})]
        scored = []
        for c in self._cache:
            s = score_candidate(query, c)
            if s >= 0.55:
                scored.append(Candidate(**{**c.__dict__, "score": s}))
        scored.sort(key=lambda c: c.score, reverse=True)
        return scored[:limit]

    @staticmethod
    def is_confident(results: list[Candidate]) -> bool:
        if not results:
            return False
        if len(results) == 1:
            return results[0].score >= 0.75
        return results[0].score >= 0.85 and results[0].score - results[1].score >= 0.1
