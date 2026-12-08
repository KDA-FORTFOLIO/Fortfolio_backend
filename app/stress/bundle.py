"""Published output of the offline stress-test analysis (model B, the mentor's sector method).

The analysis team exports one JSON bundle per analysis version. The backend
only reads it: sector moves, per-stock sector betas and residuals are never
estimated at request time. See analysis/README.md for the export contract.
"""

from __future__ import annotations

import math
from datetime import date
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.krics.taxonomy import SECTORS

SECTOR_NAMES = {sector.code: sector.name for sector in SECTORS}


class Factor(BaseModel):
    """A macro variable a card shows (display only: the engine works from sector moves)."""

    code: str = Field(min_length=1, max_length=40)
    name: str
    sensitivity_label: str
    # pp: shock is a percentage-point difference (rates). log: shock is ln(end/start).
    unit: Literal["pp", "log"]
    up_label: str
    down_label: str


MARKETS = ("KOSPI", "KOSDAQ", "ALL")


class StockModel(BaseModel):
    name: str
    sector: str | None = None
    # Sector cell: "<KRICS group>|KOSPI", "<group>|KOSDAQ", "<group>|ALL" or "ALL" (whole market).
    cell: str = Field(min_length=1)
    # Beta to the cell index (without the stock itself), daily returns.
    beta: float
    # Monthly residual standard deviation against the cell (log return).
    sigma: float = Field(ge=0)
    # Monthly residuals aligned with Bundle.residual_months. When present the
    # engine resamples calendar months shared by every stock; otherwise it
    # falls back to independent N(0, sigma^2 * T) noise.
    residuals: list[float] | None = None
    # A sector ETF: a basket of its group (beta 1.0), left out of the per-sector stock averages.
    etf: bool = False

    @property
    def market(self) -> str:
        """KOSPI, KOSDAQ, or ALL for a cell across both markets."""
        return self.cell.split("|")[1] if "|" in self.cell else "ALL"


class SectorEffect(BaseModel):
    """A sector card's story: how far one sector moved apart from the market (already in sector_moves)."""

    sector: str
    log_return: float
    narrative: str = ""


class CausalStep(BaseModel):
    cause: str
    effect: str


class Baseline(BaseModel):
    label: str
    start: date
    end: date


class Card(BaseModel):
    code: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9_]+$")
    name: str = Field(min_length=1, max_length=120)
    # event: replays a real period. sector: event plus a measured sector-only move.
    # factor: one variable moves by a percentile of its history, with what usually comes with it.
    kind: Literal["event", "sector", "factor"] = "event"
    # factor cards only: 75th / 90th / 95th percentile or historical worst 3-month move.
    tier: Literal["weak", "normal", "strong", "extreme"] | None = None
    # How well the method reproduces village damage (not how likely the card is); basis in confidence_note.
    confidence: Literal["high", "medium", "low"] | None = None
    confidence_note: str = ""
    event_type: Literal["acute", "chronic"]
    summary: str
    event: str
    commentary: str
    rarity_text: str
    baseline: Baseline | None = None  # required for event and sector cards
    horizon_months: int = Field(ge=1, le=24)
    # Macro factor moves, for display (%p for rates, log otherwise).
    shock: dict[str, float]
    # Log move per sector cell (event: the real move then; factor: the beta chain), every cell + "ALL".
    sector_moves: dict[str, float]
    # Log move of the average stock per market: KOSPI, KOSDAQ, ALL.
    market_moves: dict[str, float]
    context: dict[str, float] = Field(default_factory=dict)
    extremity_top_pct: float | None = None
    causal_chain: list[CausalStep] = Field(default_factory=list)
    sector_effects: list[SectorEffect] = Field(default_factory=list)


class Params(BaseModel):
    game_noise_scale: float = Field(default=1.0, ge=0, le=2)


class Bundle(BaseModel):
    analysis_version: str = Field(min_length=1, max_length=80)
    notes: str = ""
    factors: list[Factor] = Field(min_length=1)
    params: Params = Field(default_factory=Params)
    residual_months: list[str] = Field(default_factory=list)
    stocks: dict[str, StockModel]
    sector_fallbacks: dict[str, StockModel] = Field(default_factory=dict)
    market_fallback: StockModel | None = None
    cards: list[Card] = Field(min_length=1)

    @property
    def factor_codes(self) -> list[str]:
        return [factor.code for factor in self.factors]

    def card(self, code: str) -> Card | None:
        return next((card for card in self.cards if card.code == code), None)

    @cached_property
    def sector_impacts(self) -> dict[str, list[dict]]:
        """Per card: each KRICS sector's average no-noise impact, expm1(beta x cell move), over its stocks; most hurt first."""
        members: dict[str, list[StockModel]] = {}
        for model in self.stocks.values():
            if model.cell != "ALL" and not model.etf:
                members.setdefault(model.cell[:2], []).append(model)
        impacts = {}
        for card in self.cards:
            rows = [
                {
                    "code": code,
                    "name": SECTOR_NAMES.get(code, code),
                    "stock_count": len(models),
                    "average_impact_pct": round(
                        sum(math.expm1(model.beta * card.sector_moves[model.cell]) for model in models) / len(models), 6
                    ),
                }
                for code, models in members.items()
            ]
            impacts[card.code] = sorted(rows, key=lambda row: row["average_impact_pct"])
        return impacts

    @model_validator(mode="after")
    def check_consistency(self) -> "Bundle":
        codes = self.factor_codes
        if len(set(codes)) != len(codes):
            raise ValueError("factor codes must be unique")
        expected = set(codes)
        months = len(self.residual_months)
        if len(set(self.residual_months)) != months:
            raise ValueError("residual_months must be unique")

        models = [(f"stocks.{key}", model) for key, model in self.stocks.items()]
        models += [(f"sector_fallbacks.{key}", model) for key, model in self.sector_fallbacks.items()]
        if self.market_fallback is not None:
            models.append(("market_fallback", self.market_fallback))
        cells = {model.cell for _, model in models}
        for label, model in models:
            if not math.isfinite(model.beta):
                raise ValueError(f"{label}: beta must be finite")
            if model.residuals is not None:
                if len(model.residuals) != months:
                    raise ValueError(f"{label}: residuals must align with residual_months ({months})")
                if not all(math.isfinite(value) for value in model.residuals):
                    raise ValueError(f"{label}: residuals must be finite (no gaps)")

        card_codes = [card.code for card in self.cards]
        if len(set(card_codes)) != len(card_codes):
            raise ValueError("card codes must be unique")
        for card in self.cards:
            if set(card.shock) != expected:
                raise ValueError(f"card {card.code}: shock must have exactly the factors {codes}")
            if missing := cells - set(card.sector_moves):
                raise ValueError(f"card {card.code}: sector_moves misses cells {sorted(missing)[:5]}")
            if set(card.market_moves) != set(MARKETS):
                raise ValueError(f"card {card.code}: market_moves must have exactly {list(MARKETS)}")
            moves = list(card.sector_moves.values()) + list(card.market_moves.values())
            if not all(math.isfinite(value) for value in moves):
                raise ValueError(f"card {card.code}: sector and market moves must be finite")
            if card.kind != "factor" and card.baseline is None:
                raise ValueError(f"card {card.code}: event and sector cards need a baseline")
            if card.baseline is not None and card.baseline.end < card.baseline.start:
                raise ValueError(f"card {card.code}: baseline ends before it starts")
            if (card.kind == "factor") != (card.tier is not None):
                raise ValueError(f"card {card.code}: tier is for factor cards only, and they need one")
            sectors = [effect.sector for effect in card.sector_effects]
            if len(set(sectors)) != len(sectors):
                raise ValueError(f"card {card.code}: one sector effect per sector")
        return self


DEFAULT_BUNDLE_PATH = Path(__file__).resolve().parent.parent / "data" / "stress_bundle.json"


@lru_cache(maxsize=4)
def load_bundle(path: str) -> Bundle:
    return Bundle.model_validate_json(Path(path).read_text(encoding="utf-8"))


def get_bundle() -> Bundle:
    from app.core.config import settings

    return load_bundle(str(settings.stress_bundle_path or DEFAULT_BUNDLE_PATH))
