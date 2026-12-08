from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings

engine = create_async_engine(
    settings.async_database_url,
    connect_args=settings.database_connect_args,
    # The database is far from the server (each round trip ~0.1 s), so no ping before every request.
    # Connections older than 5 minutes are replaced instead, before a pooler or NAT drops them idle.
    pool_recycle=300,
    pool_size=settings.database_pool_size,
    max_overflow=settings.database_max_overflow,
)
SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_db():
    async with SessionLocal() as session:
        yield session
