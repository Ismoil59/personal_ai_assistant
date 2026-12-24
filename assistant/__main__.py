import asyncio
import logging

from . import redaction
from .accounts import Accounts
from .app import AccountError, Assistant
from .config import extra_accounts, load_accounts
from .logctx import AccountFilter


async def _run() -> None:
    accounts = load_accounts()
    for settings in accounts:
        redaction.register_settings(settings)
    # Telethon mijozlari ishlayotgan event loop ichida yaratilishi kerak
    if extra_accounts():
        await Accounts(accounts).run_forever()
    else:
        try:
            await Assistant(accounts[0]).run_forever()
        except AccountError as e:
            raise SystemExit(str(e)) from None


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(account)s%(message)s")
    for handler in logging.getLogger().handlers:
        handler.addFilter(AccountFilter())
    logging.getLogger("telethon").setLevel(logging.WARNING)
    redaction.install_log_redaction()
    asyncio.run(_run())


if __name__ == "__main__":
    main()
