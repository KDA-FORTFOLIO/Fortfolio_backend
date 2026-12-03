"""Published output of the offline stress-test analysis (model B).

The analysis team exports one JSON bundle per analysis version. The backend
only reads it: factor shocks, per-stock sensitivities and residuals are never
estimated at request time. See analysis/README.md for the export contract.
"""

from __future__ import annotations

import math
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field, model_validator


class Factor(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str
    # Shown in the per-building reason, e.g. "환율 민감도 −0.81".
    sensitivity_label: str
    # pp: shock is a percentage-point difference (rates). log: shock is ln(end/start).
    unit: Literal["pp", "log"]
    up_label: str
    down_label: str


class StockModel(BaseModel):
    name: str
    sector: str | None = None
    # Monthly OLS loadings. Rate per 1%p; other factors per 1.0 log change.
    betas: dict[str, float]
    # Covariance of the beta estimates, rows/columns in bundle factor order.
    beta_cov: list[list[float]] | None = None
    # Monthly residual standard deviation (log return).
    sigma: float = Field(ge=0)
    # Monthly residuals aligned with Bundle.residual_months. When present the
    # engine resamples calendar months shared by every stock; otherwise it
    # falls back to independent N(0, sigma^2 * T) noise.
    residuals: list[float] | None = None


class SectorEffect(BaseModel):
    """Layer 3: an event-specific log-return adjustment for one sector."""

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
    event_type: Literal["acute", "chronic"]
    summary: str
    event: str
    commentary: str
    rarity_text: str
    baseline: Baseline
    horizon_months: int = Field(ge=1, le=24)
    shock: dict[str, float]
    context: dict[str, float] = Field(default_factory=dict)
    extremity_top_pct: float | None = None
    causal_chain: list[CausalStep] = Field(default_factory=list)
    sector_effects: list[SectorEffect] = Field(default_factory=list)


class Params(BaseModel):
    game_noise_scale: float = Field(default=1.0, ge=0, le=2)
    serious_simulations: int = Field(default=10_000, ge=100, le=10_000)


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
        for label, model in models:
            if set(model.betas) != expected:
                raise ValueError(f"{label}: betas must have exactly the factors {codes}")
            if not all(math.isfinite(value) for value in model.betas.values()):
                raise ValueError(f"{label}: betas must be finite")
            if model.beta_cov is not None:
                cov = np.asarray(model.beta_cov, dtype=float)
                if cov.shape != (len(codes), len(codes)):
                    raise ValueError(f"{label}: beta_cov must be {len(codes)}x{len(codes)}")
                if not np.allclose(cov, cov.T, atol=1e-10):
                    raise ValueError(f"{label}: beta_cov must be symmetric")
                if np.linalg.eigvalsh(cov).min() < -1e-10:
                    raise ValueError(f"{label}: beta_cov must be positive semi-definite")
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
            if card.baseline.end < card.baseline.start:
                raise ValueError(f"card {card.code}: baseline ends before it starts")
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
