"""Configurable token cost estimation for AI providers."""

from __future__ import annotations

from collections.abc import Mapping


def estimate_cost_usd(
    *,
    model_name: str,
    input_tokens: int,
    output_tokens: int,
    pricing_table: Mapping[str, Mapping[str, float]],
    fallback_key: str | None = None,
) -> float:
    """Estimate USD cost using configurable per-1M-token rates."""
    rates = pricing_table.get(model_name)
    if rates is None and fallback_key is not None:
        rates = pricing_table.get(fallback_key)
    if not rates:
        return 0.0

    input_rate = float(rates.get("input", 0.0))
    output_rate = float(rates.get("output", 0.0))
    cost = (max(0, input_tokens) / 1_000_000.0) * input_rate + (
        max(0, output_tokens) / 1_000_000.0
    ) * output_rate
    return round(cost, 8)
