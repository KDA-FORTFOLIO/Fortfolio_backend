"""Model B: fixed card shock, random stock response.

impact = exp(beta . s + noise + layer3) - 1

* s       card factor shock (fixed per card)
* beta    per-stock sensitivities, optionally redrawn from their estimate covariance
* noise   T calendar months of residuals, the same months for every stock
* layer3  event-specific sector adjustment, only where the analysis confirmed one

The game plays one seeded simulation; the serious mode summarises many.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

from app.stress.bundle import Bundle, Card, StockModel

ModelSource = Literal["symbol", "sector", "market", "unmodeled"]


@dataclass(frozen=True)
class Position:
    symbol: str
    name: str
    weight: float
    asset_group: str | None = None


@dataclass(frozen=True)
class ResolvedPosition:
    position: Position
    model: StockModel | None
    source: ModelSource
    sector: str | None


def resolve_positions(bundle: Bundle, positions: list[Position]) -> list[ResolvedPosition]:
    resolved = []
    for position in positions:
        model = bundle.stocks.get(position.symbol)
        if model is not None:
            resolved.append(ResolvedPosition(position, model, "symbol", model.sector or position.asset_group))
            continue
        model = bundle.sector_fallbacks.get(position.asset_group or "")
        if model is not None:
            resolved.append(ResolvedPosition(position, model, "sector", position.asset_group))
            continue
        if bundle.market_fallback is not None:
            resolved.append(ResolvedPosition(position, bundle.market_fallback, "market", position.asset_group))
            continue
        resolved.append(ResolvedPosition(position, None, "unmodeled", position.asset_group))
    return resolved


def _shock_vector(bundle: Bundle, card: Card) -> np.ndarray:
    return np.array([card.shock[code] for code in bundle.factor_codes])


def _beta_vector(bundle: Bundle, model: StockModel) -> np.ndarray:
    return np.array([model.betas[code] for code in bundle.factor_codes])


def simulate_log_returns(
    bundle: Bundle,
    card: Card,
    resolved: list[ResolvedPosition],
    n: int,
    rng: np.random.Generator,
    noise_scale: float = 1.0,
) -> np.ndarray:
    """Return an (n, positions) array of simulated log returns."""
    shock = _shock_vector(bundle, card)
    horizon = card.horizon_months
    log_returns = np.zeros((n, len(resolved)))
    modeled = [index for index, item in enumerate(resolved) if item.model is not None]

    # (a) sensitivities: point estimate, or one draw per simulation from the estimate error.
    for index in modeled:
        model = resolved[index].model
        betas = _beta_vector(bundle, model)
        if model.beta_cov is not None:
            draws = rng.multivariate_normal(betas, np.asarray(model.beta_cov), size=n)
            log_returns[:, index] = draws @ shock
        else:
            log_returns[:, index] = betas @ shock

    # (b) company-specific noise.
    if noise_scale > 0:
        bootstrapped = [index for index in modeled if resolved[index].model.residuals is not None]
        if bootstrapped:
            residuals = np.array([resolved[index].model.residuals for index in bootstrapped]).T
            months = rng.integers(0, residuals.shape[0], size=(n, horizon))
            # The same drawn months apply to every stock, preserving co-movement.
            log_returns[:, bootstrapped] += noise_scale * residuals[months].sum(axis=1)
        for index in modeled:
            if index in bootstrapped:
                continue
            sigma = resolved[index].model.sigma * np.sqrt(horizon)
            log_returns[:, index] += noise_scale * rng.normal(0.0, sigma, size=n)

    # (c) layer 3: confirmed sector effects for this event.
    effects = {effect.sector: effect.log_return for effect in card.sector_effects}
    for index in modeled:
        sector = resolved[index].sector
        if sector in effects:
            log_returns[:, index] += effects[sector]
    return log_returns


def portfolio_returns(impacts: np.ndarray, weights: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Weighted and equal-weight portfolio impact per simulation.

    The team has not chosen between them yet, so both are kept.
    """
    return impacts @ weights, impacts.mean(axis=1)


def _format_beta(value: float) -> str:
    return f"{value:.2f}".replace("-", "−")


def explain(bundle: Bundle, card: Card, item: ResolvedPosition) -> dict:
    """Point-estimate factor contributions and a one-line reason for one building."""
    name = item.position.name
    if item.model is None:
        return {
            "factor_contributions": {},
            "top_factor": None,
            "reason": f"{name}: 아직 분석 대상이 아닌 종목이라 피해를 계산하지 않았습니다.",
            "sector_effect": None,
        }
    contributions = {
        code: item.model.betas[code] * card.shock[code] for code in bundle.factor_codes
    }
    top_code = max(contributions, key=lambda code: abs(contributions[code]))
    factor = next(factor for factor in bundle.factors if factor.code == top_code)
    direction = factor.up_label if card.shock[top_code] >= 0 else factor.down_label
    beta = item.model.betas[top_code]
    reason = (
        f"{name}: {direction}({factor.sensitivity_label} 민감도 {_format_beta(beta)}) "
        "영향이 가장 컸습니다."
    )
    effect = next((e for e in card.sector_effects if e.sector == item.sector), None)
    if effect is not None and effect.narrative:
        reason = f"{reason} {effect.narrative}"
    return {
        "factor_contributions": {code: round(value, 6) for code, value in contributions.items()},
        "top_factor": top_code,
        "reason": reason,
        "sector_effect": (
            {"sector": effect.sector, "log_return": effect.log_return, "narrative": effect.narrative}
            if effect is not None
            else None
        ),
    }


def play_card(
    bundle: Bundle,
    card: Card,
    positions: list[Position],
    seed: int,
) -> dict:
    """Game mode: one reproducible simulation (bundle version + seed)."""
    resolved = resolve_positions(bundle, positions)
    rng = np.random.default_rng(seed)
    noise_scale = bundle.params.game_noise_scale
    log_returns = simulate_log_returns(bundle, card, resolved, 1, rng, noise_scale)[0]
    impacts = np.expm1(log_returns)
    weights = np.array([item.position.weight for item in resolved])
    weighted, equal = portfolio_returns(impacts[None, :], weights)

    details = []
    for index, item in enumerate(resolved):
        details.append(
            {
                "symbol": item.position.symbol,
                "name": item.position.name,
                "weight": round(item.position.weight, 8),
                "sector": item.sector,
                "model_source": item.source,
                "impact_pct": round(float(impacts[index]), 8),
                **explain(bundle, card, item),
            }
        )
    return {
        "noise_scale": noise_scale,
        "weighted_return_pct": float(weighted[0]),
        "equal_weight_return_pct": float(equal[0]),
        "impact_details": details,
    }


def _summary(values: np.ndarray) -> dict:
    p05, p50, p95 = np.percentile(values, [5, 50, 95])
    return {
        "p05": round(float(p05), 6),
        "median": round(float(p50), 6),
        "p95": round(float(p95), 6),
        "mean": round(float(values.mean()), 6),
    }


def stress_test(
    bundle: Bundle,
    card: Card,
    positions: list[Position],
    simulations: int,
    seed: int | None = None,
) -> dict:
    """Serious mode: the full distribution with unscaled noise."""
    resolved = resolve_positions(bundle, positions)
    rng = np.random.default_rng(seed)
    impacts = np.expm1(simulate_log_returns(bundle, card, resolved, simulations, rng, 1.0))
    weights = np.array([item.position.weight for item in resolved])
    weighted, equal = portfolio_returns(impacts, weights)
    return {
        "simulations": simulations,
        "weighted_return": _summary(weighted),
        "equal_weight_return": _summary(equal),
        "holdings": [
            {
                "symbol": item.position.symbol,
                "name": item.position.name,
                "weight": round(item.position.weight, 8),
                "sector": item.sector,
                "model_source": item.source,
                "impact": _summary(impacts[:, index]),
                **explain(bundle, card, item),
            }
            for index, item in enumerate(resolved)
        ],
    }
