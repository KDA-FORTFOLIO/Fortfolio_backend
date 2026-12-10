from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Integer, Numeric, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.game import utc_now


class CashEntry(Base):
    """One movement of game cash. The balance is the sum of a player's entries; rows are never edited."""

    __tablename__ = "cash_ledger"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    owner_id: Mapped[str] = mapped_column(String(128), index=True)
    # Signed: + money in, - money out.
    amount: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    # tutorial_grant, tutorial_buy, tutorial_reward, tutorial_sell, buy, sell, attack_fee, attack_reward,
    # attack_loss, forced_sell (shares sold to pay an attack loss), quest_reward, seed_grant (dummy players, app/seed_dummies.py),
    # etf_refund (ETFs taken out of the game, migration 0014)
    reason: Mapped[str] = mapped_column(String(32), index=True)
    # What caused it: an order id, attack id, quest code or card code.
    ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Order(Base):
    """A filled game trade at the live price. Orders never reach Kiwoom."""

    __tablename__ = "orders"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    owner_id: Mapped[str] = mapped_column(String(128), index=True)
    symbol: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(100))
    side: Mapped[str] = mapped_column(String(4))  # buy or sell
    quantity: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    price: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    # price x quantity, before fee and tax.
    amount: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    fee: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    tax: Mapped[Decimal] = mapped_column(Numeric(24, 8))  # sells only
    # Sell only: (price - average buy price) x quantity - fee - tax.
    realized_pnl: Mapped[Decimal | None] = mapped_column(Numeric(24, 8), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class QuestProgress(Base):
    """A learning-mode valley the player has cleared (one row = cleared). Definitions live in app/data/quests.json."""

    __tablename__ = "quest_progress"
    __table_args__ = (UniqueConstraint("owner_id", "quest_code"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    owner_id: Mapped[str] = mapped_column(String(128), index=True)
    quest_code: Mapped[str] = mapped_column(String(80))
    # First success.
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SubquestBox(Base):
    """A sub-quest stage's box, opened: one share of a random stock in the stage's price band.

    One row per player and stage; stages are in app/services/subquests.py.
    """

    __tablename__ = "subquest_boxes"
    __table_args__ = (UniqueConstraint("owner_id", "stage"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    owner_id: Mapped[str] = mapped_column(String(128), index=True)
    stage: Mapped[int] = mapped_column(Integer)
    tier: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(100))
    # Live price when opened; also the share's buy price in the village.
    price: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SubquestTask(Base):
    """A sub-quest task a player has done; once done it stays done. Codes like "2.shop1" (app/services/subquests.py),
    and "2.stage_3" for a valley cleared while on stage 2. done_at before the stage began does not count.
    """

    __tablename__ = "subquest_tasks"

    owner_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    done_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class TierBox(Base):
    """A tier reward box, opened: one share of a random stock in the tier's band (app/api/routes/subquests.py).

    box is f{rank} for the first time at a tier, m{YYYY-MM} (KST) for a month's box.
    """

    __tablename__ = "tier_boxes"
    __table_args__ = (UniqueConstraint("owner_id", "box"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    owner_id: Mapped[str] = mapped_column(String(128), index=True)
    box: Mapped[str] = mapped_column(String(10))
    rank: Mapped[int] = mapped_column(Integer)  # tier, 0 bronze .. 5 영웅
    symbol: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(100))
    price: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
