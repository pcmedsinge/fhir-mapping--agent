"""Unit tests for the model router and cost tracker."""

from __future__ import annotations

import pytest

from fhir_mapping_agent.agent.router import (
    _DEFAULT_NODE_MODELS,
    CostCapExceededError,
    CostTracker,
    Router,
    cost_usd,
    price_for,
)

# ---------- price_for ----------


def test_price_for_known_model() -> None:
    p = price_for("gpt-4o-mini")
    assert p.input_per_1m == 0.15
    assert p.output_per_1m == 0.60


def test_price_for_unknown_model_returns_expensive_sentinel() -> None:
    p = price_for("some-future-model-9000")
    # Should be >= most expensive known model so costs are never under-counted.
    assert p.input_per_1m >= 10.00
    assert p.output_per_1m >= 40.00


# ---------- cost_usd ----------


def test_cost_usd_zero_tokens() -> None:
    assert cost_usd("gpt-4o-mini", 0, 0) == 0.0


def test_cost_usd_gpt4o_mini_1k_tokens() -> None:
    # 1000 input @ $0.15/1M + 1000 output @ $0.60/1M = $0.00015 + $0.00060
    result = cost_usd("gpt-4o-mini", 1_000, 1_000)
    assert abs(result - 0.00075) < 1e-9


def test_cost_usd_gpt4o_1m_tokens() -> None:
    # 1M input @ $2.50 + 1M output @ $10.00 = $12.50
    result = cost_usd("gpt-4o", 1_000_000, 1_000_000)
    assert abs(result - 12.50) < 1e-6


# ---------- CostTracker ----------


def test_cost_tracker_starts_at_zero() -> None:
    t = CostTracker()
    assert t.total_usd == 0.0


def test_cost_tracker_accumulates_calls() -> None:
    t = CostTracker()
    c1 = t.add("gpt-4o-mini", 500, 200)
    c2 = t.add("gpt-4o-mini", 300, 100)
    assert abs(t.total_usd - (c1 + c2)) < 1e-12


def test_cost_tracker_add_returns_call_cost() -> None:
    t = CostTracker()
    c = t.add("gpt-4o-mini", 1_000, 1_000)
    assert abs(c - 0.00075) < 1e-9


def test_assert_within_cap_passes_when_under() -> None:
    t = CostTracker()
    t.add("gpt-4o-mini", 100, 50)
    t.assert_within_cap(1.00)  # should not raise


def test_assert_within_cap_raises_when_over() -> None:
    t = CostTracker()
    # Force over cap by using expensive model with many tokens
    t.add("gpt-4o", 1_000_000, 1_000_000)  # $12.50
    with pytest.raises(CostCapExceededError, match="exceeds cap"):
        t.assert_within_cap(0.10)


def test_assert_within_cap_raises_at_exact_boundary() -> None:
    """Cap is exclusive — equal to cap is NOT exceeded."""
    t = CostTracker()
    t.add("gpt-4o-mini", 0, 0)  # $0.00
    t.assert_within_cap(0.00)  # 0.0 > 0.0 is False — should not raise


# ---------- Router ----------


def test_router_defaults_to_node_model_map() -> None:
    r = Router()
    for node, model in _DEFAULT_NODE_MODELS.items():
        assert r.model_for(node) == model


def test_router_override_single_node() -> None:
    r = Router(node_models={"generate_code": "gpt-4o-mini"})
    assert r.model_for("generate_code") == "gpt-4o-mini"
    # Other nodes unaffected
    assert r.model_for("propose_mapping") == _DEFAULT_NODE_MODELS["propose_mapping"]


def test_router_unknown_node_returns_fallback() -> None:
    r = Router()
    assert r.model_for("nonexistent_node") == "gpt-4o-mini"


def test_router_register_call_accumulates_cost() -> None:
    r = Router()
    r.register_call("gpt-4o-mini", {"input": 1_000, "output": 1_000})
    assert r.tracker.total_usd > 0.0


def test_router_register_call_with_none_usage_is_noop() -> None:
    r = Router()
    r.register_call("gpt-4o-mini", None)
    assert r.tracker.total_usd == 0.0


def test_router_check_cap_passes_when_under() -> None:
    r = Router(cap_usd=1.00)
    r.register_call("gpt-4o-mini", {"input": 100, "output": 50})
    r.check_cap()  # no exception


def test_router_check_cap_raises_when_over() -> None:
    r = Router(cap_usd=0.001)
    r.register_call("gpt-4o", {"input": 10_000, "output": 5_000})
    with pytest.raises(CostCapExceededError):
        r.check_cap()


def test_router_check_cap_noop_when_no_cap() -> None:
    r = Router(cap_usd=None)
    # Burn a lot of tokens — no cap configured, should not raise
    r.register_call("gpt-4o", {"input": 10_000_000, "output": 10_000_000})
    r.check_cap()  # must not raise


def test_router_from_settings_uses_defaults_when_env_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """from_settings() with blank settings produces default node models."""
    import fhir_mapping_agent.settings as settings_module

    monkeypatch.setattr(settings_module.settings, "model_propose", None)
    monkeypatch.setattr(settings_module.settings, "model_codegen", None)
    monkeypatch.setattr(settings_module.settings, "model_reflect", None)
    monkeypatch.setattr(settings_module.settings, "cost_cap_usd_per_run", None)
    r = Router.from_settings()
    assert r.model_for("generate_code") == _DEFAULT_NODE_MODELS["generate_code"]
    assert r._cap_usd is None


def test_router_from_settings_overrides_node_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import fhir_mapping_agent.settings as settings_module

    monkeypatch.setattr(settings_module.settings, "model_propose", "gpt-4o")
    monkeypatch.setattr(settings_module.settings, "model_codegen", "gpt-4o-mini")
    monkeypatch.setattr(settings_module.settings, "model_reflect", "gpt-4o-mini")
    monkeypatch.setattr(settings_module.settings, "cost_cap_usd_per_run", 0.50)
    r = Router.from_settings()
    assert r.model_for("propose_mapping") == "gpt-4o"
    assert r.model_for("generate_code") == "gpt-4o-mini"
    assert r._cap_usd == 0.50
