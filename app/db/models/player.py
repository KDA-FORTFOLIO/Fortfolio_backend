from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.game import utc_now


class Player(Base):
    """A nickname is the player's id: portfolios and attacks store it as owner/attacker/defender id."""

    __tablename__ = "players"
    __table_args__ = (CheckConstraint("best_tier_rank BETWEEN 0 AND 5", name="ck_players_best_tier_rank"),)

    nickname: Mapped[str] = mapped_column(String(16), primary_key=True)
    pin_hash: Mapped[str] = mapped_column(String(200))
    # sha256 of the current session token. shortcut: one session per player, so entering
    # on a second device signs the first out; add a sessions table if that bothers players.
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)
    # Profile picture key chosen in the app (a badge or a 키우마 pose); null shows the default.
    icon: Mapped[str | None] = mapped_column(String(32), nullable=True)
    best_tier_rank: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class PushSubscription(Base):
    """Where a player's notifications go: the browser or installed web app they are signed in on.

    One per player (a player has one session), and one player per device: saving a
    subscription takes its endpoint away from whoever had it before.
    """

    __tablename__ = "push_subscriptions"

    owner_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    endpoint: Mapped[str] = mapped_column(Text)
    p256dh: Mapped[str] = mapped_column(String(128))
    auth: Mapped[str] = mapped_column(String(64))


class Friendship(Base):
    """One row per pair of players, names in sorted order so a pair can never have two rows.

    Pending until the other player accepts (accepted_at set); deleting the row unfriends both.
    """

    __tablename__ = "friendships"

    player_a: Mapped[str] = mapped_column(String(16), primary_key=True)
    player_b: Mapped[str] = mapped_column(String(16), primary_key=True, index=True)
    requester_id: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
