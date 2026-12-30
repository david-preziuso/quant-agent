# AI Quant Research Agent

Autonomous multi-agent platform for quantitative research. It continuously monitors markets, turns anomalies into testable hypotheses, plans and backtests experiments, critiques results, and surfaces ranked findings for human review.

**No live trading or order execution.** Research and human-in-the-loop review only.

[Case study](https://david-preziuso.github.io/case-studies/quant-agent/) · [Forward scoring](docs/forward/README.md) · [Pre-registered experiments](docs/preregistration/)

Two published experiments illustrate when to stop. The [sector replication](docs/preregistration/2026-12-07-sector-laggard-replication.md) missed its predeclared significance threshold. The [volume breakout short](docs/preregistration/2026-12-08-volume-breakout-short.md) failed in discovery after adjusting the hedge. Neither proceeded to the final holdout.

---

## High-level overview

The system runs an end-to-end **research cycle** on a schedule (or on demand):

1. **Ingest** dividend-adjusted price/volume data for the current S&P 500 plus broad/sector ETFs (~507 symbols, 15 years), cached in Postgres and refreshed incrementally.
2. **Detect** market anomalies (abnormal volume, momentum, volatility spikes, large moves) with deterministic code — no LLM for math.
3. **Generate** structured, backtestable hypotheses (LLM when configured; deterministic fallback otherwise).
4. **Check research memory** for near-duplicate experiments and skip/extend when appropriate.
5. **Plan** executable experiments (entry/exit rules, costs, date ranges, metrics).
6. **Backtest** without look-ahead bias; compute Sharpe, drawdown, excess return, etc.
7. **Critique** results skeptically (rule engine + optional LLM); label PROMISING / NEEDS MORE RESEARCH / REJECTED / INSUFFICIENT_EVIDENCE.
8. **Validate** hypothesis consistency against source anomalies before planning (regenerate once on failure).
9. **Report** concise research briefs, persist the full run, and **auto-export CSV**.

Operators review findings in the Next.js UI: drill into counts, inspect agent activity, download CSVs, and approve/dismiss hypotheses.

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
│ 5pm ET NYSE │     │ (LangGraph FSM)  │     │ Agents          │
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

- **Universe:** [`config/universe.yaml`](config/universe.yaml) (S&P 500 members from [`config/sp500.yaml`](config/sp500.yaml) + ETFs; regenerate with `backend/scripts/refresh_sp500.py`). Fast 30-symbol dev universe: [`config/universe_mvp.yaml`](config/universe_mvp.yaml).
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

Or use **Run Research Cycle** on the dashboard.

### AI Research Brief

The completed daily brief separates **research conclusions** from **pipeline operations**:

1. **Executive Research Summary** — insight-first narrative  
2. **What the AI Learned** — conclusions from completed experiments only (no UUIDs / run logs)  
3. **Recommended Next Research** — structured follow-ups (`PROPOSED`; selected into the queue for a *future* cycle)  
4. **Top Research Opportunities** — Research Opportunity Score = unusualness / information richness, **not** expected return  
5. **Run Summary** — operational counts  
6. **Detailed pipeline outcomes** — drill-downs  

### Controlled autonomous follow-up research

After recommendations are generated, a **Follow-Up Selection** step may `QUEUE`, `DEFER`, or `DISMISS` each item using priority, opportunity score, classification, memory similarity, and guardrails. Queued items are **not** executed in the same run.

The **5:00 PM ET scheduled cycle** drains up to `MAX_FOLLOWUPS_PER_DAILY_RUN` queue items first (as generation+1 child hypotheses with full validation/memory/critic), then runs normal market research, then selects new follow-ups for tomorrow.

| Setting | Default |
|---------|---------|
| `AUTONOMOUS_FOLLOWUPS_ENABLED` | `true` |
| `MAX_FOLLOWUPS_PER_DAILY_RUN` | `3` |
| `MAX_RESEARCH_GENERATION_DEPTH` | `3` |
| `MAX_QUEUED_RESEARCH_ITEMS` | `20` |
| `MIN_FOLLOWUP_PRIORITY` | `MEDIUM` |

Manual runs default to **not** processing the queue unless `process_followups: true` is set on create. Humans can still queue/dismiss recommendations and cancel queue items via the API/UI.

### Research rigor

Every experiment is judged by deterministic **evidence gates**; an idea is labelled **PROMISING** only if it passes all of them:

| Gate | What it checks |
|------|----------------|
| `SAMPLE_QUALITY` | Enough independent (non-overlapping) events |
| `STATISTICAL_EVIDENCE` | Mean event excess vs SPY, date-clustered bootstrap CI |
| `VALIDATION` | Discovery → validation split; effect must persist out of sample |
| `FINAL_HOLDOUT` | Last ~25% of history stays untouched unless explicitly evaluated |
| `PORTFOLIO_VIABILITY` | The signal survives as a tradable equal-weight portfolio |
| `IMPLEMENTATION_COSTS` | Edge survives 1/5/10 bps per side (curve re-marked at each cost) |
| `ROBUSTNESS` | Positive in ≥60% of yearly windows **and** in both bull and bear markets (SPY vs 200-day SMA); volatility regimes and GICS sectors reported |
| `MULTIPLE_TESTING` | Benjamini–Hochberg FDR (q=0.10) across **every** experiment ever run, plus deflated Sharpe ratio |

The default lookback is 15 years (`BACKTEST_LOOKBACK_YEARS`). The case study describes a separate 26-year run with 657 instruments. Current-constituent studies carry survivorship bias. Historical studies can use point-in-time membership from `config/sp500_history.yaml` where sector and price coverage permit.

### Automatic daily schedule (5:00 PM ET)

The API process starts APScheduler on boot. By default it runs a full research cycle at **5:00 PM America/New_York** on **NYSE trading days only**.

| Setting | Default | Purpose |
|---------|---------|---------|
| `RESEARCH_SCHEDULER_ENABLED` | `true` | Set `false` to disable scheduled runs |
| `RESEARCH_SCHEDULE_HOUR` | `17` | Local hour in the configured timezone |
| `RESEARCH_SCHEDULE_MINUTE` | `0` | Local minute |
| `RESEARCH_SCHEDULE_TIMEZONE` | `America/New_York` | IANA timezone (DST-aware; not a fixed UTC offset) |

**Trading-day detection:** uses `pandas_market_calendars` (XNYS/NYSE). The job skips Saturdays, Sundays, and NYSE holidays. Early-close days still fire at 5:00 PM ET for the MVP.

**Sessions and catch-up:** each run belongs to the latest NYSE trading day whose 5:00 PM slot has passed. A run that starts late (the Mac slept through the slot and woke after midnight, or on the weekend) catches up that missed session instead of being skipped or using up the next day's slot.

**Dedupe:** skips if another research run is already active, or if a `SCHEDULED` run already started since the current session's slot.

**Nightly autopilot on a Mac:** `ops/launchd/install_autopilot.sh` runs the job under `caffeinate` and prints a `sudo pmset repeat wakeorpoweron …` command that wakes the Mac 5 minutes before each run. With the lid closed on battery, macOS can still sleep during a run; it finishes on the next wake.

```bash
# Disable scheduled runs
export RESEARCH_SCHEDULER_ENABLED=false

# Inspect scheduler
curl http://localhost:8000/api/v1/scheduler/status
```

### Research exports (CSV + PDF)

After every **COMPLETED** research run (manual or scheduled), the platform writes both artifacts under `EXPORT_DIR` (default `./exports`):

```text
quant-lab-research-YYYY-MM-DD-{short_run_id}.csv
quant-lab-research-YYYY-MM-DD-{short_run_id}.pdf
```

- **PDF** — complete human-readable AI Quant Research Report (executive summary, observations, opportunities, hypotheses, experiments, learnings, recommendations, lineage, methodology).
- **CSV** — one row per generated hypothesis with structured fields for downstream analysis (empty cells when metrics are unavailable).

Both are built from the same canonical `ResearchReportData` used by the Research Brief dashboard. Export failures are tracked per artifact and do **not** mark the research run as FAILED.

| Action | How |
|--------|-----|
| Download PDF | UI **Download PDF**, or `GET /api/v1/research-runs/{id}/export/pdf` |
| Download CSV | UI **Download CSV**, or `GET /api/v1/research-runs/{id}/export/csv` (also `.../export` for compatibility) |
| Regenerate | UI retry controls, or `POST .../export/pdf` / `POST .../export/csv` |

```bash
curl -OJ http://localhost:8000/api/v1/research-runs/{id}/export/pdf
curl -OJ http://localhost:8000/api/v1/research-runs/{id}/export/csv
curl -X POST http://localhost:8000/api/v1/research-runs/{id}/export/pdf
curl -X POST http://localhost:8000/api/v1/research-runs/{id}/export/csv
```

Configure path with `EXPORT_DIR=./exports`. Minimum trades for empirical evaluation: `MIN_BACKTEST_TRADES=20` (below that → `INSUFFICIENT_EVIDENCE`, not `REJECTED`).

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
| `GET` | `/api/v1/research-runs/{id}/export` | Download CSV (compat) |
| `POST` | `/api/v1/research-runs/{id}/export` | Regenerate CSV (compat) |
| `GET` | `/api/v1/research-runs/{id}/export/csv` | Download CSV |
| `POST` | `/api/v1/research-runs/{id}/export/csv` | Regenerate CSV |
| `GET` | `/api/v1/research-runs/{id}/export/pdf` | Download PDF report |
| `POST` | `/api/v1/research-runs/{id}/export/pdf` | Regenerate PDF report |
| `GET` | `/api/v1/anomalies?runId=` | Anomalies for a run |
| `GET` | `/api/v1/opportunities?runId=` | Research opportunities |
| `GET` | `/api/v1/hypotheses?runId=` | Hypothesis artifacts |
| `POST` | `/api/v1/hypotheses/{id}/review` | HITL review |
| `GET` | `/api/v1/reports/{id}` | Research report |
| `GET` | `/api/v1/forward-tracking` | Frozen rules tracked forward |
| `GET` | `/api/v1/paper-scorecard` | Paper-trading scorecard (simulated; no orders) |
| `GET` | `/api/v1/scheduler/status` | Scheduler health / next run |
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
├── config/universe.yaml     # asset universe (S&P 500 + ETFs)
├── config/sp500.yaml        # generated S&P 500 member list
├── config/universe_mvp.yaml # fast 30-symbol dev universe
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
| 11 | Correctness, CSV export, 5pm ET NYSE scheduler | Complete |
