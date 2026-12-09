# Fortfolio Backend

FastAPI + PostgreSQL backend for Fortfolio. It stores the latest saved portfolio used to render a village, lets a player hit another village with one of six attack cards, and saves each result separately from the village. Card effects come from the offline stress-test analysis (model B) published as a versioned bundle. Players sign in with a nickname and a 4-digit PIN. There is no serious (analysis) mode; it was dropped.

## Local setup

Requirements: Python 3.12+, Docker Desktop, and Docker Compose.

1. Create a virtual environment and install dependencies:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements-dev.txt
   ```

2. Copy `.env.example` to `.env` and start PostgreSQL:

   ```bash
   docker compose up -d db
   alembic upgrade head
   ```

   Keep your local `.env` on this Docker database. The shared Supabase database is configured only on Render, and a local `.env` pointing at it writes straight into the team's data.

   If port 5432 is taken (for example by a system PostgreSQL), pick another host port and use it in `DATABASE_URL`:

   ```bash
   POSTGRES_PORT=5434 docker compose up -d db
   ```

3. Start the API:

   ```bash
   uvicorn app.main:app --reload
   ```

4. Open the interactive API docs at `http://127.0.0.1:8000/docs`.

5. Run the tests (no database needed):

   ```bash
   pytest
   ```

Health endpoints:

- `GET /api/v1/health/live` checks that the API process is running.
- `GET /api/v1/health/ready` checks the API and PostgreSQL connection.

## Environments

| `APP_ENV` | Where | Identity | API docs |
|---|---|---|---|
| `local` | your machine, Docker Postgres | token, or `X-Debug-User-ID` header | shown |
| `development` | shared Render server, Supabase | token, or `X-Debug-User-ID` header (test users) | shown |
| `production` | real users | token only; the debug header is rejected | hidden |

Players call `POST /api/v1/auth/enter` with a nickname and a 4-digit PIN: a new nickname is registered, an existing one needs its PIN (five wrong PINs lock it for 15 minutes). The response carries a token sent as `Authorization: Bearer <token>`. The nickname is the player id used across the API. `X-Debug-User-ID: <user-id>` lets developers act as any user without signing in; it is not authentication and is rejected in `production`.

| Variable | Purpose |
|---|---|
| `APP_NAME` | API title |
| `APP_ENV` | `local`, `development` or `production` (see above) |
| `API_V1_PREFIX` | Versioned API route prefix |
| `DATABASE_URL` | PostgreSQL URL; `postgres://` and `postgresql://` URLs are converted for asyncpg |
| `DATABASE_SSL` | `true` for Supabase |
| `DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW` | Database connections the server keeps open and may add under load (default 5 + 10). Supabase's session pooler refuses clients past its Pool Size (15 by default), so raise that first (Supabase > Database > Settings) |
| `CORS_ORIGINS` | JSON array of allowed web origins (default includes the Vite dev server, `http://localhost:5173`) |
| `DART_API_KEY` | OpenDART key (opendart.fss.or.kr). Stock pages fetch newer annual reports with it; empty: only the bundled `app/data/financials.json` (2014-2025) |
| `VAPID_PRIVATE_KEY` | Web Push key for attack notifications; make one with `python -m app.services.push`. Empty: nothing is sent. Changing it invalidates every device's subscription |
| `VAPID_SUBJECT` | Contact URL the push services see (`https:` or `mailto:`); defaults to the Render server address |
| `STRESS_BUNDLE_PATH` | Optional override for the analysis bundle (defaults to `app/data/stress_bundle.json`) |

## Deployment (Render + Supabase)

`render.yaml` defines one Docker web service. On start the container runs `alembic upgrade head`, then `python -m app.krics load`, then uvicorn. The load upserts the stock master from `app/data` (no `--prune`, so nothing is deleted; market caps are left alone), so a merged CSV change reaches the shared database on the next deploy, and so does a merged migration: review migrations carefully and back up with `pg_dump` before destructive ones.

1. Supabase: copy the **Session pooler** connection string (Dashboard > Connect). The transaction pooler (port 6543) is not compatible with asyncpg's prepared statements.
2. Render: New > Blueprint, pick this repository, and enter `DATABASE_URL`, `CORS_ORIGINS` (include the frontend's address), `KIWOOM_APP_KEY`, `KIWOOM_SECRET_KEY` and `DART_API_KEY` when prompted. Pushing to `main` redeploys.
3. The free instance sleeps after 15 idle minutes; the first request afterwards takes about a minute.
4. Capacity (load test 2026-12-08, 0.1 CPU and a 0.1 s database round trip like the free plan): screens stay near 1 s up to about 10 people using the app at once, take 2–6 s at 25–50, and time out at 100. CPU is the first limit, the 15 database connections the second: with enough CPU, 40 connections cut the typical screen at 100 users from 6.3 s to 1.3 s. Sign-in hashes the PIN for about 0.5 s of CPU, so 200 sign-ins at once take about 100 s (they wait in line two at a time instead of failing).

Every table has row level security enabled with no policies. The API connects as the table owner and is unaffected, while Supabase's Data API (anon and authenticated keys) can read or write nothing. Keep it that way: the app talks to the database only through this API.

## Game flow

1. A new player runs the tutorial (`/api/v1/tutorial/*`) and starts the game with 1,200,000 game cash. `POST /api/v1/orders` then buys and sells at the live Kiwoom price; the village (`GET /api/v1/portfolio/me`) is the game portfolio, valued without cash. Orders are open at any hour, with Korean commission (0.015%) and sell tax (0.20%). Cash is the sum of `cash_ledger` rows, and orders are the only way to change a village. `GET /api/v1/stocks` searches the stock master by market cap, refreshed daily from Kiwoom, and `GET /api/v1/charts/{symbol}` returns minute or day candles. The full API contract is in `docs/FRONTEND_GUIDE.md`.
2. `GET /api/v1/cards` lists the cards; `GET /api/v1/hand/me` deals eight of them to the player.
3. `POST /api/v1/attacks` with `{"defender_id", "card_codes": [three of the hand]}` plays three cards against the defender's saved portfolio. Each holding (building) gets

   `impact = exp(beta · shock + noise + layer3) − 1`

   * `shock`: the card's fixed five-factor shock (rate, NASDAQ, USD/KRW, oil, Korea-specific), measured on a past reference period.
   * `beta`: the stock's monthly sensitivities; redrawn from their estimate covariance when the bundle provides one.
   * `noise`: T months of residuals, with the same calendar months for every stock (normal σ√T when residuals are not published).
   * `layer3`: an event-specific sector adjustment, only where the analysis confirmed one.

   The result stores the card code, analysis version, random seed and noise scale, so it can be replayed. Both the holding-weighted and the equal-weight portfolio impact are stored because the team has not chosen one yet. Each building also gets the factor contributions and a reason line naming its largest factor.
4. `GET /api/v1/attacks/{attack_id}` returns the saved record to either participant; the defender also receives the holdings snapshot.
5. Each card that hurts the village more than the card's market average is a star: the attacker pays a 0.1% fee and earns 1% of their total assets a star, the defender loses 1/3% a star (selling shares when cash is short), with daily caps. The rules are in `app/api/routes/game.py` and `docs/FRONTEND_GUIDE.md` 4-1. `GET /api/v1/tier/me` ranks a player bronze to master by cash plus village value.

Holdings without a model in the bundle use a sector proxy, then a market proxy; if neither is published they take no damage and are marked `unmodeled`.

## Analysis bundle

Cards and model data are not in the database. They ship with the code as `app/data/stress_bundle.json`, produced by the offline workflow in `analysis/` (format in `analysis/README.md`). Changing cards means a pull request that changes this file; there is no card-writing API. The app validates the bundle on startup, and `python -m app.stress` validates a file and prints each card's point-estimate impact per stock for comparison with the notebook.

## Stock sectors (KRICS)

Each stock's sector comes from KRICS, the Korea Exchange's own classification (9 sectors, 24 industry groups; KRX publishes per-stock results for these two levels). The village theme can follow the sector (`krics_sectors.slug` of level 1, e.g. `information_technology`) and the building art the industry group (level 2, e.g. `semiconductors_display` for Samsung Electronics).

- `krics_sectors`: the 33 KRICS rows, seeded by migration 0002 (copy of `app/krics/taxonomy.py`), plus our own sector `00` 시장 and group `0010` for whole-market ETFs (migration 0007, `OWN` in the taxonomy).
- `stocks`: symbol → market, `sector_code`, `group_code`, `source` (`krx` or `manual`).

```bash
python -m app.krics fetch          # KRX index site -> app/data/krics_stocks.csv (about 2,570 KOSPI/KOSDAQ stocks)
python -m app.krics load --prune   # CSV + app/data/stock_sector_overrides.csv -> stocks
```

KRICS covers domestic listings only, and foreign stocks are left out for now. Domestic ETFs are manual rows with market `ETF` and the group they hold (`0010` for a whole-market ETF such as KODEX 200); each also needs an entry in the stress bundle (a test fails without one; see `analysis/README.md`). A correction (or, later, a foreign stock) goes in `app/data/stock_sector_overrides.csv` with one of the 24 group codes; a manual row wins over the KRX row, and `--prune` deletes rows taken out of either file. KRX reclassifies every April: fetch again, review the CSV diff in a pull request, then load.

## Database

The Alembic migrations create saved portfolios and attack records (holdings snapshot plus per-card results), and the KRICS sector tables above. Village graphics/building placement are not modeled yet because the design is still in progress.
