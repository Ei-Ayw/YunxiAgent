from backend.core import langfuse


def test_resolve_sample_rate_uses_settings_when_env_missing(monkeypatch):
    monkeypatch.delenv("LANGFUSE_SAMPLE_RATE", raising=False)
    monkeypatch.setattr(langfuse.settings, "LANGFUSE_SAMPLE_RATE", 0.25, raising=False)

    assert langfuse._resolve_sample_rate() == 0.25


def test_resolve_sample_rate_keeps_zero_from_settings(monkeypatch):
    monkeypatch.delenv("LANGFUSE_SAMPLE_RATE", raising=False)
    monkeypatch.setattr(langfuse.settings, "LANGFUSE_SAMPLE_RATE", 0.0, raising=False)

    assert langfuse._resolve_sample_rate() == 0.0


def test_init_langfuse_disables_when_sample_rate_zero(monkeypatch):
    monkeypatch.setenv("LANGFUSE_SAMPLE_RATE", "0")
    monkeypatch.setattr(langfuse.settings, "LANGFUSE_PUBLIC_KEY", "pk", raising=False)
    monkeypatch.setattr(langfuse.settings, "LANGFUSE_SECRET_KEY", "sk", raising=False)
    monkeypatch.setattr(langfuse.settings, "LANGFUSE_HOST", "https://example.com", raising=False)
    monkeypatch.setattr(langfuse, "_ENABLED", True)
    monkeypatch.setattr(langfuse, "_client", object())

    langfuse.init_langfuse()

    assert langfuse.is_enabled() is False
    assert langfuse._client is None
