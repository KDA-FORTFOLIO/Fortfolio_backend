"""The 8 cards of a raid, dealt for the village under attack (2026-12-10).

A hand of uniformly random cards is mostly cards that move a village about as much as the market,
so a win is luck and the player learns nothing about which crisis hurts which village. A raid hand
spreads out instead, and is still random enough that the same village does not always show the same cards:

- 1 focus card: one of FOCUS_CARDS aimed at the village's largest industry group (KRICS level 2,
  by market value), picked among those that would win a star there. When none is aimed there or
  none would win one: the general card that beats the market by most on this village.
- 2 strong, from the 10 general cards that beat the market by most on this village: one that wins a
  star there, and one more at random.
- 3 weak, from the 10 that beat it least: two that win no star there, and one more at random.
- 2 middle: random from the general cards in between.

So a hand has 3 cards on the winning side (focus, sure win, strong) and 3 on the losing side (two sure
losses, weak), the same rule for every village. When the top 10 hold no winner or the bottom 10 fewer than
two losers, the best (or worst) of them stands in, so a defensive village keeps few winners and a
fragile one keeps few losers.

"Beating the market" is the attack's star rule: the village's weighted return under the card minus the
card's market average, here without company noise (the game plays without it as well). General cards
are every published card but FOCUS_CARDS. The 8 are shuffled so the focus card has no fixed place.
"""

import math
import secrets
from collections import Counter
from random import Random

import numpy as np

from app.krics.taxonomy import GROUPS
from app.stress.bundle import Bundle, Card
from app.stress.engine import Position, ResolvedPosition, resolve_positions, simulate_log_returns

# The 15 sector cards added on 2026-12-09, each aimed at one industry group. pf_credit_crunch is a sector
# card too but older, so it stays a general card.
FOCUS_CARDS = frozenset({
    "oil_recession_2022", "china_commodity_crackdown_2021", "trump_ira_2024", "nk_summit_cancel_2018",
    "us_232_autos_2018", "apple_car_2021", "deepseek_2025", "memory_winter_2024", "us_fdpr_2024",
    "ex_dividend_2021", "sillajen_trial_2019", "hlb_trial_2019", "samsung_bio_audit_2018",
    "china_hallyu_ban_2016", "china_game_rule_2023",
})
BAND = 10  # strong and weak cards come from the top and bottom 10
SURE_WINS = 1  # from the top 10, winning a star
STRONG = 1  # from the rest of the top 10
SURE_LOSSES = 2  # from the bottom 10, winning none
WEAK = 1  # from the rest of the bottom 10
MIDDLE = 2
HAND_SIZE = 1 + SURE_WINS + STRONG + SURE_LOSSES + WEAK + MIDDLE

_GROUP_BY_NAME = {group.name: group.code for group in GROUPS}


def aimed_group(card: Card) -> str | None:
    """The KRICS industry group a sector card was measured on, e.g. 5030."""
    return _GROUP_BY_NAME.get(card.sector_effects[0].sector) if card.sector_effects else None


def holding_group(item: ResolvedPosition) -> str | None:
    if item.source == "symbol" and "|" in item.model.cell:
        return item.model.cell.split("|")[0]
    return item.position.asset_group


def largest_group(resolved: list[ResolvedPosition]) -> str | None:
    weights = Counter()
    for item in resolved:
        group = holding_group(item)
        if group:
            weights[group] += item.position.weight
    return weights.most_common(1)[0][0] if weights else None


def beats_market_by(bundle: Bundle, card: Card, resolved: list[ResolvedPosition], weights: np.ndarray) -> float:
    """Village return under the card minus the card's market average; below 0 wins a star."""
    log_returns = simulate_log_returns(bundle, card, resolved, 1, np.random.default_rng(0), noise_scale=0.0)[0]
    return float(np.expm1(log_returns) @ weights) - math.expm1(card.market_moves["ALL"])


def _sure(band: list[str], n: int, ok, rng: Random) -> list[str]:
    """n random cards of the band that ok() accepts; short of them, the band's first cards stand in."""
    picked = rng.sample([code for code in band if ok(code)], min(n, sum(map(ok, band))))
    return picked + [code for code in band if code not in picked][: n - len(picked)]


def deal_raid_hand(bundle: Bundle, positions: list[Position], rng: Random | None = None) -> list[str]:
    rng = rng or secrets.SystemRandom()
    resolved = resolve_positions(bundle, positions)
    weights = np.array([item.position.weight for item in resolved])
    beat = {card.code: beats_market_by(bundle, card, resolved, weights) for card in bundle.cards}
    general = sorted((card.code for card in bundle.cards if card.code not in FOCUS_CARDS), key=beat.__getitem__)
    if len(general) < 2 * BAND + MIDDLE + 1:  # too few cards to rank: a plain random hand
        return rng.sample([card.code for card in bundle.cards], min(HAND_SIZE, len(bundle.cards)))

    group = largest_group(resolved)
    aimed = [
        card.code for card in bundle.cards
        if card.code in FOCUS_CARDS and group is not None and aimed_group(card) == group and beat[card.code] < 0
    ]
    focus = rng.choice(aimed) if aimed else general.pop(0)
    top, middle, bottom = general[:BAND], general[BAND:-BAND], general[-BAND:][::-1]  # bottom: worst first
    wins = _sure(top, SURE_WINS, lambda code: beat[code] < 0, rng)
    losses = _sure(bottom, SURE_LOSSES, lambda code: beat[code] >= 0, rng)
    hand = [
        focus,
        *wins,
        *rng.sample([code for code in top if code not in wins], STRONG),
        *losses,
        *rng.sample([code for code in bottom if code not in losses], WEAK),
        *rng.sample(middle, MIDDLE),
    ]
    rng.shuffle(hand)
    return hand
