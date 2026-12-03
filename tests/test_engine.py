import math

import numpy as np
import pytest
from pydantic import ValidationError

from app.stress.bundle import DEFAULT_BUNDLE_PATH, Bundle, load_bundle
from app.stress.engine import Position, play_card, resolve_positions, simulate_log_returns, stress_test


@pytest.fixture
def bundle() -> Bundle:
    return load_bundle(str(DEFAULT_BUNDLE_PATH))


def point_impact(bundle, card_code, symbol):
    card = bundle.card(card_code)
    resolved = resolve_positions(bundle, [Position(symbol, symbol, 1.0)])
    log_return = simulate_log_returns(bundle, card, resolved, 1, np.random.default_rng(0), noise_scale=0)
    return float(np.expm1(log_return[0, 0]))


def test_published_bundle_has_six_cards(bundle):
    assert [card.code for card in bundle.cards] == [
        "tightening_shock", "financial_crisis", "pandemic", "war_outbreak", "supply_oil_shock", "won_crash",
    ]


@pytest.mark.parametrize(
    ("card", "symbol", "expected"),
    [
        # Point estimates from 스트레스테스트_전체정리.md section ② (rounded there to whole %).
        ("tightening_shock", "035720", -0.50),  # 카카오
        ("tightening_shock", "035420", -0.34),  # NAVER
        ("financial_crisis", "000660", -0.41),  # SK하이닉스
        ("financial_crisis", "005490", -0.41),  # POSCO홀딩스
        ("pandemic", "090430", -0.21),  # 아모레퍼시픽
        ("war_outbreak", "090430", -0.07),  # 아모레퍼시픽
        ("won_crash", "005380", -0.01),  # 현대차
    ],
)
def test_point_estimates_match_analysis(bundle, card, symbol, expected):
    assert point_impact(bundle, card, symbol) == pytest.approx(expected, abs=0.01)


def test_same_seed_replays_same_attack(bundle):
    card = bundle.card("pandemic")
    positions = [Position("005930", "삼성전자", 0.6), Position("003490", "대한항공", 0.4)]
    assert play_card(bundle, card, positions, seed=42) == play_card(bundle, card, positions, seed=42)
    assert play_card(bundle, card, positions, seed=42) != play_card(bundle, card, positions, seed=43)


def test_unmodeled_holding_gets_no_impact_and_says_why(bundle):
    card = bundle.card("pandemic")
    outcome = play_card(bundle, card, [Position("999999", "모르는종목", 1.0)], seed=1)
    detail = outcome["impact_details"][0]
    assert detail["model_source"] == "unmodeled"
    assert detail["impact_pct"] == 0
    assert "분석 대상이 아닌" in detail["reason"]


def test_reason_names_largest_factor(bundle):
    card = bundle.card("financial_crisis")
    outcome = play_card(bundle, card, [Position("003490", "대한항공", 1.0)], seed=1)
    detail = outcome["impact_details"][0]
    # 대한항공: −0.81 × ln(1.269) is its largest contribution in this card.
    assert detail["top_factor"] == "usdkrw"
    assert detail["reason"] == "대한항공: 원화 약세(환율 민감도 −0.81) 영향이 가장 컸습니다."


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
    }
    data = {
        "analysis_version": "test",
        "factors": [factor],
        "residual_months": ["2020-01", "2020-02", "2020-03", "2020-04"],
        "stocks": {
            "A": {"name": "A", "sector": "항공", "betas": {"x": 1.0}, "sigma": 0.1, "residuals": [0.01, -0.02, 0.03, -0.04]},
            "B": {"name": "B", "sector": "정유", "betas": {"x": 0.5}, "sigma": 0.1, "residuals": [0.02, -0.04, 0.06, -0.08]},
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
    noise_b = log_returns[:, 1] - (0.5 * -0.2)
    # B's residuals are exactly 2x A's, so shared months give exactly 2x noise.
    np.testing.assert_allclose(noise_b, 2 * noise_a, atol=1e-12)


def test_sector_effect_only_hits_matching_sector():
    bundle = small_bundle()
    data = bundle.cards[0].model_dump()
    data["sector_effects"] = [{"sector": "항공", "log_return": -0.15, "narrative": "추가 피해"}]
    card = type(bundle.cards[0]).model_validate(data)
    resolved = resolve_positions(bundle, [Position("A", "A", 0.5), Position("B", "B", 0.5)])
    log_returns = simulate_log_returns(bundle, card, resolved, 1, np.random.default_rng(0), noise_scale=0)
    assert log_returns[0, 0] == pytest.approx(-0.2 - 0.15)
    assert log_returns[0, 1] == pytest.approx(-0.1)


def test_fallback_order_symbol_sector_market():
    market = {"name": "시장", "betas": {"x": 1.0}, "sigma": 0.05}
    sector = {"name": "항공 대리", "betas": {"x": 2.0}, "sigma": 0.05}
    bundle = small_bundle(sector_fallbacks={"항공": sector}, market_fallback=market)
    resolved = resolve_positions(
        bundle,
        [Position("A", "A", 0.3), Position("Z1", "Z1", 0.3, "항공"), Position("Z2", "Z2", 0.4, "기타")],
    )
    assert [item.source for item in resolved] == ["symbol", "sector", "market"]


def test_beta_uncertainty_spreads_results():
    stocks = {"A": {"name": "A", "betas": {"x": 1.0}, "beta_cov": [[0.04]], "sigma": 0.0}}
    bundle = small_bundle(stocks=stocks, residual_months=[])
    resolved = resolve_positions(bundle, [Position("A", "A", 1.0)])
    log_returns = simulate_log_returns(bundle, bundle.cards[0], resolved, 20_000, np.random.default_rng(5))
    assert log_returns[:, 0].mean() == pytest.approx(-0.2, abs=0.002)
    assert log_returns[:, 0].std() == pytest.approx(math.sqrt(0.04) * 0.2, rel=0.03)


def test_serious_mode_median_near_point_estimate(bundle):
    card = bundle.card("tightening_shock")
    result = stress_test(bundle, card, [Position("035720", "카카오", 1.0)], 10_000, seed=11)
    assert result["holdings"][0]["impact"]["median"] == pytest.approx(point_impact(bundle, "tightening_shock", "035720"), abs=0.02)
    assert result["weighted_return"]["p05"] < result["weighted_return"]["median"] < result["weighted_return"]["p95"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"stocks": {"A": {"name": "A", "betas": {"y": 1.0}, "sigma": 0.1}}},
        {"stocks": {"A": {"name": "A", "betas": {"x": 1.0}, "sigma": 0.1, "residuals": [0.1]}}},
        {"stocks": {"A": {"name": "A", "betas": {"x": 1.0}, "sigma": 0.1, "beta_cov": [[-1.0]]}}},
    ],
)
def test_bundle_rejects_inconsistent_data(overrides):
    with pytest.raises(ValidationError):
        small_bundle(**overrides)
