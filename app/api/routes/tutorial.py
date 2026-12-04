import secrets
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import current_user_id
from app.db.session import get_db
from app.schemas.economy import TutorialAttackInput, TutorialAttackView, TutorialView
from app.schemas.game import AttackCardResultView
from app.services import tutorial
from app.services.economy import add_cash, add_shares, cash_balance, cash_reasons, lock_village, remove_shares, spend
from app.stress.bundle import Bundle, get_bundle
from app.stress.engine import play_card

router = APIRouter(prefix="/tutorial", tags=["tutorial"])


async def _view(db: AsyncSession, user_id: str) -> TutorialView:
    reasons = await cash_reasons(db, user_id)
    return TutorialView(
        step=tutorial.step(reasons),
        stock_symbol=tutorial.STOCK_SYMBOL,
        stock_name=tutorial.STOCK_NAME,
        stock_price=tutorial.stock_price(reasons),
        cash_balance=await cash_balance(db, user_id),
    )


async def _begin(db: AsyncSession, user_id: str, expected: str):
    """Lock the village and check the player is on this step; 409 otherwise."""
    village = await lock_village(db, user_id)
    current = tutorial.step(await cash_reasons(db, user_id))
    if current != expected:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Tutorial is at step '{current}', not '{expected}'")
    return village


@router.get("", response_model=TutorialView)
async def get_tutorial(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Where the player is. step == "done" means the normal game is open."""
    return await _view(db, user_id)


@router.post("/start", response_model=TutorialView)
async def start(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Step 1: receive enough cash for one 굳건주식."""
    await _begin(db, user_id, "start")
    add_cash(db, user_id, tutorial.GRANT, "tutorial_grant")
    await db.commit()
    return await _view(db, user_id)


@router.post("/buy", response_model=TutorialView)
async def buy(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Step 2: buy one 굳건주식; the village gets its first building and cash goes to 0."""
    village = await _begin(db, user_id, "buy")
    await spend(db, user_id, tutorial.BUY_PRICE, "tutorial_buy", tutorial.STOCK_SYMBOL)
    add_shares(village, tutorial.STOCK_SYMBOL, tutorial.STOCK_NAME, Decimal(1), tutorial.BUY_PRICE)
    await db.commit()
    return await _view(db, user_id)


@router.post("/attack", response_model=TutorialAttackView)
async def attack(
    payload: TutorialAttackInput,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    bundle: Bundle = Depends(get_bundle),
):
    """Step 3: attack the tutorial village with any card. It always wins and pays 100,000."""
    card = bundle.card(payload.card_code)
    if card is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Card not found")
    await _begin(db, user_id, "attack")
    seed = secrets.randbits(63)
    outcome = play_card(bundle, card, tutorial.NPC_VILLAGE, seed)
    add_cash(db, user_id, tutorial.ATTACK_REWARD, "tutorial_reward", card.code)
    await db.commit()
    result = AttackCardResultView(
        card_code=card.code,
        card_name=card.name,
        analysis_version=bundle.analysis_version,
        play_order=1,
        seed=seed,
        noise_scale=outcome["noise_scale"],
        weighted_return_pct=Decimal(str(round(outcome["weighted_return_pct"], 8))),
        equal_weight_return_pct=Decimal(str(round(outcome["equal_weight_return_pct"], 8))),
        impact_details=outcome["impact_details"],
    )
    view = await _view(db, user_id)
    return TutorialAttackView(
        **view.model_dump(), defender_id=tutorial.NPC_ID, won=True, reward=tutorial.ATTACK_REWARD, result=result
    )


@router.post("/sell", response_model=TutorialView)
async def sell(user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """Step 4: sell 굳건주식 at +10%. Cash becomes 1,200,000 and the tutorial is done."""
    village = await _begin(db, user_id, "sell")
    remove_shares(village, tutorial.STOCK_SYMBOL, Decimal(1), tutorial.SELL_PRICE)
    add_cash(db, user_id, tutorial.SELL_PRICE, "tutorial_sell", tutorial.STOCK_SYMBOL)
    await db.commit()
    return await _view(db, user_id)
