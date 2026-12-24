"""Claude Code CLI (`claude -p`) orqali Claude'ni chaqirish: API kalit o'rniga Claude obunangiz ishlatiladi.

Har bir so'rov alohida `claude -p` jarayoni. Shell ishlatilmaydi, matn faqat stdin orqali boradi,
system prompt vaqtinchalik faylda (buyruq qatorida ko'rinmaydi). Asboblar, MCP, plaginlar, hooklar,
CLAUDE.md va sessiya saqlash o'chirilgan: model faqat matn yozadi.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ISOLATION_SETTINGS = {"disableAllHooks": True}
# Bola jarayonga o'tmasligi kerak bo'lgan o'zgaruvchilar (API kalit bo'lsa, CLI obuna o'rniga uni ishlatib qo'yadi)
_DROP_PREFIXES = ("ANTHROPIC_",)
_DROP_NAMES = {
    "TELEGRAM_BOT_TOKEN", "BOT_TOKEN", "TELEGRAM_API_HASH", "ELEVENLABS_API_KEY", "GEMINI_API_KEY",
    "TELEGRAM_SESSION", "TELEGRAM_PHONE", "INSTAGRAM_ACCESS_TOKEN",
    "ICLOUD_APP_PASSWORD", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SIMPLE",
}
_LIMIT = re.compile(r"usage limit|hit your (usage )?limit|limit reached|rate[ _-]?limit|out of (extra )?usage|quota",
                    re.I)
_AUTH = re.compile(r"not logged in|/login|invalid api key|authenticat|unauthori[sz]ed|oauth token|not signed in", re.I)


class CLIError(RuntimeError):
    pass


class CLILimitError(CLIError):
    pass


class CLIAuthError(CLIError):
    pass


def find_claude(configured: str | None = None) -> str | None:
    if configured:
        # Masalan kompyuterdagi .env serverga ko'chirilganda Windows yo'li qolib ketadi:
        # mavjud bo'lmasa, e'tiborsiz qoldirib, o'zimiz qidiramiz.
        found = shutil.which(configured)
        if found or Path(configured).is_file():
            return found or configured
        log.warning("CLAUDE_BIN=%s topilmadi, `claude` ni o'zim qidiraman", configured)
    found = shutil.which("claude")
    if found:
        return found
    home = Path.home()
    for p in (home / ".local" / "bin" / "claude.exe", home / ".local" / "bin" / "claude",
              home / "AppData" / "Roaming" / "npm" / "claude.cmd"):
        if p.exists():
            return str(p)
    return None


def _private(name: str) -> bool:
    name = name.rpartition("__")[2]  # RAMZIDDIN__TELEGRAM_SESSION -> TELEGRAM_SESSION
    return name.startswith(_DROP_PREFIXES) or name in _DROP_NAMES


def build_env(oauth_token: str | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not _private(k)}
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] = "1"
    env["DISABLE_AUTOUPDATER"] = "1"
    if oauth_token:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = oauth_token
    return env


def classify_failure(message: str, status: int | None = None) -> CLIError:
    text = (message or "").strip()
    if status == 429 or _LIMIT.search(text):
        return CLILimitError(f"Claude obunasi limiti tugadi: {text[:200]}")
    if status in (401, 403) or _AUTH.search(text):
        return CLIAuthError(
            "Claude CLI kirish qilinmagan yoki token eskirgan. Terminalda `claude setup-token` ni ishga tushirib, "
            f"chiqqan tokenni .env dagi CLAUDE_CODE_OAUTH_TOKEN ga qo'ying. CLI dedi: {text[:300]}"
        )
    return CLIError(f"Claude CLI xatosi: {text[:500] or 'nomaʼlum'}")


def parse_stream(stdout: str, stderr: str, returncode: int | None) -> Any:
    """stream-json chiqishidan yakuniy natijani oladi: matn yoki structured_output."""
    result = None
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "result":
            result = event
    if result is None:
        raise classify_failure(stderr.strip() or stdout.strip()[-500:] or f"chiqish kodi {returncode}")
    if result.get("is_error") or result.get("subtype") not in (None, "success"):
        raise classify_failure(f"{result.get('result') or ''} {stderr}".strip(), result.get("api_error_status"))
    if result.get("structured_output") is not None:
        return result["structured_output"]
    text = (result.get("result") or "").strip()
    if not text:
        raise CLIError("Claude CLI bo'sh javob qaytardi.")
    return text


def _user_event(content) -> bytes:
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    event = {"type": "user", "message": {"role": "user", "content": content}}
    return (json.dumps(event, ensure_ascii=False) + "\n").encode()


class ClaudeCLI:
    def __init__(self, claude_bin: str | None, *, workdir: Path, model: str = "", effort: str = "medium",
                 timeout: int = 180, oauth_token: str | None = None, max_parallel: int = 2):
        self.claude_bin = find_claude(claude_bin)
        self.workdir = Path(workdir)
        self.model = model
        self.effort = effort
        self.timeout = timeout
        self._token = oauth_token
        self._sem = asyncio.Semaphore(max_parallel)
        log.info("Claude CLI: %s", self.claude_bin or "topilmadi")

    def __repr__(self) -> str:  # token logga tushmasin
        return f"ClaudeCLI(bin={self.claude_bin!r}, model={self.model!r}, effort={self.effort!r})"

    def command(self, system_file: str, schema: dict | None) -> list[str]:
        cmd = [
            self.claude_bin or "claude", "-p",
            "--safe-mode",
            "--settings", json.dumps(ISOLATION_SETTINGS),
            "--tools", "",
            "--strict-mcp-config",
            "--setting-sources", "",
            "--disable-slash-commands",
            "--no-session-persistence",
            "--system-prompt-file", system_file,
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--verbose",
            "--effort", self.effort,
        ]
        if self.model:
            cmd += ["--model", self.model]
        if schema is not None:
            cmd += ["--json-schema", json.dumps(schema, ensure_ascii=False)]
        return cmd

    async def call(self, system: str, content, schema: dict | None = None, timeout: int | None = None) -> Any:
        if not self.claude_bin:
            raise CLIError("`claude` dasturi topilmadi. Claude Code'ni o'rnating yoki .env da CLAUDE_BIN ni yozing.")
        self.workdir.mkdir(parents=True, exist_ok=True)
        fd, system_file = tempfile.mkstemp(prefix="sys-", suffix=".txt", dir=self.workdir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(system)
            async with self._sem:
                return await self._run(self.command(system_file, schema), _user_event(content), timeout or self.timeout)
        finally:
            try:
                os.unlink(system_file)
            except OSError:
                pass

    async def _run(self, cmd: list[str], stdin: bytes, timeout: int) -> Any:
        kwargs: dict[str, Any] = {}
        if sys.platform != "win32":
            kwargs["start_new_session"] = True
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, cwd=str(self.workdir), env=build_env(self._token), **kwargs,
            )
        except FileNotFoundError as e:
            raise CLIError(f"`claude` dasturi topilmadi: {self.claude_bin}") from e
        try:
            out, err = await asyncio.wait_for(proc.communicate(stdin), timeout=timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError) as e:
            self._kill(proc)
            if isinstance(e, asyncio.CancelledError):
                raise
            raise CLIError(f"Claude CLI {timeout} soniyada javob bermadi.") from e
        stdout = self._hide(out.decode("utf-8", "replace"))
        stderr = self._hide(err.decode("utf-8", "replace"))
        return parse_stream(stdout, stderr, proc.returncode)

    def _hide(self, text: str) -> str:
        return text.replace(self._token, "[REDACTED]") if self._token else text

    @staticmethod
    def _kill(proc) -> None:
        try:
            if sys.platform != "win32":
                os.killpg(proc.pid, 9)
            else:
                proc.kill()
        except (ProcessLookupError, OSError):
            pass
