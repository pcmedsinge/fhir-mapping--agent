"""Tests for the Langfuse observability wrapper."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from fhir_mapping_agent.observability import langfuse as obs_module
from fhir_mapping_agent.observability.langfuse import (
    flush,
    generation,
    get_client,
    span,
    trace,
)


@pytest.fixture(autouse=True)
def _reset_singleton() -> None:
    """Each test starts with a fresh client cache."""
    obs_module._reset_for_tests()


# ---------- credential gating ----------


def test_get_client_returns_none_when_no_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(obs_module.settings, "langfuse_public_key", None)
    monkeypatch.setattr(obs_module.settings, "langfuse_secret_key", None)
    assert get_client() is None


def test_get_client_returns_none_when_only_one_key_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(obs_module.settings, "langfuse_public_key", "pk-test")
    monkeypatch.setattr(obs_module.settings, "langfuse_secret_key", None)
    assert get_client() is None


def test_get_client_is_memoized(monkeypatch: pytest.MonkeyPatch) -> None:
    """Initialization happens once; subsequent calls return the same value."""
    monkeypatch.setattr(obs_module.settings, "langfuse_public_key", None)
    first = get_client()
    second = get_client()
    assert first is second  # both None, both memoized


def test_get_client_handles_init_failure_gracefully(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(obs_module.settings, "langfuse_public_key", "pk-test")
    monkeypatch.setattr(obs_module.settings, "langfuse_secret_key", "sk-test")
    with patch("langfuse.Langfuse", side_effect=RuntimeError("connection refused")):
        client = get_client()
    assert client is None


# ---------- no-op behavior when disabled ----------


def test_span_is_noop_without_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(obs_module.settings, "langfuse_public_key", None)
    with span("any-step", foo="bar") as s:
        assert s is None


def test_trace_is_noop_without_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(obs_module.settings, "langfuse_public_key", None)
    with trace("agent-run") as t:
        assert t is None


def test_generation_is_noop_without_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(obs_module.settings, "langfuse_public_key", None)
    with generation("propose", model="gpt-4o-mini", input="hi") as g:
        assert g is None


def test_exception_inside_disabled_span_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    """No-op spans must NOT swallow exceptions."""
    monkeypatch.setattr(obs_module.settings, "langfuse_public_key", None)
    with pytest.raises(ValueError, match="boom"), span("inner"):
        raise ValueError("boom")


def test_flush_is_safe_without_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(obs_module.settings, "langfuse_public_key", None)
    flush()  # should not raise


# ---------- enabled behavior (with mock SDK) ----------


def _install_mock_client(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Configure settings + mock the Langfuse class. Returns the mock client."""
    monkeypatch.setattr(obs_module.settings, "langfuse_public_key", "pk-test")
    monkeypatch.setattr(obs_module.settings, "langfuse_secret_key", "sk-test")
    fake_client = MagicMock()
    fake_obs = MagicMock()
    fake_client.start_as_current_observation.return_value.__enter__.return_value = fake_obs
    fake_client.start_as_current_observation.return_value.__exit__.return_value = False
    monkeypatch.setattr("langfuse.Langfuse", MagicMock(return_value=fake_client))
    return fake_client


def test_span_calls_sdk_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_client = _install_mock_client(monkeypatch)
    with span("my-step", iteration=2):
        pass
    call = fake_client.start_as_current_observation.call_args
    assert call.kwargs["name"] == "my-step"
    assert call.kwargs["as_type"] == "span"
    assert call.kwargs["metadata"] == {"iteration": 2}


def test_generation_passes_model_and_input(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_client = _install_mock_client(monkeypatch)
    with generation("propose", model="gpt-4o-mini", input={"foo": "bar"}):
        pass
    call = fake_client.start_as_current_observation.call_args
    assert call.kwargs["as_type"] == "generation"
    assert call.kwargs["model"] == "gpt-4o-mini"
    assert call.kwargs["input"] == {"foo": "bar"}


def test_flush_invokes_sdk_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_client = _install_mock_client(monkeypatch)
    flush()
    fake_client.flush.assert_called_once()
