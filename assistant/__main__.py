import asyncio
import logging

from . import redaction
from .app import Assistant
from .config import load_settings


async def _run() -> None:
    settings = load_settings()
    redaction.register_settings(settings)
    # Telethon mijozlari ishlayotgan event loop ichida yaratilishi kerak
    await Assistant(settings).run_forever()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    redaction.install_log_redaction()
    asyncio.run(_run())


if __name__ == "__main__":
    main()
