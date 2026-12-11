from random import Random

import numpy as np
import pytest

from app.stress.bundle import get_bundle
from app.stress.engine import Position, resolve_positions
from app.services.raid_hand import (
    BAND, FOCUS_CARDS, HAND_SIZE, aimed_group, beats_market_by, deal_raid_hand, largest_group,
)
from tests.test_api import ATTACKER, DEFENDER, attack_body, seed_village

SEMICONDUCTORS = [Position("005930", "삼성전자", 0.6), Position("000660", "SK하이닉스", 0.4)]
STAPLES = [Position("004370", "농심", 0.5), Position("271560", "오리온", 0.3), Position("033780", "KT&G", 0.2)]


def ranked(positions):
    """General cards from most to least market-beating, and each card's margin."""
    bundle = get_bundle()
    resolved = resolve_positions(bundle, positions)
    weights = np.array([p.weight for p in positions])
    beat = {card.code: beats_market_by(bundle, card, resolved, weights) for card in bundle.cards}
    general = sorted((c.code for c in bundle.cards if c.code not in FOCUS_CARDS), key=beat.__getitem__)
    return general, beat


def test_focus_cards_are_the_fifteen_sector_cards():
    bundle = get_bundle()
    assert all(bundle.card(code).kind == "sector" and aimed_group(bundle.card(code)) for code in FOCUS_CARDS)
    assert len(FOCUS_CARDS) == 15 and len(bundle.cards) - len(FOCUS_CARDS) == 42


def test_raid_hand_for_a_semiconductor_village():
    general, beat = ranked(SEMICONDUCTORS)
    assert largest_group(resolve_positions(get_bundle(), SEMICONDUCTORS)) == "5030"
    aimed = {"deepseek_2025", "memory_winter_2024", "us_fdpr_2024"}
    assert all(beat[code] < 0 for code in aimed)  # all three win a star here
    hands = set()
    for seed in range(60):
        hand = deal_raid_hand(get_bundle(), SEMICONDUCTORS, Random(seed))
        assert len(hand) == len(set(hand)) == HAND_SIZE
        focus = [code for code in hand if code in FOCUS_CARDS]
        assert len(focus) == 1 and focus[0] in aimed
        rest = [code for code in hand if code not in FOCUS_CARDS]
        top = [code for code in rest if code in general[:BAND]]
        bottom = [code for code in rest if code in general[-BAND:]]
        assert len(top) == 2 and any(beat[code] < 0 for code in top)  # one sure win among them
        assert len(bottom) == 3 and sum(beat[code] >= 0 for code in bottom) >= 2  # two sure losses
        assert sum(code in general[BAND:-BAND] for code in rest) == 2
        hands.add(frozenset(hand))
    assert len(hands) > 50  # random enough that a village does not keep showing the same cards


def test_raid_hand_without_a_focus_card_takes_the_best_general_card():
    general, beat = ranked(STAPLES)  # consumer staples: no sector card is aimed there
    winners = [code for code in general if beat[code] < 0]
    for seed in range(30):
        hand = deal_raid_hand(get_bundle(), STAPLES, Random(seed))
        assert not FOCUS_CARDS & set(hand) and general[0] in hand
        rest = set(hand) - {general[0]}
        top = rest & set(general[1:BAND + 1])
        assert len(top) == 2 and len(rest & set(general[-BAND:])) == 3
        # a defensive village: the sure win is its next winner, or the best card when there is none
        assert any(beat[code] < 0 for code in top) if len(winners) > 1 else general[1] in top


@pytest.mark.anyio
async def test_raid_hand_is_dealt_for_the_target_and_only_attacks_it(client):
    await seed_village("defender", [("005930", "삼성전자", 10, 70000), ("000660", "SK하이닉스", 2, 200000)])
    await seed_village("other")
    url = "/api/v1/hand/me"
    first = [c["code"] for c in (await client.get(url, params={"target": "defender"}, headers=ATTACKER)).json()]
    assert len(first) == 8 and len(FOCUS_CARDS & set(first)) == 1
    again = await client.get(url, params={"target": "defender"}, headers=ATTACKER)
    assert [c["code"] for c in again.json()] == first  # kept: no redealing by asking again

    elsewhere = await client.post("/api/v1/attacks", json=attack_body("other", first[:3]), headers=ATTACKER)
    assert elsewhere.status_code == 409
    played = await client.post("/api/v1/attacks", json=attack_body("defender", first[:3]), headers=ATTACKER)
    assert played.status_code == 201, played.text

    assert (await client.get(url, params={"target": "attacker"}, headers=ATTACKER)).status_code == 422
    assert (await client.get(url, params={"target": "ghost"}, headers=ATTACKER)).status_code == 404
    other = [c["code"] for c in (await client.get(url, params={"target": "other"}, headers=ATTACKER)).json()]
    plain = [c["code"] for c in (await client.get(url, headers=ATTACKER)).json()]
    assert len(other) == len(plain) == 8
    assert (await client.get(url, headers=ATTACKER)).json() == (await client.get(url, headers=ATTACKER)).json()
    assert (await client.get(url, params={"target": "defender"}, headers=DEFENDER)).status_code == 422
