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
    chapter: int
    # KRICS sector the valley is about; null for a boss village.
    sector_code: str | None
    # The NPC village.
    holdings: list[QuestHoldingView]
    # quiz: pick the card that hit this sector (GET/POST /quests/{code}/quiz). battle: attack with three cards.
    mode: Literal["quiz", "battle"]
    # Paid on the first success only: 90,000 / 150,000 / 300,000 by chapter.
    reward: Decimal
    cleared: bool


class QuizCardView(BaseModel):
    code: str
    name: str


class QuestQuizView(BaseModel):
    quest_code: str
    # Four cards in random order: one hit the valley's sector, three hit other sectors.
    cards: list[QuizCardView]


class QuestAnswerView(BaseModel):
    correct: bool
    # Cash paid by this answer (only the first success pays).
    reward: Decimal
    quest: QuestView
    cash_balance: Decimal


class QuestAttackView(BaseModel):
    quest: QuestView
    # At least one card hurt the village more than its market average.
    success: bool
    reward: Decimal
    weighted_return_pct: Decimal
    destruction_pct: Decimal
    card_results: list[AttackCardResultView]
    cash_balance: Decimal


class SubquestBoxView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    symbol: str
    name: str
    # Live price when opened; the share's buy price in the village.
    price: Decimal
    opened_at: datetime


class SubquestTaskView(BaseModel):
    # adventure (모험), battle (전투), shop1, shop2 (상점), village (마을)
    key: str
    title: str
    done: bool


class SubquestView(BaseModel):
    stage: int
    # Box tier: bronze, silver, gold, platinum, diamond, master (영웅).
    tier: str
    # The box's stock costs min_price..max_price won a share; max_price is null for 영웅 (no ceiling).
    min_price: Decimal
    max_price: Decimal | None
    tasks: list[SubquestTaskView]
    # Every task done; the box can be opened once the previous stage's is.
    cleared: bool
    # The opened box; null until opened.
    box: SubquestBoxView | None
