"""Learning mode stages 1-8 become one-sector card-quiz villages with fixed cards (2026-12-09).

The quiz no longer deals cards, so quest_quizzes goes. Clears move with their village: 약초 마을 and 쇳물
마을 are now stages 5 and 6; 네 갈래 요새 (old 5) and 상점 거리 (old 6) left the game, so their clears go.
Stages 9-14 keep their codes. Downgrade does not bring the dropped clears back.

Revision ID: 0016_quest_stages_1_8
Revises: 0015_subquest_boxes
Create Date: 2026-12-09
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0016_quest_stages_1_8"
down_revision: Union[str, None] = "0015_subquest_boxes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_table("quest_quizzes")
    op.execute("DELETE FROM quest_progress WHERE quest_code IN ('stage_5', 'stage_6')")
    op.execute("UPDATE quest_progress SET quest_code = 'stage_5' WHERE quest_code = 'stage_7'")
    op.execute("UPDATE quest_progress SET quest_code = 'stage_6' WHERE quest_code = 'stage_8'")


def downgrade() -> None:
    op.execute("UPDATE quest_progress SET quest_code = 'stage_8' WHERE quest_code = 'stage_6'")
    op.execute("UPDATE quest_progress SET quest_code = 'stage_7' WHERE quest_code = 'stage_5'")
    op.create_table(
        "quest_quizzes",
        sa.Column("owner_id", sa.String(128), primary_key=True),
        sa.Column("quest_code", sa.String(80), primary_key=True),
        sa.Column("card_codes", sa.JSON(), nullable=False),
        sa.Column("answer", sa.String(80), nullable=False),
        sa.Column("dealt_at", sa.DateTime(timezone=True), nullable=False),
    )
