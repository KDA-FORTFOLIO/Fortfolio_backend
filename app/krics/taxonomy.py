"""KRICS (KRX Industry Classification Standard) levels 1 and 2.

KRX publishes per-stock results for these two levels only: 9 sectors and 24
industry groups. Codes and names are copied from the KRX index site's
"KRICS 산업분류 > 산업별 종목현황" page; slugs are ours, for frontend asset
names (village theme = sector slug, building art = group slug).

Migration 0002 seeds the same rows. Change both together.

OWN holds what is not KRICS: one sector and group, "시장", for ETFs that hold a whole market
(KODEX 200 and the like), which belong to no industry. Migration 0007 seeds those rows.
"""

from typing import NamedTuple


class KricsEntry(NamedTuple):
    code: str
    level: int
    name: str
    slug: str
    parent_code: str | None


SECTORS: list[KricsEntry] = [
    KricsEntry("10", 1, "에너지화학", "energy_chemicals", None),
    KricsEntry("20", 1, "소재", "materials", None),
    KricsEntry("30", 1, "산업재", "industrials", None),
    KricsEntry("40", 1, "모빌리티", "mobility", None),
    KricsEntry("50", 1, "정보기술", "information_technology", None),
    KricsEntry("60", 1, "금융 및 부동산", "financials_real_estate", None),
    KricsEntry("70", 1, "소비재", "consumer", None),
    KricsEntry("80", 1, "헬스케어", "healthcare", None),
    KricsEntry("90", 1, "미디어·콘텐츠", "media_content", None),
]

GROUPS: list[KricsEntry] = [
    KricsEntry("1010", 2, "에너지", "energy", "10"),
    KricsEntry("1020", 2, "기초 화학", "basic_chemicals", "10"),
    KricsEntry("1030", 2, "유틸리티", "utilities", "10"),
    KricsEntry("2010", 2, "소재", "materials_group", "20"),
    KricsEntry("3010", 2, "자본재", "capital_goods", "30"),
    KricsEntry("3020", 2, "배터리 및 전기 장비", "batteries_electrical", "30"),
    KricsEntry("3030", 2, "기업 서비스", "business_services", "30"),
    KricsEntry("3040", 2, "무역 및 물류 서비스", "trade_logistics", "30"),
    KricsEntry("3050", 2, "복합 기업", "conglomerates", "30"),
    KricsEntry("4010", 2, "자동차 및 부품", "autos_parts", "40"),
    KricsEntry("4020", 2, "모빌리티 서비스", "mobility_services", "40"),
    KricsEntry("5010", 2, "IT 소프트웨어", "it_software", "50"),
    KricsEntry("5020", 2, "IT 하드웨어", "it_hardware", "50"),
    KricsEntry("5030", 2, "반도체 및 디스플레이", "semiconductors_display", "50"),
    KricsEntry("5040", 2, "IT 서비스", "it_services", "50"),
    KricsEntry("6010", 2, "금융", "financials", "60"),
    KricsEntry("6020", 2, "부동산", "real_estate", "60"),
    KricsEntry("7010", 2, "필수소비재", "consumer_staples", "70"),
    KricsEntry("7020", 2, "자유소비재", "consumer_discretionary", "70"),
    KricsEntry("8010", 2, "헬스케어 제품 및 서비스", "healthcare_products_services", "80"),
    KricsEntry("8020", 2, "제약 및 바이오", "pharma_bio", "80"),
    KricsEntry("9010", 2, "통신 서비스", "telecom_services", "90"),
    KricsEntry("9020", 2, "미디어", "media", "90"),
    KricsEntry("9030", 2, "콘텐츠", "content", "90"),
]

ALL: list[KricsEntry] = SECTORS + GROUPS

MARKET_SECTOR = KricsEntry("00", 1, "시장", "market", None)
MARKET_GROUP = KricsEntry("0010", 2, "시장 지수", "market_index", "00")
OWN: list[KricsEntry] = [MARKET_SECTOR, MARKET_GROUP]

GROUP_CODES: frozenset[str] = frozenset(g.code for g in GROUPS) | {MARKET_GROUP.code}


def sector_of(group_code: str) -> str:
    """Industry group 5030 belongs to sector 50."""
    if group_code not in GROUP_CODES:
        raise ValueError(f"unknown KRICS industry group: {group_code!r}")
    return group_code[:2]
