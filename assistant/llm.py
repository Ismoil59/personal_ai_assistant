"""Claude bilan ishlash: buyruqni tushunish, xabar yozish, sifat nazorati, savollarga javob."""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

import anthropic

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"

INTENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": [
                "assign_task",      # kimgadir vazifa berish
                "personal_task",    # egasining o'ziga eslatma / vazifa
                "list_tasks",       # vazifalar ro'yxati (bugun/ertaga/hammasi)
                "worker_history",   # ishchiga oxirgi berilgan vazifalar
                "complete_task",    # vazifani bajarildi deb belgilash
                "cancel_task",      # vazifani bekor qilish
                "question",         # oddiy savol
                "unclear",          # tushunarsiz -> aniqlashtiruvchi savol
            ],
        },
        "recipient_query": {
            "type": "string",
            "description": "Kimga (ism, familiya, @username yoki guruh nomi). Bo'lmasa bo'sh satr.",
        },
        "task": {"type": "string", "description": "Vazifaning to'liq mazmuni. Bo'lmasa bo'sh satr."},
        "due_date": {"type": "string", "description": "YYYY-MM-DD yoki bo'sh satr"},
        "due_time": {"type": "string", "description": "HH:MM (24 soat) yoki bo'sh satr"},
        "list_scope": {"type": "string", "enum": ["today", "tomorrow", "all", ""]},
        "task_id": {"type": "integer", "description": "Vazifa raqami (#12 -> 12). Bo'lmasa 0."},
        "reply": {
            "type": "string",
            "description": "question/unclear uchun egaga javob (egasi yozgan tilda). Boshqa holatda bo'sh.",
        },
    },
    "required": [
        "action", "recipient_query", "task", "due_date", "due_time", "list_scope", "task_id", "reply",
    ],
    "additionalProperties": False,
}

COMPOSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "language": {"type": "string", "description": "ISO kod: uz, uz-cyrl, ru, en, ..."},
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

INTENT_SYSTEM = """Siz Telegram foydalanuvchisining (egasining) shaxsiy yordamchisisiz.
Egasi sizga matn yoki ovozli xabar (matnga o'girilgan) yuboradi. Uning niyatini aniqlang.

Qoidalar:
- Agar egasi kimgadir (ishchi, hamkasb, guruh) biror ish topshirsa -> assign_task.
  recipient_query ga faqat ism/guruh nomini yozing (masalan "Alisher", "Sotuv bo'limi").
- Agar egasi o'zi uchun eslatma so'rasa ("menga eslat", "ertaga bankka borishim kerak") -> personal_task.
- Sana/vaqt nisbiy bo'lsa ("ertaga", "dushanba", "soat 3 da", "kechqurun") ularni
  joriy vaqtga nisbatan aniq YYYY-MM-DD va HH:MM ga aylantiring. Vaqt aytilmagan bo'lsa due_time bo'sh.
  "Soat 3" kabi noaniq vaqtlarni ish vaqtiga mos (15:00) talqin qiling.
  Sana umuman aytilmagan vazifa uchun due_date bo'sh qoldiring.
- "Alisherga oxirgi nima vazifalar berilgan?" -> worker_history.
- "Bugungi/ertangi vazifalar" -> list_tasks.
- "#5 bajarildi" -> complete_task, task_id=5.
- Boshqa savollarga -> question, reply maydoniga qisqa va aniq javob yozing.
- Mavjud ochiq vazifalar ro'yxati kontekst sifatida beriladi.
"""

COMPOSE_SYSTEM = """Siz egasining nomidan Telegram'da ishchiga vazifa xabarini yozasiz.
Xabar egasining o'zi yozgandek bo'lishi kerak: birinchi shaxsda, tabiiy, qisqa, hurmatli.
Sun'iy intellekt yoki yordamchi haqida hech narsa demang.

TIL QOIDASI (muhim): avval berilgan chat tarixini o'qing. Shu chatda avval qaysi tilda
(va qaysi yozuvda: lotin yoki kirill) yozishilgan bo'lsa, xabarni o'sha tilda yozing.
Murojaat uslubini ham (sen/siz, ism bilan murojaat) tarixdagidek saqlang.
Tarix bo'sh bo'lsa, standart tildan foydalaning.

Xabar ovozli xabarga aylantirilishi mumkin, shuning uchun emoji, jadval yoki markdown ishlatmang.
Muddat bo'lsa, uni aniq ayting (masalan "ertaga soat 15:00 gacha")."""

QC_SYSTEM = """Siz chiquvchi xabarlar sifat nazoratchisisiz. Tekshiring:
1. Xabar vazifani to'liq va to'g'ri yetkazadimi (muddat, kim, nima)?
2. Til va yozuv chat tarixidagi til bilan mosmi?
3. Grammatika, imlo, hurmat va ohang to'g'rimi?
4. Xabarda AI/yordamchi haqida ishora, ichki izoh yoki keraksiz narsa yo'qmi?
5. Ovozli o'qish uchun qulaymi (emoji, markdown yo'q)?
Kamchilik bo'lsa, tuzatilgan variantni final_message ga yozing va approved=false qiling,
agar tuzatish mumkin bo'lsa approved ni true qilib, tuzatilgan matnni bering.
Vazifa ma'nosini o'zgartirib bo'lmaydigan jiddiy muammo bo'lsa approved=false."""

ANSWER_SYSTEM = """Siz egasining shaxsiy yordamchisisiz. Savollarga qisqa, aniq va foydali javob bering.
Egasi qaysi tilda yozsa, o'sha tilda javob bering."""


class ClaudeError(RuntimeError):
    pass


class Claude:
    def __init__(self, api_key: str, model: str, effort: str = "medium"):
        self.client = anthropic.AsyncAnthropic(api_key=api_key)
        self.model = model
        self.effort = effort

    async def _call(
        self,
        system: str,
        user: str,
        schema: dict[str, Any] | None = None,
        max_tokens: int = 4000,
    ) -> str:
        output_config: dict[str, Any] = {"effort": self.effort}
        if schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        try:
            resp = await self.client.beta.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config=output_config,
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as e:
            raise ClaudeError(
                "Claude API kaliti noto'g'ri yoki muddati o'tgan. .env dagi ANTHROPIC_API_KEY ni tekshiring."
            ) from e
        except anthropic.RateLimitError as e:
            raise ClaudeError("Claude API limiti tugadi, birozdan keyin urinib ko'ring.") from e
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

    async def _json(self, system: str, user: str, schema: dict[str, Any], max_tokens: int = 4000) -> dict:
        text = await self._call(system, user, schema, max_tokens)
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise ClaudeError("Claude javobini o'qib bo'lmadi.") from e

    async def parse_command(self, text: str, now: datetime, open_tasks_summary: str) -> dict:
        user = (
            f"Joriy vaqt: {now.strftime('%Y-%m-%d %H:%M')} ({now.strftime('%A')}), vaqt zonasi {now.tzinfo}.\n"
            f"Ochiq vazifalar:\n{open_tasks_summary or '(yo`q)'}\n\n"
            f"Egasining xabari:\n<<<\n{text}\n>>>"
        )
        return await self._json(INTENT_SYSTEM, user, INTENT_SCHEMA, 2000)

    async def compose_task_message(
        self,
        *,
        task: str,
        recipient_name: str,
        due_label: str,
        chat_history: str,
        default_language: str,
        owner_name: str,
    ) -> dict:
        user = (
            f"Egasining ismi: {owner_name}\n"
            f"Qabul qiluvchi: {recipient_name}\n"
            f"Vazifa: {task}\n"
            f"Muddat: {due_label or 'ko`rsatilmagan'}\n"
            f"Standart til: {default_language}\n\n"
            f"Chat tarixi (eskidan yangiga, 'Men' = egasi):\n{chat_history or '(tarix yo`q)'}"
        )
        return await self._json(COMPOSE_SYSTEM, user, COMPOSE_SCHEMA, 2000)

    async def quality_check(self, *, message: str, task: str, due_label: str, chat_history: str) -> dict:
        user = (
            f"Asl vazifa: {task}\nMuddat: {due_label or 'ko`rsatilmagan'}\n\n"
            f"Chat tarixidan parcha:\n{chat_history[-3000:] or '(tarix yo`q)'}\n\n"
            f"Yuboriladigan xabar:\n<<<\n{message}\n>>>"
        )
        return await self._json(QC_SYSTEM, user, QC_SCHEMA, 2000)

    async def compose_reminder(self, *, task: str, due_label: str, chat_history: str, default_language: str) -> str:
        data = await self._json(
            COMPOSE_SYSTEM,
            (
                "Bu yangi vazifa emas, balki avval berilgan vazifa haqida qisqa ESLATMA.\n"
                f"Vazifa: {task}\nMuddat: {due_label}\nStandart til: {default_language}\n\n"
                f"Chat tarixi:\n{chat_history or '(tarix yo`q)'}"
            ),
            COMPOSE_SCHEMA,
            1000,
        )
        return data["message"]

    async def answer(self, question: str, context: str = "") -> str:
        user = f"Kontekst:\n{context}\n\nSavol: {question}" if context else question
        return await self._call(ANSWER_SYSTEM, user, None, 4000)
