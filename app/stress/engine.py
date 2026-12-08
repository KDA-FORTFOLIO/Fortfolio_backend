"""Model B, the mentor's sector method: fixed sector moves per card, random stock response.

impact = exp(beta * S_cell + noise) - 1

* S_cell  the card's log move for the stock's sector cell (KRICS group x market):
          event and sector cards replay the real move then; factor cards follow the
          beta chain driver -> KOSPI/KOSDAQ -> sector
* beta    the stock's beta to its sector (without itself)
* noise   T calendar months of residuals against the sector, the same months for every stock

The game plays one seeded simulation per attack.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np

from app.krics.taxonomy import MARKET_GROUP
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


MARKET_LABELS = {"KOSPI": "코스피", "KOSDAQ": "코스닥", "ALL": "전체 시장"}


def _expected(card: Card, model: StockModel) -> float:
    """Point estimate in log units: the stock's beta x its sector cell's move in this card."""
    return model.beta * card.sector_moves[model.cell]


def simulate_log_returns(
    bundle: Bundle,
    card: Card,
    resolved: list[ResolvedPosition],
    n: int,
    rng: np.random.Generator,
    noise_scale: float = 1.0,
) -> np.ndarray:
    """Return an (n, positions) array of simulated log returns."""
    horizon = card.horizon_months
    log_returns = np.zeros((n, len(resolved)))
    modeled = [index for index, item in enumerate(resolved) if item.model is not None]

    # (a) the sector's move in this card, times the stock's beta to its sector.
    for index in modeled:
        log_returns[:, index] = _expected(card, resolved[index].model)

    # (b) company-specific noise against its sector.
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
    return log_returns


def portfolio_returns(impacts: np.ndarray, weights: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Weighted and equal-weight portfolio impact per simulation.

    The team has not chosen between them yet, so both are kept.
    """
    return impacts @ weights, impacts.mean(axis=1)


def _pct(log_move: float) -> str:
    return f"{100 * math.expm1(log_move):+.1f}%".replace("-", "−")


def explain(bundle: Bundle, card: Card, item: ResolvedPosition) -> dict:
    """Market -> sector -> stock parts of the point estimate and a one-line reason for one building."""
    name = item.position.name
    if item.model is None:
        return {
            "factor_contributions": {},
            "top_factor": None,
            "reason": f"{name}: 아직 분석 대상이 아닌 종목이라 피해를 계산하지 않았습니다.",
            "sector_effect": None,
        }
    model = item.model
    market = card.market_moves[model.market]
    sector = card.sector_moves[model.cell]
    # log parts that add up to beta x sector move
    contributions = {"market": market, "sector": sector - market, "stock": (model.beta - 1) * sector}
    top = max(contributions, key=lambda code: abs(contributions[code]))
    when = "이 사건 때" if card.kind != "factor" else "이 카드에서"
    if model.cell == "ALL":
        reason = f"{name}: {when} 시장 평균 {_pct(market)}로 계산했습니다(업종 정보가 없는 종목)."
    elif model.etf and model.cell.startswith(MARKET_GROUP.code):
        reason = f"{name}: {when} {MARKET_LABELS[model.market]} 종목 평균 {_pct(sector)}. 시장 전체를 묶은 ETF라 그대로 따라가 예상 {_pct(model.beta * sector)}입니다."
    elif model.etf:
        reason = f"{name}: {when} {item.sector} 업종 평균 {_pct(sector)}. 이 업종을 묶은 ETF라 그대로 따라가 예상 {_pct(model.beta * sector)}입니다."
    else:
        sector_name = item.sector or "같은 업종"
        reason = (
            f"{name}: {when} {MARKET_LABELS[model.market]} 종목 평균 {_pct(market)}, "
            f"{sector_name} 업종 평균 {_pct(sector)}. 이 종목은 업종 움직임의 {model.beta:.2f}배로 반응해 "
            f"예상 {_pct(model.beta * sector)}입니다."
        )
    effect = next((e for e in card.sector_effects if e.sector == item.sector), None)
    if effect is not None and effect.narrative:
        reason = f"{reason} {effect.narrative}"
    return {
        "factor_contributions": {code: round(value, 6) for code, value in contributions.items()},
        "top_factor": top,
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
