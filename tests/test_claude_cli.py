"""Claude Code CLI orqali chaqirish: soxta `claude` dasturi bilan."""
import asyncio
import json
import os
import stat
import sys
import textwrap
from pathlib import Path

import pytest

from assistant.claude_cli import ClaudeCLI, CLIAuthError, CLIError, CLILimitError, build_env, classify_failure
from assistant.llm import Claude, ClaudeError, ClaudeLimitError

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="soxta claude skripti POSIX uchun")

FAKE = textwrap.dedent('''\
    #!{python}
    import json, os, sys
    mode = os.environ.get("FAKE_MODE", "ok")
    argv = sys.argv[1:]
    stdin = sys.stdin.read()
    sysfile = argv[argv.index("--system-prompt-file") + 1]
    record = {{"argv": argv, "stdin": stdin, "system": open(sysfile).read(),
              "mode": oct(os.stat(sysfile).st_mode & 0o777), "cwd": os.getcwd(),
              "env": {{k: v for k, v in os.environ.items() if k.startswith(("ANTHROPIC", "CLAUDE", "TELEGRAM"))}}}}
    open(os.environ["FAKE_LOG"], "w").write(json.dumps(record))
    def result(**kw):
        base = {{"type": "result", "subtype": "success", "is_error": False}}
        base.update(kw)
        print(json.dumps({{"type": "system", "subtype": "init"}}))
        print(json.dumps(base))
    if mode == "ok":
        result(result="  salom  ")
    elif mode == "json":
        result(result="", structured_output={{"ok": True}})
    elif mode == "fenced":
        result(result="```json\\n{{\\"ok\\": true}}\\n```")
    elif mode == "limit":
        result(is_error=True, result="Claude AI usage limit reached|1760000000")
    elif mode == "auth":
        result(is_error=True, result="Invalid API key · token " + os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", ""))
    elif mode == "crash":
        sys.stderr.write("boom")
        sys.exit(3)
    elif mode == "sleep":
        import time; time.sleep(30)
''')
TOKEN = "sk-ant-oat01-" + "x" * 50


@pytest.fixture
def fake(tmp_path, monkeypatch):
    path = tmp_path / "claude"
    path.write_text(FAKE.format(python=sys.executable))
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "log.json"
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-secret")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")

    def run(mode, content="Salom, $(touch hacked)", schema=None, token=TOKEN, timeout=20):
        monkeypatch.setenv("FAKE_MODE", mode)
        cli = ClaudeCLI(str(path), workdir=tmp_path / "run", effort="low", timeout=timeout, oauth_token=token)
        out = asyncio.run(cli.call("SYSTEM PROFIL", content, schema))
        return out, json.loads(log.read_text())
    return run


def test_text_goes_via_stdin_and_env_is_clean(fake, tmp_path):
    out, rec = fake("ok")
    assert out == "salom"
    assert "Salom" not in " ".join(rec["argv"]) and "SYSTEM PROFIL" not in " ".join(rec["argv"])
    event = json.loads(rec["stdin"])
    assert event["message"]["content"][0]["text"] == "Salom, $(touch hacked)"
    assert not (tmp_path / "run" / "hacked").exists()
    assert rec["system"] == "SYSTEM PROFIL" and rec["mode"] == "0o600"
    assert list((tmp_path / "run").iterdir()) == []  # vaqtinchalik fayl o'chirildi
    for flag in ("--safe-mode", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in rec["argv"]
    assert rec["argv"][rec["argv"].index("--tools") + 1] == ""
    assert "--bare" not in rec["argv"]
    assert not any(k.startswith("ANTHROPIC") for k in rec["env"]) and "TELEGRAM_BOT_TOKEN" not in rec["env"]
    assert rec["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == TOKEN


def test_structured_output_and_fences(fake):
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    out, rec = fake("json", schema=schema)
    assert out == {"ok": True} and "--json-schema" in rec["argv"]


def test_errors_are_classified_and_token_hidden(fake):
    with pytest.raises(CLILimitError):
        fake("limit")
    with pytest.raises(CLIAuthError) as e:
        fake("auth")
    assert TOKEN not in str(e.value) and "setup-token" in str(e.value)
    with pytest.raises(CLIError):
        fake("crash")
    with pytest.raises(CLIError, match="javob bermadi"):
        fake("sleep", timeout=1)


def test_images_go_as_content_blocks(fake):
    blocks = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}},
              {"type": "text", "text": "nima bor?"}]
    _, rec = fake("ok", content=blocks)
    assert json.loads(rec["stdin"])["message"]["content"] == blocks


def test_llm_uses_cli_backend(fake, tmp_path, monkeypatch):
    path = tmp_path / "claude"
    for mode, expect in (("json", {"ok": True}), ("fenced", {"ok": True})):
        monkeypatch.setenv("FAKE_MODE", mode)
        claude = Claude(None, "claude-opus-5-5", "low",
                        cli=ClaudeCLI(str(path), workdir=tmp_path / "run", effort="low", oauth_token=TOKEN))
        assert claude.client is None
        assert asyncio.run(claude._json("s", "u", {"type": "object"})) == expect
    monkeypatch.setenv("FAKE_MODE", "limit")
    with pytest.raises(ClaudeLimitError):
        asyncio.run(claude._call("s", "u"))
    monkeypatch.setenv("FAKE_MODE", "crash")
    with pytest.raises(ClaudeError):
        asyncio.run(claude._call("s", "u"))


def test_classify_and_build_env(monkeypatch):
    assert isinstance(classify_failure("x", 429), CLILimitError)
    assert isinstance(classify_failure("You've hit your limit · resets 3pm"), CLILimitError)
    assert isinstance(classify_failure("Not logged in · Please run /login"), CLIAuthError)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "parent")
    env = build_env(None)
    assert "ANTHROPIC_API_KEY" not in env and "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] == "1"
    assert repr(ClaudeCLI("claude", workdir=Path("."), oauth_token=TOKEN)).find("sk-ant") == -1


def test_config_token_rules(monkeypatch, tmp_path):
    from assistant import config
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-api03-zzz")
    with pytest.raises(SystemExit, match="API kalit"):
        config._oauth_token()
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-abc def")
    with pytest.raises(SystemExit):
        config._oauth_token()
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", TOKEN)
    assert config._oauth_token() == TOKEN
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    assert config._oauth_token() is None
    os.environ.pop("CLAUDE_BACKEND", None)


def test_find_claude_ignores_missing_configured_path(monkeypatch, tmp_path):
    from assistant import claude_cli
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert claude_cli.find_claude(r"C:\Users\user\.local\bin\claude.exe") == str(fake)
    assert claude_cli.find_claude(str(fake)) == str(fake)
