"""Three-card attacks scored in stars: fee, reward and loss per attack, and broken buildings.

`won` goes: an attack now has 0-3 stars. Old attacks keep their numbers with 0 stars.

Revision ID: 0008_attack_stars
Revises: 0007_market_sector
Create Date: 2026-12-08
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0008_attack_stars"
down_revision: Union[str, None] = "0007_market_sector"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MONEY = sa.Numeric(24, 8)


def upgrade() -> None:
    op.drop_column("attacks", "won")
    for name in ("stars", "reward_stars", "loss_stars"):
        op.add_column("attacks", sa.Column(name, sa.Integer(), nullable=False, server_default="0"))
    for name in ("fee", "loss"):
        op.add_column("attacks", sa.Column(name, MONEY, nullable=False, server_default="0"))
    op.add_column(
        "attack_card_results",
        sa.Column("market_return_pct", sa.Numeric(12, 8), nullable=False, server_default="0"),
    )
    op.add_column(
        "attack_card_results", sa.Column("star", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.create_table(
        "broken_buildings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("attack_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False),
        sa.Column("attacker_id", sa.String(length=128), nullable=False),
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("quantity", MONEY, nullable=False),
        sa.Column("price", MONEY, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["attack_id"], ["attacks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_broken_buildings_attack_id", "broken_buildings", ["attack_id"])
    op.create_index("ix_broken_buildings_owner_id", "broken_buildings", ["owner_id"])


def downgrade() -> None:
    op.drop_table("broken_buildings")
    op.drop_column("attack_card_results", "star")
    op.drop_column("attack_card_results", "market_return_pct")
    for name in ("loss", "fee", "loss_stars", "reward_stars", "stars"):
        op.drop_column("attacks", name)
    op.add_column("attacks", sa.Column("won", sa.Boolean(), nullable=False, server_default=sa.false()))
