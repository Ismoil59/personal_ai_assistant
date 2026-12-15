"""Claude bilan ishlash: buyruqni tushunish, xabar yozish, sifat nazorati, xotira, fayl xulosasi."""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

import anthropic

from . import prompts

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Server tomonidagi zaxira model faqat shu modellarda ishlaydi
_FALLBACK_MODELS = ("claude-fable-5", "claude-opus-5", "claude-sonnet-5-5")

Content = str | list[dict[str, Any]]

INTENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": [
                "assign_task", "personal_task", "list_tasks", "worker_history",
                "complete_task", "cancel_task", "summarize_files", "remember",
                "question", "unclear",
            ],
        },
        "recipient_query": {"type": "string"},
        "task": {"type": "string"},
        "due_date": {"type": "string"},
        "due_time": {"type": "string"},
        "list_scope": {"type": "string", "enum": ["today", "tomorrow", "all", ""]},
        "task_id": {"type": "integer"},
        "file_query": {"type": "string"},
        "file_count": {"type": "integer"},
        "days": {"type": "integer"},
        "memory_fact": {"type": "string"},
        "reply": {"type": "string"},
    },
    "required": [
        "action", "recipient_query", "task", "due_date", "due_time", "list_scope", "task_id",
        "file_query", "file_count", "days", "memory_fact", "reply",
    ],
    "additionalProperties": False,
}

COMPOSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "language": {"type": "string"},
        "message": {"type": "string"},
    },
    "required": ["language", "message"],
    "additionalProperties": False,
}

QC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "approved": {"type": "boolean"},
        "issues": {"type": "array", "items": {"type": "string"}},
        "final_message": {"type": "string"},
    },
    "required": ["approved", "issues", "final_message"],
    "additionalProperties": False,
}


class ClaudeError(RuntimeError):
    pass


def _context_block(profile: str, conversation: str) -> str:
    parts = []
    if profile:
        parts.append(f"<egasi_haqida>\n{profile}\n</egasi_haqida>")
    if conversation:
        parts.append(f"<oxirgi_yozishma>\n{conversation}\n</oxirgi_yozishma>")
    return "\n\n".join(parts)


class Claude:
    def __init__(self, api_key: str, model: str, effort: str = "medium"):
        self.client = anthropic.AsyncAnthropic(api_key=api_key)
        self.model = model
        self.effort = effort

    async def _call(
        self,
        system: str,
        user: Content,
        schema: dict[str, Any] | None = None,
        max_tokens: int = 4000,
    ) -> str:
        output_config: dict[str, Any] = {"effort": self.effort}
        if schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        kwargs: dict[str, Any] = {}
        if self.model.startswith(_FALLBACK_MODELS):
            kwargs = {"betas": [FALLBACK_BETA], "fallbacks": "default"}
        try:
            resp = await self.client.beta.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config=output_config,
                **kwargs,
            )
        except anthropic.AuthenticationError as e:
            raise ClaudeError("Claude API kaliti noto'g'ri yoki muddati o'tgan. .env dagi ANTHROPIC_API_KEY ni tekshiring.") from e
        except anthropic.RateLimitError as e:
            raise ClaudeError("Claude API limiti tugadi, birozdan keyin urinib ko'ring.") from e
        except anthropic.BadRequestError as e:
            raise ClaudeError(f"Claude so'rovni qabul qilmadi: {getattr(e, 'message', e)}") from e
        except anthropic.APIStatusError as e:
            raise ClaudeError(f"Claude API xatosi: {e.status_code}") from e
        except anthropic.APIConnectionError as e:
            raise ClaudeError("Claude API ga ulanib bo'lmadi.") from e

        if resp.stop_reason == "refusal":
            raise ClaudeError("Claude bu so'rovni bajarishdan bosh tortdi.")
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
        if not text:
            raise ClaudeError("Claude bo'sh javob qaytardi.")
        return text

    async def _json(self, system: str, user: Content, schema: dict[str, Any], max_tokens: int = 4000) -> dict:
        text = await self._call(system, user, schema, max_tokens)
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise ClaudeError("Claude javobini o'qib bo'lmadi.") from e

    # ------------------------------------------------------------------ agents
    async def parse_command(
        self, text: str, now: datetime, open_tasks_summary: str, profile: str = "", conversation: str = ""
    ) -> dict:
        user = (
            f"{_context_block(profile, conversation)}\n\n"
            f"Joriy vaqt: {now.strftime('%Y-%m-%d %H:%M')} ({now.strftime('%A')}), vaqt zonasi {now.tzinfo}.\n"
            f"<ochiq_vazifalar>\n{open_tasks_summary or '(yo`q)'}\n</ochiq_vazifalar>\n\n"
            f"<yangi_xabar>\n{text}\n</yangi_xabar>"
        )
        return await self._json(prompts.INTENT_SYSTEM, user, INTENT_SCHEMA, 3000)

    async def compose_task_message(
        self, *, task: str, recipient_name: str, due_label: str, chat_history: str,
        default_language: str, owner_name: str, profile: str = "",
    ) -> dict:
        user = (
            f"{_context_block(profile, '')}\n\n"
            f"Egasining ismi: {owner_name}\nQabul qiluvchi: {recipient_name}\n"
            f"Vazifa: {task}\nMuddat: {due_label or 'ko`rsatilmagan'}\nStandart til: {default_language}\n\n"
            f"<chat_tarixi eskidan_yangiga 'Men'=egasi>\n{chat_history or '(tarix yo`q)'}\n</chat_tarixi>"
        )
        return await self._json(prompts.COMPOSE_SYSTEM, user, COMPOSE_SCHEMA, 2000)

    async def quality_check(
        self, *, message: str, task: str, due_label: str, chat_history: str, profile: str = ""
    ) -> dict:
        user = (
            f"{_context_block(profile, '')}\n\n"
            f"Asl vazifa: {task}\nMuddat: {due_label or 'ko`rsatilmagan'}\n\n"
            f"<chat_tarixi>\n{chat_history[-3000:] or '(tarix yo`q)'}\n</chat_tarixi>\n\n"
            f"<yuboriladigan_xabar>\n{message}\n</yuboriladigan_xabar>"
        )
        return await self._json(prompts.QC_SYSTEM, user, QC_SCHEMA, 2000)

    async def compose_reminder(self, *, task: str, due_label: str, chat_history: str, default_language: str) -> str:
        data = await self._json(
            prompts.COMPOSE_SYSTEM,
            (
                "Bu yangi vazifa emas, balki avval berilgan vazifa haqida qisqa ESLATMA.\n"
                f"Vazifa: {task}\nMuddat: {due_label}\nStandart til: {default_language}\n\n"
                f"<chat_tarixi>\n{chat_history or '(tarix yo`q)'}\n</chat_tarixi>"
            ),
            COMPOSE_SCHEMA,
            1000,
        )
        return data["message"]

    async def answer(self, question: str, profile: str = "", conversation: str = "", extra: str = "") -> str:
        ctx = _context_block(profile, conversation)
        if extra:
            ctx += f"\n\n<qoshimcha>\n{extra}\n</qoshimcha>"
        return await self._call(prompts.ANSWER_SYSTEM, f"{ctx}\n\nSavol: {question}".strip(), None, 4000)

    async def update_profile(self, current: str, new_entries: str) -> str:
        user = (
            f"<joriy_profil>\n{current or '(hali bo`sh)'}\n</joriy_profil>\n\n"
            f"<yangi_yozishmalar>\n{new_entries}\n</yangi_yozishmalar>"
        )
        return await self._call(prompts.PROFILE_SYSTEM, user, None, 3000)

    async def summarize_file(self, *, file_label: str, content: list[dict[str, Any]], language_hint: str) -> str:
        blocks = [*content, {"type": "text", "text": (
            f"Fayl: {file_label}\nXulosani shu tilda yozing: {language_hint}"
        )}]
        return await self._call(prompts.FILE_SUMMARY_SYSTEM, blocks, None, 3000)

    async def summarize_overview(self, *, chat_name: str, summaries: str, language_hint: str, focus: str) -> str:
        user = (
            f"Chat: {chat_name}\nEgasining so'rovi: {focus or 'umumiy xulosa'}\nTil: {language_hint}\n\n"
            f"<fayllar_xulosalari>\n{summaries}\n</fayllar_xulosalari>"
        )
        return await self._call(prompts.FILES_OVERVIEW_SYSTEM, user, None, 3000)
