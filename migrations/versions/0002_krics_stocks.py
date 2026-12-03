"""KRICS sectors and the stock master that maps each symbol to one.

krics_sectors is seeded here with KRICS levels 1-2 (9 sectors, 24 industry
groups), a copy of app/krics/taxonomy.py. Stocks are loaded separately with
`python -m app.krics load`, since KRX reclassifies them every April.

Revision ID: 0002_krics_stocks
Revises: 0001_portfolios_attacks
Create Date: 2026-12-03
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_krics_stocks"
down_revision: Union[str, None] = "0001_portfolios_attacks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

KRICS_ROWS = [
    ("10", 1, "에너지화학", "energy_chemicals", None),
    ("20", 1, "소재", "materials", None),
    ("30", 1, "산업재", "industrials", None),
    ("40", 1, "모빌리티", "mobility", None),
    ("50", 1, "정보기술", "information_technology", None),
    ("60", 1, "금융 및 부동산", "financials_real_estate", None),
    ("70", 1, "소비재", "consumer", None),
    ("80", 1, "헬스케어", "healthcare", None),
    ("90", 1, "미디어·콘텐츠", "media_content", None),
    ("1010", 2, "에너지", "energy", "10"),
    ("1020", 2, "기초 화학", "basic_chemicals", "10"),
    ("1030", 2, "유틸리티", "utilities", "10"),
    ("2010", 2, "소재", "materials_group", "20"),
    ("3010", 2, "자본재", "capital_goods", "30"),
    ("3020", 2, "배터리 및 전기 장비", "batteries_electrical", "30"),
    ("3030", 2, "기업 서비스", "business_services", "30"),
    ("3040", 2, "무역 및 물류 서비스", "trade_logistics", "30"),
    ("3050", 2, "복합 기업", "conglomerates", "30"),
    ("4010", 2, "자동차 및 부품", "autos_parts", "40"),
    ("4020", 2, "모빌리티 서비스", "mobility_services", "40"),
    ("5010", 2, "IT 소프트웨어", "it_software", "50"),
    ("5020", 2, "IT 하드웨어", "it_hardware", "50"),
    ("5030", 2, "반도체 및 디스플레이", "semiconductors_display", "50"),
    ("5040", 2, "IT 서비스", "it_services", "50"),
    ("6010", 2, "금융", "financials", "60"),
    ("6020", 2, "부동산", "real_estate", "60"),
    ("7010", 2, "필수소비재", "consumer_staples", "70"),
    ("7020", 2, "자유소비재", "consumer_discretionary", "70"),
    ("8010", 2, "헬스케어 제품 및 서비스", "healthcare_products_services", "80"),
    ("8020", 2, "제약 및 바이오", "pharma_bio", "80"),
    ("9010", 2, "통신 서비스", "telecom_services", "90"),
    ("9020", 2, "미디어", "media", "90"),
    ("9030", 2, "콘텐츠", "content", "90"),
]


def upgrade() -> None:
    krics = op.create_table(
        "krics_sectors",
        sa.Column("code", sa.String(length=4), nullable=False),
        sa.Column("level", sa.SmallInteger(), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("slug", sa.String(length=60), nullable=False),
        sa.Column("parent_code", sa.String(length=4), nullable=True),
        sa.ForeignKeyConstraint(["parent_code"], ["krics_sectors.code"]),
        sa.PrimaryKeyConstraint("code"),
        sa.UniqueConstraint("slug"),
    )
    op.bulk_insert(
        krics,
        [
            {"code": code, "level": level, "name": name, "slug": slug, "parent_code": parent}
            for code, level, name, slug, parent in KRICS_ROWS
        ],
    )

    op.create_table(
        "stocks",
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("market", sa.String(length=10), nullable=False),
        sa.Column("sector_code", sa.String(length=4), nullable=False),
        sa.Column("group_code", sa.String(length=4), nullable=False),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("classified_on", sa.Date(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["sector_code"], ["krics_sectors.code"]),
        sa.ForeignKeyConstraint(["group_code"], ["krics_sectors.code"]),
        sa.PrimaryKeyConstraint("symbol"),
    )
    op.create_index("ix_stocks_sector_code", "stocks", ["sector_code"])
    op.create_index("ix_stocks_group_code", "stocks", ["group_code"])

    for table in ["krics_sectors", "stocks"]:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    op.drop_index("ix_stocks_group_code", table_name="stocks")
    op.drop_index("ix_stocks_sector_code", table_name="stocks")
    op.drop_table("stocks")
    op.drop_table("krics_sectors")
