from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, TypeAdapter
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import current_user_id
from app.db.models import QuestProgress
from app.db.session import get_db
from app.schemas.economy import QuestCompleteView, QuestView
from app.services.economy import add_cash, cash_balance

router = APIRouter(prefix="/quests", tags=["quests"])

QUESTS_PATH = Path(__file__).resolve().parents[2] / "data" / "quests.json"
REWARD_PER_CHAPTER = Decimal("100000")  # chapter 1 pays 100,000, chapter 2 pays 200,000, ...


class QuestDef(BaseModel):
    code: str = Field(pattern=r"^[a-z0-9_]{1,80}$")
    title: str
    sector_code: str | None = None
    mission: str
    chapter: int = Field(ge=1)

    @property
    def reward(self) -> Decimal:
        return REWARD_PER_CHAPTER * self.chapter


@lru_cache
def quest_defs() -> dict[str, QuestDef]:
    quests = TypeAdapter(list[QuestDef]).validate_json(QUESTS_PATH.read_text(encoding="utf-8"))
    return {quest.code: quest for quest in quests}


def _view(quest: QuestDef, done: QuestProgress | None) -> QuestView:
    return QuestView(
        **quest.model_dump(), reward=quest.reward, completed=done is not None, completed_at=done.completed_at if done else None
    )


@router.get("", response_model=list[QuestView])
async def list_quests(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Every quest with whether this player has finished it."""
    done = {row.quest_code: row for row in await db.scalars(select(QuestProgress).where(QuestProgress.owner_id == user_id))}
    return [_view(quest, done.get(code)) for code, quest in quest_defs().items()]


@router.post("/{quest_code}/complete", response_model=QuestCompleteView, status_code=201)
async def complete_quest(quest_code: str, user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Mark a quest finished and pay its reward once.

    shortcut: the app reports completion and the server trusts it, since missions are
    not defined yet; check the mission here once each quest has real rules.
    """
    quest = quest_defs().get(quest_code)
    if quest is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Quest not found")
    progress = QuestProgress(owner_id=user_id, quest_code=quest_code)
    db.add(progress)
    add_cash(db, user_id, quest.reward, "quest_reward", quest_code)
    try:
        await db.commit()
    except IntegrityError:  # unique (owner_id, quest_code): already finished
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Quest already completed")
    return QuestCompleteView(quest=_view(quest, progress), cash_balance=await cash_balance(db, user_id))
