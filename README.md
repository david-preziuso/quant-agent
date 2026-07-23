# AI Quant Research Agent

Autonomous multi-agent platform for quantitative research: market monitoring → hypothesis generation → backtesting → critique → ranked insights for human review.

**No live trading.** Research and review only.

## Architecture (Phase 1)

- **Backend:** FastAPI + LangGraph orchestration state machine
- **Database:** PostgreSQL (SQLAlchemy 2 + Alembic)
- **Frontend:** Next.js dashboard (scaffold; full UI in Phase 10)
- **Agents:** Modular stubs with typed Pydantic I/O; real logic in later phases

## Quick start

```bash
# Copy env
cp .env.example .env

# Start Postgres + API
docker compose up --build

# API docs
open http://localhost:8000/docs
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
| 9 — Scheduled cycles | Planned |
| 10 — Dashboard | Planned |
