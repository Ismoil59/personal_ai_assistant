"""Bir nechta akkaunt bitta jarayonda ishlaganda log qatori qaysi akkauntniki ekanini ko'rsatadi."""
from __future__ import annotations

import logging
from contextvars import ContextVar

current_account: ContextVar[str] = ContextVar("current_account", default="")


class AccountFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        name = current_account.get()
        record.account = f"[{name}] " if name else ""
        return True
