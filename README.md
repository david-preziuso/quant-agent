# AI Quant Research Agent

Autonomous multi-agent platform for quantitative research: market monitoring → hypothesis generation → backtesting → critique → ranked insights for human review.

**No live trading.** Research and review only.

## Architecture

- **Backend:** FastAPI + LangGraph orchestration state machine
- **Database:** PostgreSQL (SQLAlchemy 2 + Alembic)
- **Frontend:** Next.js 15 App Router dashboard (Phase 10)
- **Agents:** Monitoring, hypothesis, planning, backtesting, critic, memory, reporting

## Quick start

```bash
# Copy env
cp .env.example .env

# Start Postgres + API + frontend
docker compose up --build

# API docs
open http://localhost:8000/docs

# Dashboard
open http://localhost:3000
```

### Local development (without Docker for the API)

```bash
docker compose up postgres -d

cd backend
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

export DATABASE_URL=postgresql+asyncpg://quant:quant@localhost:5432/quant_agent
export UNIVERSE_CONFIG_PATH=../config/universe.yaml

alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

### Frontend (local)

```bash
cd frontend
cp .env.example .env.local   # NEXT_PUBLIC_API_URL=http://localhost:8000
npm install
npm run dev
```

Open http://localhost:3000 — AI Research Brief, run detail, agent activity, hypothesis HITL review, and reports.

### Manual research cycle

```bash
curl -X POST http://localhost:8000/api/v1/research-runs \
  -H 'Content-Type: application/json' \
  -d '{"trigger": "MANUAL"}'
```

### Tests

```bash
cd backend
pytest
```

## Phases

| Phase | Status |
|-------|--------|
| 1 — Architecture, schemas, DB, orchestration stubs | Complete |
| 2 — Market data + Monitoring | Complete |
| 3 — Hypothesis Generation (LLM) | Complete |
| 4 — Research Planning | Complete |
| 5 — Backtesting Engine | Complete |
| 6 — Critic Agent | Complete |
| 7 — Research Memory | Complete |
| 8 — Reporting | Complete |
| 9 — Scheduled cycles | Complete |
| 10 — Dashboard | Complete |
