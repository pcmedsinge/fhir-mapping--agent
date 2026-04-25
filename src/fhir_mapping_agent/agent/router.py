"""Model router and per-run cost tracking.

Responsibilities
----------------
1. **Model selection** — ``Router.model_for(node)`` returns the configured
   model name for each agent node so the rest of the code never hardcodes
   model names.
2. **Cost tracking** — ``CostTracker`` accumulates input + output token
   costs across a single agent run using the OpenAI list-price registry.
3. **Hard cap enforcement** — ``CostTracker.assert_within_cap(cap_usd)``
   raises ``CostCapExceededError`` before any further LLM call when the run
   has already exceeded the per-run budget. This is a best-effort guard;
   it does not prevent parallel inflight requests.

Design notes
------------
* Prices are stored as USD per 1 million tokens (the unit OpenAI publishes).
  Unknown models are treated as the most expensive known model so that
  unknown-model cost is never *under*-counted.
* ``CostTracker`` is intentionally *not* thread-safe — one instance per
  agent run, always driven sequentially by LangGraph.
* ``Router`` instances are cheap; create one per ``run_mapping()`` call so
  each run's cost is isolated.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class CostCapExceededError(RuntimeError):
    """Raised before an LLM call when the per-run cost cap has been hit."""


@dataclass(frozen=True)
class ModelPrice:
    """Token pricing for one model. Prices are USD per 1 million tokens."""

    input_per_1m: float
    output_per_1m: float


# ---------------------------------------------------------------------------
# Price registry — conservative ceiling prices from OpenAI list pricing.
# Update here when OpenAI adjusts prices; tests use these directly.
# ---------------------------------------------------------------------------
MODEL_PRICES: dict[str, ModelPrice] = {
    # GPT-4o variants
    "gpt-4o": ModelPrice(input_per_1m=2.50, output_per_1m=10.00),
    "gpt-4o-mini": ModelPrice(input_per_1m=0.15, output_per_1m=0.60),
    # o3 reasoning variants
    "o3-mini": ModelPrice(input_per_1m=1.10, output_per_1m=4.40),
    "o3": ModelPrice(input_per_1m=10.00, output_per_1m=40.00),
    # GPT-5 tier (list price at launch)
    "gpt-5": ModelPrice(input_per_1m=2.50, output_per_1m=10.00),
    "gpt-5-mini": ModelPrice(input_per_1m=0.15, output_per_1m=0.60),
    # Claude fallback (via Anthropic API)
    "claude-3-haiku-20240307": ModelPrice(input_per_1m=0.25, output_per_1m=1.25),
    "claude-sonnet-4-5": ModelPrice(input_per_1m=3.00, output_per_1m=15.00),
}

# Sentinel used when model is not in the registry — use the most expensive
# known entry so unrecognised models are never under-counted.
_UNKNOWN_PRICE = ModelPrice(input_per_1m=10.00, output_per_1m=40.00)


def price_for(model: str) -> ModelPrice:
    """Return the :class:`ModelPrice` for *model*, falling back to the
    most-expensive sentinel for unknown models."""
    return MODEL_PRICES.get(model, _UNKNOWN_PRICE)


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Compute the USD cost for *model* given token counts."""
    p = price_for(model)
    return (input_tokens * p.input_per_1m + output_tokens * p.output_per_1m) / 1_000_000


# ---------------------------------------------------------------------------
# Cost tracker
# ---------------------------------------------------------------------------


@dataclass
class CostTracker:
    """Accumulates cost for a single agent run.

    Usage::

        tracker = CostTracker()
        tracker.add("gpt-4o-mini", input_tokens=500, output_tokens=200)
        tracker.assert_within_cap(cap_usd=0.10)
        print(tracker.total_usd)
    """

    _total_usd: float = field(default=0.0, init=False)

    def add(self, model: str, input_tokens: int, output_tokens: int) -> float:
        """Record one LLM call and return its cost in USD."""
        c = cost_usd(model, input_tokens, output_tokens)
        self._total_usd += c
        return c

    @property
    def total_usd(self) -> float:
        return self._total_usd

    def assert_within_cap(self, cap_usd: float) -> None:
        """Raise :class:`CostCapExceededError` if the run has already exceeded *cap_usd*."""
        if self._total_usd > cap_usd:
            raise CostCapExceededError(
                f"Run cost ${self._total_usd:.4f} exceeds cap ${cap_usd:.4f}"
            )


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

# Default models per node (can be overridden via settings / constructor)
_DEFAULT_NODE_MODELS: dict[str, str] = {
    "propose_mapping": "gpt-4o-mini",
    "generate_code": "gpt-4o",
    "reflect": "gpt-4o-mini",
}


class Router:
    """Maps agent node names to model names and delegates cost tracking.

    Usage::

        router = Router(node_models={"generate_code": "gpt-4o"})
        model = router.model_for("generate_code")    # "gpt-4o"
        router.register_call(model, {"input": 300, "output": 150})
        router.tracker.assert_within_cap(cap_usd=0.05)

    Parameters
    ----------
    node_models:
        Mapping from node name to model name. Keys absent from the mapping
        fall back to ``_DEFAULT_NODE_MODELS``, then to ``"gpt-4o-mini"``.
    cap_usd:
        Hard per-run spend cap in USD. ``None`` means uncapped. Set via
        ``settings.cost_cap_usd_per_run``.
    """

    def __init__(
        self,
        *,
        node_models: dict[str, str] | None = None,
        cap_usd: float | None = None,
    ) -> None:
        combined = dict(_DEFAULT_NODE_MODELS)
        if node_models:
            combined.update(node_models)
        self._node_models = combined
        self._cap_usd = cap_usd
        self.tracker = CostTracker()

    def model_for(self, node: str) -> str:
        """Return the model name configured for *node*."""
        return self._node_models.get(node, "gpt-4o-mini")

    def register_call(self, model: str, usage_details: dict[str, int] | None) -> None:
        """Record token usage and enforce the cap if configured.

        Call this *after* a successful LLM response. The cap check is then
        evaluated *before* the next call.
        """
        if usage_details is None:
            return
        self.tracker.add(
            model,
            input_tokens=usage_details.get("input", 0),
            output_tokens=usage_details.get("output", 0),
        )

    def check_cap(self) -> None:
        """Raise :class:`CostCapExceededError` if the cap has been exceeded.

        Call this at the *start* of each LLM call so the agent aborts before
        paying for an over-budget generation.
        """
        if self._cap_usd is not None:
            self.tracker.assert_within_cap(self._cap_usd)

    @classmethod
    def from_settings(cls) -> Router:
        """Build a ``Router`` from the application settings singleton."""
        from fhir_mapping_agent.settings import settings

        node_models: dict[str, str] = {}
        if settings.model_propose:
            node_models["propose_mapping"] = settings.model_propose
        if settings.model_codegen:
            node_models["generate_code"] = settings.model_codegen
        if settings.model_reflect:
            node_models["reflect"] = settings.model_reflect

        return cls(
            node_models=node_models or None,
            cap_usd=settings.cost_cap_usd_per_run,
        )
