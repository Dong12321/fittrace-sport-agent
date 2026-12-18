import httpx
import pytest


@pytest.fixture(autouse=True)
def isolate_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("SPORT_AGENT_DB", str(tmp_path / "state.sqlite3"))
    monkeypatch.setenv("SPORT_AGENT_WIKI_DB", str(tmp_path / "wiki.sqlite3"))
    monkeypatch.setenv("SPORT_AGENT_CONFIG_FILE", str(tmp_path / "provider.env"))
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)

    def deny_http(*args, **kwargs):
        pytest.fail("Live HTTP is disabled in tests; use an in-process transport")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", deny_http)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny_http)
