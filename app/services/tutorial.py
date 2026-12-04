"""First-visit tutorial (기획서 4.1).

start: get 1,000,000 cash -> buy: one 굳건주식 at 1,000,000 (cash 0)
-> attack: a won attack on the tutorial village, +100,000
-> sell: 굳건주식 is now 1,100,000; selling leaves 1,200,000 to start the game with.

The step is read from the player's cash_ledger, so there is no tutorial table.
"""

from decimal import Decimal

from app.stress.engine import Position

STOCK_SYMBOL = "TUTORIAL"  # never a real 6-digit code
STOCK_NAME = "굳건주식"
GRANT = Decimal("1000000")
BUY_PRICE = Decimal("1000000")
SELL_PRICE = Decimal("1100000")  # +10% after the tutorial attack
ATTACK_REWARD = Decimal("100000")
NPC_ID = "tutorial-npc"
# Modeled stocks, so each card visibly hurts at least some buildings.
NPC_VILLAGE = [
    Position("003490", "대한항공", 0.25),
    Position("035720", "카카오", 0.25),
    Position("005490", "POSCO홀딩스", 0.25),
    Position("090430", "아모레퍼시픽", 0.25),
]

STEPS = [("start", "tutorial_grant"), ("buy", "tutorial_buy"), ("attack", "tutorial_reward"), ("sell", "tutorial_sell")]


def step(reasons: set[str]) -> str:
    """The next step, given the reasons already in the player's cash ledger."""
    return next((name for name, reason in STEPS if reason not in reasons), "done")


def stock_price(reasons: set[str]) -> Decimal:
    return SELL_PRICE if "tutorial_reward" in reasons else BUY_PRICE
