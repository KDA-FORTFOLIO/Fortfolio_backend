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


class QuestView(BaseModel):
    code: str
    title: str
    sector_code: str | None
    mission: str
    chapter: int
    # chapter x 100,000
    reward: Decimal
    completed: bool
    completed_at: datetime | None


class QuestCompleteView(BaseModel):
    quest: QuestView
    cash_balance: Decimal
