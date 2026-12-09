import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import settings
from app.db.session import engine
from app.integrations.dart.client import DartClient
from app.prices import build_price_service
from app.services import market_cap
from app.stress.bundle import get_bundle


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Fail the deploy, not the first attack, if the published bundle is invalid.
    get_bundle()
    # Without Kiwoom keys the API still runs; /prices answers 503.
    app.state.prices = build_price_service()
    # Without a DART key stock pages show only the bundled financials file.
    app.state.dart = DartClient(settings.dart_key) if settings.dart_key else None
    refresher = None
    if app.state.prices is not None:
        app.state.prices.start()
        refresher = asyncio.create_task(market_cap.keep_fresh(app.state.prices.client))
    yield
    if refresher is not None:
        refresher.cancel()
    if app.state.prices is not None:
        await app.state.prices.aclose()
    if app.state.dart is not None:
        await app.state.dart.aclose()
    await engine.dispose()


public_docs = settings.app_env != "production"

app = FastAPI(
    title=settings.app_name,
    version="0.2.0",
    description="Fortfolio game backend API",
    lifespan=lifespan,
    docs_url="/docs" if public_docs else None,
    redoc_url="/redoc" if public_docs else None,
    openapi_url="/openapi.json" if public_docs else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.api_v1_prefix)


@app.get("/", tags=["meta"])
async def root() -> dict[str, str]:
    return {"name": settings.app_name, "status": "running"}
