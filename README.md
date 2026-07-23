# AI Quant Research Agent

Autonomous multi-agent platform for quantitative research. It continuously monitors markets, turns anomalies into testable hypotheses, plans and backtests experiments, critiques results, and surfaces ranked findings for human review.

**No live trading or order execution.** Research and human-in-the-loop review only.

Repo: [github.com/20davidprez/quant-agent](https://github.com/20davidprez/quant-agent) · Branch status: all Phases 1–10 are merged into `main`.

---

## High-level overview

The system runs an end-to-end **research cycle** on a schedule (or on demand):

1. **Ingest** price/volume data for a configurable universe of liquid US equities/ETFs (~30 symbols).
2. **Detect** market anomalies (abnormal volume, momentum, volatility spikes, large moves) with deterministic code — no LLM for math.
3. **Generate** structured, backtestable hypotheses (LLM when configured; deterministic fallback otherwise).
4. **Check research memory** for near-duplicate experiments and skip/extend when appropriate.
5. **Plan** executable experiments (entry/exit rules, costs, date ranges, metrics).
6. **Backtest** without look-ahead bias; compute Sharpe, drawdown, excess return, etc.
7. **Critique** results skeptically (rule engine + optional LLM); label PROMISING / NEEDS MORE RESEARCH / REJECTED.
8. **Report** concise research briefs and persist the full run for the dashboard.

Operators review findings in the Next.js UI: drill into counts, inspect agent activity, and approve/dismiss hypotheses.

```text
Market Data + News (price/volume MVP)
        ↓
Market Monitoring Agent
        ↓
Opportunity Detection
        ↓
Hypothesis Generation Agent
        ↓
Research Memory (dedupe)
        ↓
Research Planning Agent
        ↓
Backtesting Agent
        ↓
Evaluation / Critic Agent
        ↓
Reporting Agent → Ranked Research Insights → Human Review
```

---

## Technical architecture

### System diagram

```text
┌─────────────┐     ┌──────────────────┐     ┌─────────────────┐
│ APScheduler │────▶│ Orchestration    │────▶│ Specialized     │
│ (daily UTC) │     │ (LangGraph FSM)  │     │ Agents          │
└─────────────┘     └────────┬─────────┘     └────────┬────────┘
┌─────────────┐              │                        │
│ POST /runs  │──────────────┘                        ▼
│ (manual)    │                              ┌─────────────────┐
└─────────────┘                              │ PostgreSQL      │
                                             │ runs, activity, │
┌─────────────┐     ┌──────────────────┐     │ bars, hypotheses│
│ Next.js UI  │◀───▶│ FastAPI /api/v1  │◀───▶│ plans, results  │
│ :3000       │     │ :8000            │     └─────────────────┘
└─────────────┘     └──────────────────┘
```

### Stack

| Layer | Technology |
|-------|------------|
| API / orchestration | Python, FastAPI, LangGraph, APScheduler |
| Quant / data | pandas, numpy, yfinance |
| LLM | OpenAI structured outputs via LangChain (optional; offline fallbacks) |
| Persistence | PostgreSQL 16, SQLAlchemy 2, Alembic |
| Frontend | Next.js 15 (App Router), TypeScript, Tailwind |
| Infra | Docker Compose (`postgres`, `api`, `web`) |

### Multi-agent design

Each agent is a modular service with **typed Pydantic inputs/outputs**. Agents communicate via structured objects, not free-form strings.

| Agent | Role | LLM? |
|-------|------|------|
| **Orchestration** | State machine, retries, early stop, ranking, run metadata | No |
| **Market Monitoring** | OHLCV ingest, feature engineering, anomaly detection | No |
| **Hypothesis Generation** | Anomalies → testable `Hypothesis` | Yes (+ fallback) |
| **Research Memory** | Embedding similarity; SKIP / EXTEND / PROCEED | Embeddings optional |
| **Research Planning** | Hypothesis → executable `ResearchPlan` | Yes (+ fallback) |
| **Backtesting** | Deterministic simulation, costs, metrics, equity curve | No |
| **Evaluation / Critic** | Rule checks + skeptical critique → score & status | Yes (+ rules-only) |
| **Reporting** | Research report + daily brief aggregation | Yes (+ template) |

**Separation of concerns:** LLMs are used for reasoning, critique, and narrative. Financial calculations, signals, and backtests are deterministic Python to avoid hallucinated math and look-ahead bias.

### Orchestration state machine

Every research cycle has a unique `researchRunId` and full `agent_activities` history.

```text
PENDING → MONITORING → OPPORTUNITIES_DETECTED → HYPOTHESES_GENERATED
  → RESEARCH_PLANNED → BACKTESTING → EVALUATING → REPORTING → COMPLETED

Side states: FAILED | REJECTED (per-hypothesis early exit)
```

### Data & contracts

- **Universe:** [`config/universe.yaml`](config/universe.yaml)
- **Schemas:** [`backend/app/schemas/`](backend/app/schemas/) (`MarketAnomaly`, `Hypothesis`, `ResearchPlan`, `BacktestResult`, `EvaluationResult`, `ResearchReport`, …)
- **DB models:** research runs, agent activities, symbols/bars, hypotheses, plans, backtests, evaluations, reports, embeddings, prompt versions
- **Prompt versioning:** [`backend/app/prompts/`](backend/app/prompts/) (`*_v1.md`)

### Observability & HITL

- Structured JSON logs (structlog)
- **Agent Activity** timeline per run (inputs/outputs, retries, errors, decisions)
- Human review: approve / dismiss / request more research on hypotheses
- Dashboard: briefs, run drill-downs, anomalies, reports

### Extensibility (not in MVP)

News/sentiment, RAG over filings, ML walk-forward strategies, and live trading are intentionally out of scope; schemas and agent boundaries are designed so they can be added later.

---

## Quick start

```bash
cp .env.example .env
# Optional: set OPENAI_API_KEY for live LLM paths

docker compose up --build

# API docs:  http://localhost:8000/docs
# Dashboard: http://localhost:3000
```

### Local API (Postgres in Docker)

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

### Local frontend

```bash
cd frontend
cp .env.example .env.local   # NEXT_PUBLIC_API_URL=http://localhost:8000
npm install
npm run dev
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

Without `OPENAI_API_KEY`, agents use deterministic fallbacks so the full pipeline still runs offline.

---

## Key API endpoints

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/api/v1/research-runs` | Trigger a cycle |
| `GET` | `/api/v1/research-runs` | List runs |
| `GET` | `/api/v1/research-runs/{id}` | Run detail + counts |
| `GET` | `/api/v1/research-runs/{id}/activity` | Agent activity timeline |
| `GET` | `/api/v1/research-runs/{id}/brief` | Research brief |
| `GET` | `/api/v1/anomalies?runId=` | Anomalies for a run |
| `GET` | `/api/v1/hypotheses?runId=` | Hypotheses for a run |
| `POST` | `/api/v1/hypotheses/{id}/review` | HITL review |
| `GET` | `/api/v1/reports/{id}` | Research report |
| `GET` | `/api/v1/health` | Health check |

---

## Repository layout

```text
quant-agent/
├── backend/                 # FastAPI app, agents, Alembic, tests
│   └── app/
│       ├── agents/          # orchestration + specialized agents
│       ├── api/routes/      # REST endpoints
│       ├── db/              # SQLAlchemy models + session
│       ├── prompts/         # versioned LLM prompts
│       ├── scheduler/       # daily APScheduler job
│       ├── schemas/         # shared Pydantic contracts
│       └── services/        # market data, features, metrics, LLM
├── frontend/                # Next.js dashboard
├── config/universe.yaml     # asset universe
└── docker-compose.yml
```

---

## Implementation phases (all on `main`)

| Phase | Deliverable | Status |
|-------|-------------|--------|
| 1 | Architecture, schemas, DB, orchestration stubs | Complete |
| 2 | Market data + Monitoring | Complete |
| 3 | Hypothesis Generation (LLM) | Complete |
| 4 | Research Planning | Complete |
| 5 | Backtesting Engine | Complete |
| 6 | Critic Agent | Complete |
| 7 | Research Memory | Complete |
| 8 | Reporting | Complete |
| 9 | Scheduled cycles | Complete |
| 10 | Dashboard | Complete |
