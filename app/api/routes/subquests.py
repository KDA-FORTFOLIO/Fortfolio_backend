"""Sub-quests: stages 1-6 of five tasks each; a cleared stage opens a box (one share of a random stock in a price band)."""

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.game import _saved_portfolio, _village_now
from app.core.auth import current_user_id
from app.db.models import SubquestBox
from app.db.session import get_db
from app.prices import PriceService, get_price_service
from app.schemas.economy import SubquestBoxView, SubquestTaskView, SubquestView
from app.services import subquests
from app.services.economy import add_shares, cash_balance, lock_village

router = APIRouter(prefix="/subquests", tags=["subquests"])


async def _done(db: AsyncSession, request: Request, user_id: str) -> set[str]:
    """Done task codes, marking what the player meets now (total assets at live prices, as for the tier)."""
    portfolio = await _saved_portfolio(db, user_id)
    village = (await _village_now(portfolio, db, request)).current_total_value if portfolio else Decimal(0)
    return await subquests.progress(db, user_id, await cash_balance(db, user_id) + village)


def _view(stage: int, done: set[str], box: SubquestBox | None) -> SubquestView:
    tier, low, high = subquests.STAGES[stage]
    tasks = [
        SubquestTaskView(key=task.key, title=task.title, done=subquests.task_code(stage, task.key) in done)
        for task in subquests.TASKS[stage]
    ]
    return SubquestView(
        stage=stage, tier=tier, min_price=low, max_price=high, tasks=tasks,
        cleared=subquests.stage_cleared(done, stage),
        box=SubquestBoxView.model_validate(box) if box else None,
    )


async def _boxes(db: AsyncSession, user_id: str) -> dict[int, SubquestBox]:
    return {box.stage: box for box in await db.scalars(select(SubquestBox).where(SubquestBox.owner_id == user_id))}


@router.get("", response_model=list[SubquestView])
async def list_subquests(request: Request, user_id: str = Depends(current_user_id), db: AsyncSession = Depends(get_db)):
    """The six stages with their tasks, and the box once opened."""
    done = await _done(db, request, user_id)
    await db.commit()  # tasks met now stay done
    boxes = await _boxes(db, user_id)
    return [_view(stage, done, boxes.get(stage)) for stage in subquests.STAGES]


@router.post("/{stage}/open", response_model=SubquestView)
async def open_box(
    stage: int,
    request: Request,
    user_id: str = Depends(current_user_id),
    db: AsyncSession = Depends(get_db),
    prices: PriceService = Depends(get_price_service),
):
    """Open a cleared stage's box: one share of a random stock in its price band goes into the village."""
    if stage not in subquests.STAGES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Sub-quest not found")
    village = await lock_village(db, user_id)  # also keeps two requests from opening the same box twice
    boxes = await _boxes(db, user_id)
    if stage in boxes:
        raise HTTPException(status.HTTP_409_CONFLICT, "Box already opened")
    done = await _done(db, request, user_id)
    if not subquests.stage_cleared(done, stage):
        await db.commit()  # keep the tasks met so far
        raise HTTPException(status.HTTP_409_CONFLICT, "Sub-quest not cleared")
    drawn = await subquests.draw_stock(db, prices, stage)
    if drawn is None:
        await db.commit()
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "No stock priced in this box's band right now")
    stock, quote = drawn
    add_shares(village, stock.symbol, stock.name, Decimal(1), quote.price)
    box = SubquestBox(
        owner_id=user_id, stage=stage, tier=subquests.STAGES[stage][0], symbol=stock.symbol, name=stock.name, price=quote.price
    )
    db.add(box)
    await db.commit()
    return _view(stage, done, box)
