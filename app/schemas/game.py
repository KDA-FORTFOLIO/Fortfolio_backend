from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, get_args
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class HoldingInput(BaseModel):
    symbol: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=100)
    quantity: Decimal = Field(gt=0)
    price: Decimal = Field(ge=0)
    asset_group: str | None = Field(default=None, max_length=100)


class PortfolioHoldingView(HoldingInput):
    market_value: Decimal
    weight: Decimal
    # KRICS level 1 (building type) and level 2 (building popup); null for a symbol not in the stock master.
    sector_code: str | None = None
    sector_name: str | None = None
    sector_slug: str | None = None
    group_code: str | None = None
    group_name: str | None = None
    # Live price from Kiwoom; null when prices are unavailable or the symbol could not be priced.
    current_price: Decimal | None = None
    current_value: Decimal | None = None
    price_as_of: datetime | None = None


class PortfolioView(BaseModel):
    owner_id: str
    synced_at: datetime
    total_value: Decimal
    # Village value now: current_value per holding, or market_value where no live price came back.
    current_total_value: Decimal | None = None
    holdings: list[PortfolioHoldingView]


class FactorShockView(BaseModel):
    code: str
    name: str
    unit: Literal["pp", "log"]
    # Model input: %p for rates, ln(end/start) otherwise.
    shock: float
    # Display value: %p for rates, simple % change (exp(shock) - 1) otherwise.
    display_change: float
    direction_label: str


class CausalStepView(BaseModel):
    cause: str
    effect: str


class BaselineView(BaseModel):
    label: str
    start: date
    end: date


class SectorEffectView(BaseModel):
    sector: str
    log_return: float
    narrative: str


class SectorImpactView(BaseModel):
    code: str
    name: str
    stock_count: int
    average_impact_pct: float


class CardView(BaseModel):
    code: str
    name: str
    kind: Literal["event", "sector", "factor"]
    tier: Literal["weak", "normal", "strong", "extreme"] | None
    confidence: Literal["high", "medium", "low"] | None
    confidence_note: str
    event_type: Literal["acute", "chronic"]
    summary: str
    event: str
    commentary: str
    rarity_text: str
    baseline: BaselineView | None
    horizon_months: int
    factors: list[FactorShockView]
    context: dict[str, float]
    extremity_top_pct: float | None
    causal_chain: list[CausalStepView]
    sector_effects: list[SectorEffectView]
    sector_impacts: list[SectorImpactView]
    analysis_version: str


class AttackInput(BaseModel):
    defender_id: str = Field(min_length=1, max_length=128)
    # Three different cards from my hand, played in this order.
    card_codes: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(min_length=3, max_length=3)

    @field_validator("card_codes")
    @classmethod
    def different_cards(cls, codes: list[str]) -> list[str]:
        if len(set(codes)) != len(codes):
            raise ValueError("pick three different cards")
        return codes

    # From POST /villages/{defender_id}/raid-reservation; omit only when the village is not reserved.
    reservation_id: UUID | None = None


class RaidReservationView(BaseModel):
    reservation_id: UUID


class StressHoldingInput(BaseModel):
    symbol: str = Field(min_length=1, max_length=20)
    name: str = Field(min_length=1, max_length=100)
    weight: float = Field(gt=0)
    asset_group: str | None = Field(default=None, max_length=100)  # KRICS group code; used when the symbol has no model


class StressTestInput(BaseModel):
    card_code: str = Field(min_length=1, max_length=80)
    holdings: list[StressHoldingInput] = Field(min_length=1, max_length=100)


class AttackCardResultView(BaseModel):
    card_code: str
    card_name: str
    analysis_version: str
    play_order: int
    seed: int
    noise_scale: float
    weighted_return_pct: Decimal
    equal_weight_return_pct: Decimal
    impact_details: list[dict]
    # The card's market return (average stock) and whether the village fell further (a star): attacks and stress tests.
    market_return_pct: Decimal | None = None
    star: bool | None = None


class BrokenBuildingView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    attack_id: UUID
    # Who broke it, for the revenge button (POST /attacks with defender_id = attacker_id).
    attacker_id: str
    symbol: str
    name: str
    # Shares sold off and the price they were sold at.
    quantity: Decimal
    price: Decimal
    created_at: datetime


class AttackView(BaseModel):
    id: UUID
    attacker_id: str
    defender_id: str
    attacked_at: datetime
    portfolio_synced_at: datetime
    base_value: Decimal
    # Sums of the three cards' village returns.
    weighted_return_pct: Decimal
    equal_weight_return_pct: Decimal
    # How destroyed the village looks: -weighted_return_pct, kept between 0 and 1.
    destruction_pct: Decimal
    stars: int
    # Attacker: the fee paid, and the stars and cash the daily cap let through.
    fee: Decimal
    reward_stars: int
    reward: Decimal
    # Defender: the stars and cash the defender's daily cap let through.
    loss_stars: int
    loss: Decimal
    card_results: list[AttackCardResultView]
    # Shares sold off the defender's village because their cash did not cover the loss.
    broken_buildings: list[BrokenBuildingView] = Field(default_factory=list)
    holdings: list[PortfolioHoldingView] = Field(default_factory=list)


class AttackSummaryView(BaseModel):
    id: UUID
    attacker_id: str
    # The attacker's profile picture; null if they have not picked one.
    attacker_icon: str | None = None
    defender_id: str
    attacked_at: datetime
    card_codes: list[str]
    card_names: list[str]
    weighted_return_pct: Decimal
    destruction_pct: Decimal
    stars: int
    loss: Decimal
    # The daily caps: stars the attacker was paid for and stars the defender paid for. Fewer than stars
    # means a cap was reached (reward_stars 0 with stars: the attacker was at the cap and nothing moved).
    reward_stars: int = 0
    loss_stars: int = 0


class VillageSummaryView(BaseModel):
    owner_id: str
    buildings: int


# master is the app's 영웅: the top 10 players at the diamond floor or above, not an amount of its own.
Tier = Literal["bronze", "silver", "gold", "platinum", "diamond", "master"]
TIER_ORDER = get_args(Tier)


class TierStepView(BaseModel):
    tier: Tier
    # Total assets that reach this tier; null for master (top 10 instead).
    floor: Decimal | None


class RankView(BaseModel):
    rank: int
    nickname: str


class TierView(BaseModel):
    cash: Decimal
    # Village at live prices (current_total_value of GET /portfolio/me).
    village_value: Decimal
    # cash + village_value
    total_assets: Decimal
    tier: Tier
    best_tier: Tier
    # null at master. next_tier_at is null for master too: it takes a top-10 place, not an amount.
    next_tier: Tier | None
    next_tier_at: Decimal | None
    # Every tier from the lowest, with its floor.
    ladder: list[TierStepView]
