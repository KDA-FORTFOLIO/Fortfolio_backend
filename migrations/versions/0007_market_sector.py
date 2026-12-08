"""A "시장" sector and group for ETFs that hold a whole market.

Not KRICS: KODEX 200 and the like belong to no industry, and the stock master needs a
sector for every row. A copy of OWN in app/krics/taxonomy.py.

Revision ID: 0007_market_sector
Revises: 0006_push_subscriptions
Create Date: 2026-12-08
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007_market_sector"
down_revision: Union[str, None] = "0006_push_subscriptions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OWN_ROWS = [
    ("00", 1, "시장", "market", None),
    ("0010", 2, "시장 지수", "market_index", "00"),
]

krics = sa.table(
    "krics_sectors",
    sa.column("code", sa.String), sa.column("level", sa.SmallInteger), sa.column("name", sa.String),
    sa.column("slug", sa.String), sa.column("parent_code", sa.String),
)


def upgrade() -> None:
    op.bulk_insert(krics, [dict(zip(("code", "level", "name", "slug", "parent_code"), row)) for row in OWN_ROWS])


def downgrade() -> None:
    op.execute("DELETE FROM stocks WHERE sector_code = '00'")
    op.execute("DELETE FROM krics_sectors WHERE code = '0010'")
    op.execute("DELETE FROM krics_sectors WHERE code = '00'")
