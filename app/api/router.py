from fastapi import APIRouter

from app.api.routes.auth import profile_router
from app.api.routes.auth import router as auth_router
from app.api.routes.duels import router as duels_router
from app.api.routes.economy import router as economy_router
from app.api.routes.friends import router as friends_router
from app.api.routes.health import router as health_router
from app.api.routes.game import router as game_router
from app.api.routes.prices import router as prices_router
from app.api.routes.push import router as push_router
from app.api.routes.quests import router as quests_router
from app.api.routes.stocks import router as stocks_router
from app.api.routes.subquests import router as subquests_router
from app.api.routes.subquests import tier_router as tier_boxes_router
from app.api.routes.tutorial import router as tutorial_router

api_router = APIRouter()
api_router.include_router(health_router, prefix="/health", tags=["health"])
api_router.include_router(auth_router)
api_router.include_router(profile_router)
api_router.include_router(friends_router)
api_router.include_router(duels_router)
api_router.include_router(game_router)
api_router.include_router(push_router)
api_router.include_router(prices_router)
api_router.include_router(economy_router)
api_router.include_router(tutorial_router)
api_router.include_router(quests_router)
api_router.include_router(subquests_router)
api_router.include_router(tier_boxes_router)
api_router.include_router(stocks_router)
