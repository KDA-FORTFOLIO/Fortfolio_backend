from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.models.game import utc_now


class KricsSector(Base):
    """KRICS level 1 (9 sectors, code "50") and level 2 (24 groups, code "5030")."""

    __tablename__ = "krics_sectors"

    code: Mapped[str] = mapped_column(String(4), primary_key=True)
    level: Mapped[int] = mapped_column(SmallInteger)
    name: Mapped[str] = mapped_column(String(60))
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    parent_code: Mapped[str | None] = mapped_column(ForeignKey("krics_sectors.code"), nullable=True)


class Stock(Base):
    """Stock master: which KRICS sector and group a symbol belongs to.

    source "krx": loaded from KRX's published classification (KOSPI/KOSDAQ).
    source "manual": our own call from app/data/stock_sector_overrides.csv, to
    correct a domestic stock (or, later, a foreign one); it wins over the KRX row.
    """

    __tablename__ = "stocks"

    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    market: Mapped[str] = mapped_column(String(10))
    sector_code: Mapped[str] = mapped_column(ForeignKey("krics_sectors.code"), index=True)
    group_code: Mapped[str] = mapped_column(ForeignKey("krics_sectors.code"), index=True)
    source: Mapped[str] = mapped_column(String(10))
    classified_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    sector: Mapped[KricsSector] = relationship(foreign_keys=[sector_code], lazy="joined")
    group: Mapped[KricsSector] = relationship(foreign_keys=[group_code], lazy="joined")
