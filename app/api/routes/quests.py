"""Learning mode: 14 NPC valleys in three chapters (app/data/quests.json, copied from the app's STAGES).

A valley about one sector is a card quiz (2026-12-09): four sector cards, one that hit that
sector and three that hit other sectors; the player picks until right. A valley with no such
card (소비재 상점 거리, the boss villages) is still attacked like PvP with three cards from the
hand, and it is a success when one card hurts the village more than its market average.
There are no stars: the first success pays CLEAR_REWARD[chapter]; later ones pay nothing.
"""

import random
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.game import destruction, play_cards, take_hand
from app.core.auth import current_user_id
from app.db.models import QuestProgress, QuestQuiz
from app.db.session import get_db
from app.krics.taxonomy import GROUPS
from app.schemas.economy import QuestAnswerView, QuestAttackView, QuestQuizView, QuestView, QuizCardView
from app.schemas.game import AttackCardResultView
from app.services.economy import add_cash, cash_balance
from app.stress.bundle import Bundle, get_bundle
from app.stress.engine import Position

router = APIRouter(prefix="/quests", tags=["quests"])

QUESTS_PATH = Path(__file__).resolve().parents[2] / "data" / "quests.json"
CLEAR_REWARD = {1: Decimal("90000"), 2: Decimal("150000"), 3: Decimal("300000")}  # first success, by chapter (2026-12-09)
# The 15 cards that hit one sector only (2026-12-09); pf_credit_crunch is a sector card too but not in the quiz.
QUIZ_CARDS = (
    "oil_recession_2022", "china_commodity_crackdown_2021", "trump_ira_2024", "nk_summit_cancel_2018",
    "us_232_autos_2018", "apple_car_2021", "deepseek_2025", "memory_winter_2024", "us_fdpr_2024",
    "ex_dividend_2021", "sillajen_trial_2019", "hlb_trial_2019", "samsung_bio_audit_2018",
    "china_hallyu_ban_2016", "china_game_rule_2023",
)
QUIZ_CHOICES = 4
SECTOR_OF_GROUP = {group.name: group.parent_code for group in GROUPS}


class QuestHolding(BaseModel):
    symbol: str
    name: str
    weight: float = Field(gt=0)


class QuestDef(BaseModel):
    code: str = Field(pattern=r"^[a-z0-9_]{1,80}$")
    title: str
    chapter: int = Field(ge=1, le=len(CLEAR_REWARD))
    sector_code: str | None = None
    holdings: list[QuestHolding] = Field(min_length=1)


class AttackQuestInput(BaseModel):
    card_codes: list[str] = Field(min_length=3, max_length=3)


class AnswerInput(BaseModel):
    card_code: str = Field(min_length=1, max_length=80)


@lru_cache
def quest_defs() -> dict[str, QuestDef]:
    quests = TypeAdapter(list[QuestDef]).validate_json(QUESTS_PATH.read_text(encoding="utf-8"))
    return {quest.code: quest for quest in quests}


def quiz_sectors(bundle: Bundle) -> dict[str, str]:
    """Quiz card code -> the KRICS sector (level 1) it hit."""
    return {code: SECTOR_OF_GROUP[bundle.card(code).sector_effects[0].sector] for code in QUIZ_CARDS}


def _mode(quest: QuestDef, bundle: Bundle) -> str:
    return "quiz" if quest.sector_code in quiz_sectors(bundle).values() else "battle"


def _view(quest: QuestDef, bundle: Bundle, cleared: bool) -> QuestView:
    return QuestView(**quest.model_dump(), mode=_mode(quest, bundle), reward=CLEAR_REWARD[quest.chapter], cleared=cleared)


def _quest(code: str) -> QuestDef:
    quest = quest_defs().get(code)
    if quest is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Quest not found")
    return quest


async def _succeed(db: AsyncSession, user_id: str, quest: QuestDef) -> Decimal:
    """Record the success; the reward, paid on the first one only. The caller commits."""
    progress = await db.scalar(
        select(QuestProgress).where(QuestProgress.owner_id == user_id, QuestProgress.quest_code == quest.code)
    )
    if progress is not None:
        return Decimal(0)
    db.add(QuestProgress(owner_id=user_id, quest_code=quest.code))  # unique per player and valley: never paid twice
    add_cash(db, user_id, CLEAR_REWARD[quest.chapter], "quest_reward", quest.code)
    return CLEAR_REWARD[quest.chapter]


def _quiz_view(quest: QuestDef, quiz: QuestQuiz, bundle: Bundle) -> QuestQuizView:
    return QuestQuizView(
        quest_code=quest.code, cards=[QuizCardView(code=code, name=bundle.card(code).name) for code in quiz.card_codes]
    )


@router.get("", response_model=list[QuestView])
async def list_quests(
    user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db), bundle: Bundle = Depends(get_bundle)
):
    """Every valley, how it is played, and whether this player has cleared it."""
    cleared = set(await db.scalars(select(QuestProgress.quest_code).where(QuestProgress.owner_id == user_id)))
    return [_view(quest, bundle, code in cleared) for code, quest in quest_defs().items()]


@router.get("/{quest_code}/quiz", response_model=QuestQuizView)
async def get_quiz(
    quest_code: str,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """The four cards to choose from. Kept until answered right, so asking again does not redeal."""
    quest = _quest(quest_code)
    if _mode(quest, bundle) != "quiz":
        raise HTTPException(status.HTTP_409_CONFLICT, "This valley is a battle, not a card quiz")
    quiz = await db.get(QuestQuiz, (user_id, quest_code))
    if quiz is None:
        sectors = quiz_sectors(bundle)
        answer = random.choice([code for code, sector in sectors.items() if sector == quest.sector_code])
        others = random.sample([code for code, sector in sectors.items() if sector != quest.sector_code], QUIZ_CHOICES - 1)
        cards = [answer, *others]
        random.shuffle(cards)
        quiz = QuestQuiz(owner_id=user_id, quest_code=quest_code, card_codes=cards, answer=answer)
        db.add(quiz)
        await db.commit()
    return _quiz_view(quest, quiz, bundle)


@router.post("/{quest_code}/quiz", response_model=QuestAnswerView)
async def answer_quiz(
    quest_code: str,
    payload: AnswerInput,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """Pick a card. Wrong: try again with the same four. Right: the valley is cleared and the quiz is used up."""
    quest = _quest(quest_code)
    quiz = await db.scalar(
        select(QuestQuiz).where(QuestQuiz.owner_id == user_id, QuestQuiz.quest_code == quest_code).with_for_update()
    )
    if quiz is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "No quiz dealt: GET the quiz first")
    if payload.card_code not in quiz.card_codes:
        raise HTTPException(422, "Pick one of the quiz's four cards")
    correct = payload.card_code == quiz.answer
    reward = Decimal(0)
    if correct:
        reward = await _succeed(db, user_id, quest)
        await db.delete(quiz)
        await db.commit()
    return QuestAnswerView(
        correct=correct, reward=reward, quest=_view(quest, bundle, correct or await _cleared(db, user_id, quest_code)),
        cash_balance=await cash_balance(db, user_id),
    )


async def _cleared(db: AsyncSession, user_id: str, quest_code: str) -> bool:
    found = await db.scalar(
        select(QuestProgress.id).where(QuestProgress.owner_id == user_id, QuestProgress.quest_code == quest_code)
    )
    return found is not None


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
    if _mode(quest, bundle) != "battle":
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
        quest=_view(quest, bundle, success or await _cleared(db, user_id, quest_code)),
        success=success,
        reward=reward,
        weighted_return_pct=total,
        destruction_pct=destruction(total),
        card_results=[AttackCardResultView(**result) for result in results],
        cash_balance=await cash_balance(db, user_id),
    )
