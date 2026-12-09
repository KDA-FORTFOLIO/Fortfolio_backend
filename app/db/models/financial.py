from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.game import utc_now


class DartCorp(Base):
    """DART's company code for a listed stock, from its corpCode.xml; the whole table is replaced on each reload."""

    __tablename__ = "dart_corps"

    stock_code: Mapped[str] = mapped_column(String(6), primary_key=True)
    corp_code: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(String(100))
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class FinancialYearRecord(Base):
    """One business year of a stock's key accounts from DART's API, in millions of won (백만원).

    Years the server has not fetched come from app/data/financials.json; a row here wins over the file.
    """

    __tablename__ = "financial_years"

    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    year: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    statement: Mapped[str] = mapped_column(String(4))  # 연결 or 별도
    revenue: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    operating_income: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    pretax_income: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    net_income: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    current_assets: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    assets: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    current_liabilities: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    liabilities: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    capital_stock: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    retained_earnings: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    equity: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    report: Mapped[str] = mapped_column(String(14))  # DART 접수번호 (rcept_no) of the report the year came from
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class FinancialCheck(Base):
    """When the server last asked DART about a stock, so it asks again only when a newer report can be out.

    status: ok, no_data (DART has no annual report for the year asked), no_corp (no DART code), error.
    """

    __tablename__ = "financial_checks"

    symbol: Mapped[str] = mapped_column(String(20), primary_key=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    latest_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(10))
