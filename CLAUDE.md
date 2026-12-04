# Fortfolio backend

FastAPI + SQLAlchemy async + Alembic + PostgreSQL (shared: Supabase, deployed on Render). See README.md for setup.

- Remaining work, decisions and rules: `docs/BACKEND_ROADMAP.md`. Read it before starting backend work and update it when an item is done.
- API contract for the frontend: `docs/FRONTEND_GUIDE.md`. Keep its examples in step when a response changes.
- Tests: `.venv/bin/python -m pytest -q` (SQLite in memory, fake Kiwoom).
- Local DB: `DATABASE_URL=postgresql+asyncpg://fortfolio:fortfolio@localhost:5434/fortfolio DATABASE_SSL=false` (Docker; `.env` points at the shared Supabase).
- Commit or push only when asked: pushing main deploys to the shared Render server. Never print or paste Kiwoom keys.
- The user writes in Korean; answer in Korean.
