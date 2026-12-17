"""Claude ulanishini tekshirish: python -m assistant.check_claude"""
from __future__ import annotations

import asyncio
import sys

from . import redaction
from .claude_cli import ClaudeCLI
from .config import load_settings
from .llm import Claude, ClaudeError


async def _check() -> int:
    s = load_settings()
    redaction.register_settings(s)
    cli = None
    if s.claude_backend == "cli":
        cli = ClaudeCLI(s.claude_bin, workdir=s.data_dir / "claude-run", model=s.claude_model,
                        effort="low", timeout=s.claude_timeout, oauth_token=s.claude_oauth_token)
        print(f"Usul: CLI ({cli.claude_bin or '`claude` topilmadi'}), "
              f"{'token .env dan' if s.claude_oauth_token else 'kompyuterdagi claude login'}")
    else:
        print("Usul: API kalit (ANTHROPIC_API_KEY)")
    claude = Claude(s.anthropic_api_key, s.claude_model, "low", cli=cli)
    try:
        text = await claude._call("Faqat bitta so'z bilan javob bering.", "Salom deng.")
        data = await claude._json("JSON qaytaring.", "ok=true qiling.",
                                  {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
                                   "additionalProperties": False})
    except ClaudeError as e:
        print("❌", redaction.redact(str(e)))
        return 1
    print("✅ Matn:", text)
    print("✅ JSON:", data)
    return 0


def main() -> None:
    sys.exit(asyncio.run(_check()))


if __name__ == "__main__":
    main()
