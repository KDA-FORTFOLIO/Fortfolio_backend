from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, JSON, Numeric, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Portfolio(Base):
    """Latest saved account composition used to render a user's village."""

    __tablename__ = "portfolios"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    owner_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    holdings: Mapped[list["PortfolioHolding"]] = relationship(
        back_populates="portfolio", cascade="all, delete-orphan"
    )


class PortfolioHolding(Base):
    __tablename__ = "portfolio_holdings"
    __table_args__ = (UniqueConstraint("portfolio_id", "symbol"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    portfolio_id: Mapped[UUID] = mapped_column(
        ForeignKey("portfolios.id", ondelete="CASCADE"), index=True
    )
    symbol: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(100))
    quantity: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    price: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    market_value: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    asset_group: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    portfolio: Mapped[Portfolio] = relationship(back_populates="holdings")


class Attack(Base):
    """Immutable outcome record. It never mutates the saved portfolio/village.

    Cards live in the versioned analysis bundle, not in the database, so each
    result keeps the card code, analysis version and seed needed to replay it.
    """

    __tablename__ = "attacks"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    attacker_id: Mapped[str] = mapped_column(String(128), index=True)
    defender_id: Mapped[str] = mapped_column(String(128), index=True)
    attacked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    portfolio_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    base_value: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    weighted_return_pct: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    equal_weight_return_pct: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    won: Mapped[bool] = mapped_column(Boolean, default=False)
    # Game cash paid to the attacker for a win (also in cash_ledger).
    reward: Mapped[Decimal] = mapped_column(Numeric(24, 8), default=Decimal("0"))
    holdings: Mapped[list["AttackHoldingSnapshot"]] = relationship(
        back_populates="attack", cascade="all, delete-orphan"
    )
    card_results: Mapped[list["AttackCardResult"]] = relationship(
        back_populates="attack", cascade="all, delete-orphan", order_by="AttackCardResult.play_order"
    )


class AttackHoldingSnapshot(Base):
    __tablename__ = "attack_holding_snapshots"
    __table_args__ = (UniqueConstraint("attack_id", "symbol"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    attack_id: Mapped[UUID] = mapped_column(ForeignKey("attacks.id", ondelete="CASCADE"), index=True)
    symbol: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(100))
    quantity: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    price: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    market_value: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    weight: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    asset_group: Mapped[str | None] = mapped_column(String(100), nullable=True)
    attack: Mapped[Attack] = relationship(back_populates="holdings")


class AttackCardResult(Base):
    """One played card. The MVP plays one card per attack; the table allows more later."""

    __tablename__ = "attack_card_results"
    __table_args__ = (UniqueConstraint("attack_id", "play_order"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    attack_id: Mapped[UUID] = mapped_column(ForeignKey("attacks.id", ondelete="CASCADE"), index=True)
    card_code: Mapped[str] = mapped_column(String(80), index=True)
    card_name: Mapped[str] = mapped_column(String(120))
    analysis_version: Mapped[str] = mapped_column(String(80))
    play_order: Mapped[int]
    seed: Mapped[int] = mapped_column(BigInteger)
    noise_scale: Mapped[float] = mapped_column(Float)
    weighted_return_pct: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    equal_weight_return_pct: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    # Per-building impact, model source, factor contributions and reason text.
    impact_details: Mapped[list[dict]] = mapped_column(JSON)
    attack: Mapped[Attack] = relationship(back_populates="card_results")


class CardHand(Base):
    """The cards an attacker may play next, dealt by the server so the app cannot pick any card.

    Kept until an attack uses it, so asking again does not redeal.
    """

    __tablename__ = "card_hands"

    owner_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    card_codes: Mapped[list[str]] = mapped_column(JSON)
    dealt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
