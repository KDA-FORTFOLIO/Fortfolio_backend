from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.game import AttackCardResultView


class CashEntryView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    amount: Decimal
    reason: str
    ref: str | None
    created_at: datetime


class CashView(BaseModel):
    balance: Decimal
    # Newest first, at most 50.
    entries: list[CashEntryView]


class OrderInput(BaseModel):
    symbol: str = Field(pattern=r"^[0-9A-Z]{6}$")
    side: Literal["buy", "sell"]
    quantity: int = Field(ge=1, le=1_000_000)


class OrderView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    symbol: str
    name: str
    side: Literal["buy", "sell"]
    quantity: Decimal
    price: Decimal
    # price x quantity; cash moved = amount + fee (buy) or amount - fee - tax (sell).
    amount: Decimal
    fee: Decimal
    tax: Decimal
    # Sells: (price - average buy price) x quantity - fee - tax.
    realized_pnl: Decimal | None
    created_at: datetime


class OrderResultView(BaseModel):
    order: OrderView
    cash_balance: Decimal


TutorialStep = Literal["start", "buy", "attack", "sell", "done"]


class TutorialView(BaseModel):
    # What the player does next: start (get cash) -> buy -> attack -> sell -> done.
    step: TutorialStep
    stock_symbol: str
    stock_name: str
    # 굳건주식 price now: 1,000,000 until the tutorial attack is won, then 1,100,000.
    stock_price: Decimal
    cash_balance: Decimal


class TutorialAttackInput(BaseModel):
    card_code: str = Field(min_length=1, max_length=80)


class TutorialAttackView(TutorialView):
    defender_id: str
    won: bool
    reward: Decimal
    result: AttackCardResultView


class QuestHoldingView(BaseModel):
    symbol: str
    name: str
    weight: float


class QuestView(BaseModel):
    code: str
    title: str
    # 1-3; a star pays 30,000 / 50,000 / 100,000.
    chapter: int
    # KRICS sector the valley is about; null for a boss village.
    sector_code: str | None
    # The NPC village to attack.
    holdings: list[QuestHoldingView]
    star_reward: Decimal
    # Best stars so far (0 = not cleared).
    stars: int


class QuestAttackView(BaseModel):
    quest: QuestView
    # Stars of this attack and the cash paid for stars above the previous best.
    stars: int
    reward: Decimal
    weighted_return_pct: Decimal
    destruction_pct: Decimal
    card_results: list[AttackCardResultView]
    cash_balance: Decimal
