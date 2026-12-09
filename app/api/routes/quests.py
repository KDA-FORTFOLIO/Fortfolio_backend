"""Learning mode: 14 NPC valleys in three chapters (app/data/quests.json, copied from the app's STAGES).

A valley is attacked like PvP: three cards from the hand, a star per card that hurts the
village more than the card's market average. Stars above the player's best on that valley
pay STAR_REWARD[chapter] each; there is no fee and the NPC loses nothing.
"""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.game import destruction, play_cards, take_hand
from app.core.auth import current_user_id
from app.db.models import QuestProgress
from app.db.models.game import utc_now
from app.db.session import get_db
from app.schemas.economy import QuestAttackView, QuestView
from app.schemas.game import AttackCardResultView
from app.services.economy import add_cash, cash_balance
from app.stress.bundle import Bundle, get_bundle
from app.stress.engine import Position

router = APIRouter(prefix="/quests", tags=["quests"])

QUESTS_PATH = Path(__file__).resolve().parents[2] / "data" / "quests.json"
STAR_REWARD = {1: Decimal("30000"), 2: Decimal("50000"), 3: Decimal("100000")}  # per star, by chapter (2026-12-08)


class QuestHolding(BaseModel):
    symbol: str
    name: str
    weight: float = Field(gt=0)


class QuestDef(BaseModel):
    code: str = Field(pattern=r"^[a-z0-9_]{1,80}$")
    title: str
    chapter: int = Field(ge=1, le=len(STAR_REWARD))
    sector_code: str | None = None
    holdings: list[QuestHolding] = Field(min_length=1)


class AttackQuestInput(BaseModel):
    card_codes: list[str] = Field(min_length=3, max_length=3)


@lru_cache
def quest_defs() -> dict[str, QuestDef]:
    quests = TypeAdapter(list[QuestDef]).validate_json(QUESTS_PATH.read_text(encoding="utf-8"))
    return {quest.code: quest for quest in quests}


def _view(quest: QuestDef, stars: int) -> QuestView:
    return QuestView(**quest.model_dump(), star_reward=STAR_REWARD[quest.chapter], stars=stars)


@router.get("", response_model=list[QuestView])
async def list_quests(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Every valley with this player's best stars."""
    best = {row.quest_code: row.stars for row in await db.scalars(select(QuestProgress).where(QuestProgress.owner_id == user_id))}
    return [_view(quest, best.get(code, 0)) for code, quest in quest_defs().items()]


@router.post("/{quest_code}/attack", response_model=QuestAttackView)
async def attack_quest(
    quest_code: str,
    payload: AttackQuestInput,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """Attack a valley with three cards from my hand (uses the hand up, like a PvP attack)."""
    quest = quest_defs().get(quest_code)
    if quest is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Quest not found")
    if len(set(payload.card_codes)) != 3:
        raise HTTPException(422, "Pick three different cards")
    # The hand lock also keeps two attacks from paying the same stars twice.
    hand, cards = await take_hand(db, bundle, user_id, payload.card_codes)
    positions = [Position(item.symbol, item.name, item.weight) for item in quest.holdings]
    results = play_cards(bundle, cards, positions)
    stars = sum(result["star"] for result in results)

    progress = await db.scalar(
        select(QuestProgress).where(QuestProgress.owner_id == user_id, QuestProgress.quest_code == quest_code)
    )
    if progress is None:
        progress = QuestProgress(owner_id=user_id, quest_code=quest_code, stars=0)
        db.add(progress)
    reward = STAR_REWARD[quest.chapter] * max(0, stars - progress.stars)
    if reward:
        progress.stars, progress.completed_at = stars, utc_now()
        add_cash(db, user_id, reward, "quest_reward", quest_code)
    await db.delete(hand)  # one attack per hand; GET /hand/me deals the next one
    await db.commit()

    total = sum((result["weighted_return_pct"] for result in results), Decimal(0))
    return QuestAttackView(
        quest=_view(quest, progress.stars),
        stars=stars,
        reward=reward,
        weighted_return_pct=total,
        destruction_pct=destruction(total),
        card_results=[AttackCardResultView(**result) for result in results],
        cash_balance=await cash_balance(db, user_id),
    )
