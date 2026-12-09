import math

import numpy as np
import pytest
from pydantic import ValidationError

from app.stress.bundle import DEFAULT_BUNDLE_PATH, Bundle, load_bundle
from app.stress.engine import Position, play_card, resolve_positions, simulate_log_returns


@pytest.fixture
def bundle() -> Bundle:
    return load_bundle(str(DEFAULT_BUNDLE_PATH))


def point_impact(bundle, card_code, symbol):
    card = bundle.card(card_code)
    resolved = resolve_positions(bundle, [Position(symbol, symbol, 1.0)])
    log_return = simulate_log_returns(bundle, card, resolved, 1, np.random.default_rng(0), noise_scale=0)
    return float(np.expm1(log_return[0, 0]))


def test_published_bundle_cards(bundle):
    codes = [card.code for card in bundle.cards]
    # the original cards that passed stay first, in order
    assert codes[:4] == ["tightening_shock", "financial_crisis", "pandemic", "war_outbreak"]
    kinds = [card.kind for card in bundle.cards]
    # low-confidence cards (all factor cards among them) are not published
    assert (kinds.count("event"), kinds.count("sector"), kinds.count("factor")) == (45, 16, 0)
    for card in bundle.cards:
        assert card.confidence in {"high", "medium"} and card.confidence_note


def test_event_card_replays_the_real_sector_move(bundle):
    card = bundle.card("pandemic")
    model = bundle.stocks["005930"]
    assert point_impact(bundle, "pandemic", "005930") == pytest.approx(math.expm1(model.beta * card.sector_moves[model.cell]))


def test_sector_card_replays_the_real_sector_move(bundle):
    # The industry cards added 2026-12-09 go through the same replay: beta x the cell's real move.
    card = bundle.card("deepseek_2025")
    model = bundle.stocks["000660"]
    assert point_impact(bundle, "deepseek_2025", "000660") == pytest.approx(math.expm1(model.beta * card.sector_moves[model.cell]))
    assert card.sector_moves["5030|ALL"] < card.sector_moves["ALL"]


def test_every_krics_stock_gets_a_model(bundle):
    import csv

    with open(DEFAULT_BUNDLE_PATH.parent / "krics_stocks.csv", encoding="utf-8") as f:
        symbols = [row["symbol"] for row in csv.DictReader(f)]
    positions = [Position(s, s, 1.0) for s in symbols + ["999999"]]
    assert {item.source for item in resolve_positions(bundle, positions)} <= {"symbol", "market"}


def test_tightening_hits_growth_harder_than_telecom(bundle):
    # In 2022 software fell much further than telecom; the replay keeps that.
    assert point_impact(bundle, "tightening_shock", "035720") < point_impact(bundle, "tightening_shock", "017670")


def test_same_seed_replays_same_attack(bundle):
    card = bundle.card("pandemic")
    positions = [Position("005930", "삼성전자", 0.6), Position("003490", "대한항공", 0.4)]
    assert play_card(bundle, card, positions, seed=42) == play_card(bundle, card, positions, seed=42)
    other = play_card(bundle, card, positions, seed=43)
    if bundle.params.game_noise_scale > 0:
        assert play_card(bundle, card, positions, seed=42) != other  # another seed draws other months
    else:
        assert play_card(bundle, card, positions, seed=42) == other  # no luck: every attack gives the same result


def test_unmodeled_holding_gets_no_impact_and_says_why():
    bundle = small_bundle()
    outcome = play_card(bundle, bundle.cards[0], [Position("999999", "모르는종목", 1.0)], seed=1)
    detail = outcome["impact_details"][0]
    assert detail["model_source"] == "unmodeled"
    assert detail["impact_pct"] == 0
    assert "분석 대상이 아닌" in detail["reason"]


def test_reason_splits_market_sector_and_stock():
    stocks = {"A": {"name": "A", "sector": "항공", "cell": "G1|KOSPI", "beta": 1.5, "sigma": 0.1}}
    bundle = small_bundle(stocks=stocks, residual_months=[])
    detail = play_card(bundle, bundle.cards[0], [Position("A", "A종목", 1.0)], seed=1)["impact_details"][0]
    parts = detail["factor_contributions"]
    assert parts == pytest.approx({"market": -0.15, "sector": -0.05, "stock": -0.1})
    assert sum(parts.values()) == pytest.approx(1.5 * -0.2)
    assert detail["top_factor"] == "market"
    assert detail["reason"] == (
        "A종목: 이 사건 때 코스피 종목 평균 −13.9%, 항공 업종 평균 −18.1%. "
        "이 종목은 업종 움직임의 1.50배로 반응해 예상 −25.9%입니다."
    )


def test_weighted_and_equal_portfolio_returns(bundle):
    card = bundle.card("tightening_shock")
    positions = [Position("035720", "카카오", 0.9), Position("010950", "S-Oil", 0.1)]
    outcome = play_card(bundle, card, positions, seed=7)
    impacts = [detail["impact_pct"] for detail in outcome["impact_details"]]
    assert outcome["weighted_return_pct"] == pytest.approx(0.9 * impacts[0] + 0.1 * impacts[1], abs=1e-7)
    assert outcome["equal_weight_return_pct"] == pytest.approx(sum(impacts) / 2, abs=1e-7)


def small_bundle(**overrides) -> Bundle:
    factor = {"code": "x", "name": "X", "sensitivity_label": "X", "unit": "log", "up_label": "X↑", "down_label": "X↓"}
    card = {
        "code": "c", "name": "C", "event_type": "acute", "summary": "", "event": "", "commentary": "",
        "rarity_text": "", "baseline": {"label": "", "start": "2020-01-01", "end": "2020-02-01"},
        "horizon_months": 3, "shock": {"x": -0.2}, "sector_effects": [],
        "sector_moves": {"G1|KOSPI": -0.2, "G2|KOSPI": -0.1, "G1|ALL": -0.2, "G2|ALL": -0.1, "ALL": -0.15},
        "market_moves": {"KOSPI": -0.15, "KOSDAQ": -0.15, "ALL": -0.15},
    }
    data = {
        "analysis_version": "test",
        "factors": [factor],
        "residual_months": ["2020-01", "2020-02", "2020-03", "2020-04"],
        "stocks": {
            "A": {"name": "A", "sector": "항공", "cell": "G1|KOSPI", "beta": 1.0, "sigma": 0.1,
                  "residuals": [0.01, -0.02, 0.03, -0.04]},
            "B": {"name": "B", "sector": "정유", "cell": "G2|KOSPI", "beta": 1.0, "sigma": 0.1,
                  "residuals": [0.02, -0.04, 0.06, -0.08]},
        },
        "cards": [card],
    }
    data.update(overrides)
    return Bundle.model_validate(data)


def test_residual_bootstrap_shares_months_across_stocks():
    bundle = small_bundle()
    card = bundle.cards[0]
    resolved = resolve_positions(bundle, [Position("A", "A", 0.5), Position("B", "B", 0.5)])
    log_returns = simulate_log_returns(bundle, card, resolved, 500, np.random.default_rng(3))
    noise_a = log_returns[:, 0] - (1.0 * -0.2)
    noise_b = log_returns[:, 1] - (1.0 * -0.1)
    # B's residuals are exactly 2x A's, so shared months give exactly 2x noise.
    np.testing.assert_allclose(noise_b, 2 * noise_a, atol=1e-12)


def test_sector_effect_is_story_only():
    # The replay already holds the sector's own move; the effect only adds its narrative.
    bundle = small_bundle()
    data = bundle.cards[0].model_dump()
    data["sector_effects"] = [{"sector": "항공", "log_return": -0.15, "narrative": "추가 피해"}]
    card = type(bundle.cards[0]).model_validate(data)
    resolved = resolve_positions(bundle, [Position("A", "A", 0.5), Position("B", "B", 0.5)])
    log_returns = simulate_log_returns(bundle, card, resolved, 1, np.random.default_rng(0), noise_scale=0)
    assert log_returns[0].tolist() == pytest.approx([-0.2, -0.1])
    details = play_card(bundle, card, [Position("A", "A", 0.5), Position("B", "B", 0.5)], seed=1)["impact_details"]
    assert details[0]["reason"].endswith("추가 피해") and details[1]["sector_effect"] is None


def test_fallback_order_symbol_sector_market():
    market = {"name": "시장", "cell": "ALL", "beta": 1.0, "sigma": 0.05}
    sector = {"name": "항공 대리", "cell": "G1|ALL", "beta": 1.0, "sigma": 0.05}
    bundle = small_bundle(sector_fallbacks={"항공": sector}, market_fallback=market)
    resolved = resolve_positions(
        bundle,
        [Position("A", "A", 0.3), Position("Z1", "Z1", 0.3, "항공"), Position("Z2", "Z2", 0.4, "기타")],
    )
    assert [item.source for item in resolved] == ["symbol", "sector", "market"]
    log_returns = simulate_log_returns(bundle, bundle.cards[0], resolved, 1, np.random.default_rng(0), noise_scale=0)
    assert log_returns[0].tolist() == pytest.approx([-0.2, -0.2, -0.15])


@pytest.mark.parametrize(
    "overrides",
    [
        {"stocks": {"A": {"name": "A", "cell": "G9|KOSPI", "beta": 1.0, "sigma": 0.1}}},
        {"stocks": {"A": {"name": "A", "cell": "G1|KOSPI", "beta": 1.0, "sigma": 0.1, "residuals": [0.1]}}},
        {"stocks": {"A": {"name": "A", "cell": "G1|KOSPI", "beta": float("nan"), "sigma": 0.1}}},
    ],
)
def test_bundle_rejects_inconsistent_data(overrides):
    with pytest.raises(ValidationError):
        small_bundle(**overrides)
