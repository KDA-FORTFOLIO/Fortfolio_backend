"""Learning mode: 15 NPC valleys in three chapters (app/data/quests.json, the app's STAGES; 2026-12-09 request).

Stages 1-8 are one-sector villages played as a card quiz: four fixed cards, one that hit
the village's sector and three that did not. A card is played one at a time; a wrong one only
shows its impact, the right one clears the valley. Stages 9-15 are portfolio villages attacked
like PvP with three cards from the hand, a success when one card hurts the village more than
its market average. There are no stars: the first success pays CLEAR_REWARD[chapter] (two stars
of the old rule); later ones pay nothing. Chapters are 0-2, as the app numbers them.
"""

import math
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, TypeAdapter, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.game import destruction, play_cards, take_hand
from app.core.auth import current_user_id
from app.db.models import QuestProgress
from app.db.session import get_db
from app.schemas.economy import QuestAttackView, QuestPlayView, QuestView, QuizImpactView
from app.schemas.game import AttackCardResultView
from app.services.economy import add_cash, cash_balance
from app.stress.bundle import Bundle, Card, get_bundle
from app.stress.engine import Position

router = APIRouter(prefix="/quests", tags=["quests"])

QUESTS_PATH = Path(__file__).resolve().parents[2] / "data" / "quests.json"
# First success, by chapter: two stars of the old 30,000 / 50,000 / 100,000 a star (2026-12-09).
CLEAR_REWARD = {0: Decimal("60000"), 1: Decimal("100000"), 2: Decimal("200000")}


class QuestHolding(BaseModel):
    symbol: str
    name: str
    weight: float = Field(gt=0)


class QuestDef(BaseModel):
    code: str = Field(pattern=r"^[a-z0-9_]{1,80}$")
    title: str
    chapter: int = Field(ge=0, le=len(CLEAR_REWARD) - 1)
    sector_code: str | None = None
    holdings: list[QuestHolding] = Field(min_length=1)
    # Quiz valleys only: the four cards to choose from, and the one that hit the sector.
    cards: list[str] | None = Field(default=None, min_length=4, max_length=4)
    answer: str | None = None

    @model_validator(mode="after")
    def _quiz(self):
        if (self.cards is None) != (self.answer is None):
            raise ValueError(f"{self.code}: a quiz needs both cards and answer")
        if self.cards is not None and (len(set(self.cards)) != 4 or self.answer not in self.cards):
            raise ValueError(f"{self.code}: four different cards, the answer among them")
        return self


class AttackQuestInput(BaseModel):
    card_codes: list[str] = Field(min_length=3, max_length=3)


class PlayInput(BaseModel):
    card_code: str = Field(min_length=1, max_length=80)


@lru_cache
def quest_defs() -> dict[str, QuestDef]:
    quests = TypeAdapter(list[QuestDef]).validate_json(QUESTS_PATH.read_text(encoding="utf-8"))
    return {quest.code: quest for quest in quests}


def _mode(quest: QuestDef) -> str:
    return "quiz" if quest.answer else "battle"


def _view(quest: QuestDef, cleared: bool) -> QuestView:
    return QuestView(
        **quest.model_dump(exclude={"answer"}), mode=_mode(quest), reward=CLEAR_REWARD[quest.chapter], cleared=cleared
    )


def _quest(code: str) -> QuestDef:
    quest = quest_defs().get(code)
    if quest is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Quest not found")
    return quest


async def _cleared(db: AsyncSession, user_id: str, quest_code: str) -> bool:
    found = await db.scalar(
        select(QuestProgress.id).where(QuestProgress.owner_id == user_id, QuestProgress.quest_code == quest_code)
    )
    return found is not None


async def _succeed(db: AsyncSession, user_id: str, quest: QuestDef) -> Decimal:
    """Record the success; the reward, paid on the first one only. The caller commits."""
    from app.services import subquests  # imported here: it imports quest_defs from this module

    await subquests.record_clear(db, user_id, quest.code)  # a repeat counts for the sub-quest too
    if await _cleared(db, user_id, quest.code):
        return Decimal(0)
    db.add(QuestProgress(owner_id=user_id, quest_code=quest.code))  # unique per player and valley: never paid twice
    add_cash(db, user_id, CLEAR_REWARD[quest.chapter], "quest_reward", quest.code)
    return CLEAR_REWARD[quest.chapter]


def sector_only_impact(bundle: Bundle, card: Card, quest: QuestDef) -> QuizImpactView:
    """The card's own sector move (its sector_effects) on the village, leaving out the market it moved with.

    A card that hit another sector does nothing here, which is what the quiz teaches.
    """
    effects = {effect.sector: effect.log_return for effect in card.sector_effects}
    holdings = []
    for item in quest.holdings:
        model = bundle.stocks.get(item.symbol)
        move = effects.get(model.sector, 0.0) if model else 0.0
        impact = math.expm1(model.beta * move) if model else 0.0
        holdings.append({"symbol": item.symbol, "name": item.name, "weight": item.weight, "impact_pct": round(impact, 8)})
    total = sum(h["weight"] * h["impact_pct"] for h in holdings)
    return QuizImpactView(weighted_return_pct=Decimal(str(round(total, 8))), holdings=holdings)


@router.get("", response_model=list[QuestView])
async def list_quests(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Every valley, how it is played (a quiz carries its four cards), and whether this player cleared it."""
    cleared = set(await db.scalars(select(QuestProgress.quest_code).where(QuestProgress.owner_id == user_id)))
    return [_view(quest, code in cleared) for code, quest in quest_defs().items()]


@router.post("/{quest_code}/play", response_model=QuestPlayView)
async def play_quiz_card(
    quest_code: str,
    payload: PlayInput,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """Play one of a quiz valley's four cards. Wrong: nothing is recorded, play another. Right: cleared."""
    quest = _quest(quest_code)
    if _mode(quest) != "quiz":
        raise HTTPException(status.HTTP_409_CONFLICT, "This valley is a battle, not a card quiz")
    if payload.card_code not in quest.cards:
        raise HTTPException(422, "Play one of the valley's four cards")
    correct = payload.card_code == quest.answer
    reward = Decimal(0)
    if correct:
        reward = await _succeed(db, user_id, quest)
        await db.commit()
    card = bundle.card(payload.card_code)
    return QuestPlayView(
        card_code=card.code, card_name=card.name, correct=correct,
        impact=sector_only_impact(bundle, card, quest), reward=reward,
        quest=_view(quest, correct or await _cleared(db, user_id, quest_code)),
        cash_balance=await cash_balance(db, user_id),
    )


@router.post("/{quest_code}/attack", response_model=QuestAttackView)
async def attack_quest(
    quest_code: str,
    payload: AttackQuestInput,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """Attack a battle valley with three cards from my hand (uses the hand up, like a PvP attack)."""
    quest = _quest(quest_code)
    if _mode(quest) != "battle":
        raise HTTPException(status.HTTP_409_CONFLICT, "This valley is a card quiz, not a battle")
    if len(set(payload.card_codes)) != 3:
        raise HTTPException(422, "Pick three different cards")
    hand, cards = await take_hand(db, bundle, user_id, payload.card_codes)
    positions = [Position(item.symbol, item.name, item.weight) for item in quest.holdings]
    results = play_cards(bundle, cards, positions)
    success = any(result["star"] for result in results)
    reward = await _succeed(db, user_id, quest) if success else Decimal(0)
    await db.delete(hand)  # one attack per hand; GET /hand/me deals the next one
    await db.commit()

    total = sum((result["weighted_return_pct"] for result in results), Decimal(0))
    return QuestAttackView(
        quest=_view(quest, success or await _cleared(db, user_id, quest_code)),
        success=success,
        reward=reward,
        weighted_return_pct=total,
        destruction_pct=destruction(total),
        card_results=[AttackCardResultView(**result) for result in results],
        cash_balance=await cash_balance(db, user_id),
    )
