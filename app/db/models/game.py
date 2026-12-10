from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, JSON, Numeric, String, UniqueConstraint, Uuid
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
    """Immutable outcome record of one attack: three cards, stars, and the money that moved.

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
    # Sum of the cards' village returns (the cards add up, they do not compound).
    weighted_return_pct: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    equal_weight_return_pct: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    # One per card that hurt the village more than the card's market average.
    stars: Mapped[int] = mapped_column(Integer, default=0)
    # Attack fee the attacker paid (0 on a free attack after the daily reward cap).
    fee: Mapped[Decimal] = mapped_column(Numeric(24, 8), default=Decimal("0"))
    # Stars that paid the attacker after the daily cap, and the cash paid (also in cash_ledger).
    reward_stars: Mapped[int] = mapped_column(Integer, default=0)
    reward: Mapped[Decimal] = mapped_column(Numeric(24, 8), default=Decimal("0"))
    # Stars that cost the defender after their daily cap, and the cash taken (also in cash_ledger).
    loss_stars: Mapped[int] = mapped_column(Integer, default=0)
    loss: Mapped[Decimal] = mapped_column(Numeric(24, 8), default=Decimal("0"))
    # Set on a 1:1 duel's attack (no money moves); null on a normal PvP attack.
    duel_id: Mapped[UUID | None] = mapped_column(ForeignKey("duels.id", ondelete="CASCADE"), nullable=True, index=True)
    duel_round: Mapped[int | None] = mapped_column(Integer, nullable=True)
    holdings: Mapped[list["AttackHoldingSnapshot"]] = relationship(
        back_populates="attack", cascade="all, delete-orphan"
    )
    card_results: Mapped[list["AttackCardResult"]] = relationship(
        back_populates="attack", cascade="all, delete-orphan", order_by="AttackCardResult.play_order"
    )
    broken_buildings: Mapped[list["BrokenBuilding"]] = relationship(
        back_populates="attack", cascade="all, delete-orphan"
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
    """One played card; an attack plays three."""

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
    # The card's market return (average stock, expm1 of market_moves ALL); a star when the village fell further.
    market_return_pct: Mapped[Decimal] = mapped_column(Numeric(12, 8), default=Decimal("0"))
    star: Mapped[bool] = mapped_column(Boolean, default=False)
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
    # The village this hand was dealt for (GET /hand/me?target=); None for a plain random hand.
    target_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    dealt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class RaidReservation(Base):
    """A short lease on a defender's village while one attacker is picking cards.

    One row per village and one per attacker; a row past expires_at counts as absent.
    """

    __tablename__ = "raid_reservations"

    defender_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    attacker_id: Mapped[str] = mapped_column(String(128), unique=True)
    reservation_id: Mapped[UUID] = mapped_column(Uuid)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class BrokenBuilding(Base):
    """Shares sold off a defender's village to pay an attack loss, shown broken until the owner dismisses it."""

    __tablename__ = "broken_buildings"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    attack_id: Mapped[UUID] = mapped_column(ForeignKey("attacks.id", ondelete="CASCADE"), index=True)
    owner_id: Mapped[str] = mapped_column(String(128), index=True)
    attacker_id: Mapped[str] = mapped_column(String(128))
    symbol: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(100))
    quantity: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    price: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attack: Mapped[Attack] = relationship(back_populates="broken_buildings")


class Duel(Base):
    """A 1:1 duel. The challenger asks and attacks first, then the opponent; more stars wins.

    pending (asked) -> playing -> done, or tied -> playing again (round + 1) when both want a rematch.
    Refusing or cancelling a request deletes the row. Each round deals each player 8 cards.
    """

    __tablename__ = "duels"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    challenger_id: Mapped[str] = mapped_column(String(16), index=True)
    opponent_id: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(8), default="pending")
    round: Mapped[int] = mapped_column(Integer, default=1)
    challenger_cards: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    opponent_cards: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    # Turns taken this round, played or missed; they alternate from the challenger, 3 each.
    turn_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # When the player on turn got the turn; they have one minute (TURN_SECONDS in duels.py) to play a card.
    turn_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Answers to "play again?" after a tie; null until given.
    challenger_rematch: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    opponent_rematch: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    winner_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    forfeited_by: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
