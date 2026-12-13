import asyncio
import logging

from .app import Assistant
from .config import load_settings


async def _run() -> None:
    settings = load_settings()
    # Telethon mijozlari ishlayotgan event loop ichida yaratilishi kerak
    await Assistant(settings).run_forever()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    asyncio.run(_run())


if __name__ == "__main__":
    main()
