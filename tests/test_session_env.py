from telethon.sessions import StringSession

from assistant.config import load_settings
from assistant.redaction import redact, register_settings

ENV = {
    "TELEGRAM_API_ID": "1", "TELEGRAM_API_HASH": "h" * 32, "TELEGRAM_PHONE": "+1000",
    "ANTHROPIC_API_KEY": "x", "ELEVENLABS_API_KEY": "y",
}


def test_telegram_session_from_env(monkeypatch, tmp_path):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("STT_PROVIDER", "elevenlabs")
    value = StringSession.save(StringSession())  # bo'sh, lekin to'g'ri format
    monkeypatch.setenv("TELEGRAM_SESSION", "fake-session-string-abc")
    s = load_settings(str(tmp_path / "none.env"))
    assert s.telegram_session == "fake-session-string-abc"
    assert "fake-session" not in repr(s)
    register_settings(s)
    assert "fake-session-string-abc" not in redact("log: fake-session-string-abc")
    assert isinstance(value, str)


def test_no_session_env(monkeypatch, tmp_path):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("STT_PROVIDER", "elevenlabs")
    monkeypatch.delenv("TELEGRAM_SESSION", raising=False)
    assert load_settings(str(tmp_path / "none.env")).telegram_session is None
