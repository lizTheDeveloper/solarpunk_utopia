"""GAP-070: the LLM factory must never silently hand production a mock."""
import pytest
from app.llm.backends import get_llm_client, LLMConfigError, MockBackend
from app.llm.config import LLMConfig


def _cfg(backend):
    c = LLMConfig.from_env()
    c.backend = backend
    return c


def test_mock_backend_refused_by_default():
    with pytest.raises(LLMConfigError):
        get_llm_client(_cfg("mock"))


def test_unknown_backend_fails_loudly_instead_of_falling_back_to_mock():
    with pytest.raises(LLMConfigError):
        get_llm_client(_cfg("definitely-not-a-backend"))


def test_mock_only_when_explicitly_allowed():
    assert isinstance(get_llm_client(_cfg("mock"), allow_mock=True), MockBackend)


def test_default_config_is_not_mock(monkeypatch):
    monkeypatch.delenv("LLM_BACKEND", raising=False)
    assert LLMConfig.from_env().backend.lower() != "mock"
