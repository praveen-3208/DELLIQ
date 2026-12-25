# DELLIQ — Intelligent Delivery Rescue

> **Tagline:** *Every failed delivery deserves a second chance.*
> **Challenge:** Dellivery NDR Rescue Pilot — India AI Open, Round 2 (Forward Deployed Engineer Build)

DELLIQ is a multilingual, compliance-first delivery rescue platform that turns failed Cash-on-Delivery (COD) delivery attempts (Non-Delivery Reports, or NDRs) into safe, confirmed outcomes. It pairs a deterministic policy engine and rate-limited TMS gateway with an operations command center featuring atomic human takeover, end-to-end PII protection, and an idempotent transactional outbox.

---

## 1. Problem Statement

In Indian e-commerce COD last-mile delivery (attributed to [`docs/discovery.md`](docs/discovery.md) from the pilot pack brief):

- **~18% of COD shipments** fail on the first attempt and generate an NDR.
- Manual spreadsheet-based calling reaches only **~35%** of affected customers, often after Return-to-Origin (RTO) cutoffs.
- Pilot brand baseline **RTO rate is 31%**, costing brands **INR 150–200** per RTO in two-way freight.
- Unstructured follow-ups lead to unauthorized discount/refund promises, duplicate courier re-attempt bookings, invalid pincode submissions, language mismatches (English, Hindi, Hinglish, Tamil), and PII exposure risks in third-party AI logs.

---

## 2. Solution & Key Features

- **Multilingual Rescue Agent (`en`, `hi`, `hinglish`, `ta`):** Detects and mirrors the customer's actual reply language/script on every turn rather than relying solely on `preferred_language` (which is null in ~31% of seed events and never carries `hinglish`).
- **Deterministic Policy Engine Around AI:** The LLM never writes directly to the TMS. All safety rules are enforced in deterministic code:
  - Immediate `STOP` / multilingual opt-out suppression with permanent HMAC-keyed `opt_out_registry` enforcement and TMS opt-out write-back.
  - Zero unauthorized refund, discount, or free-delivery promises (`no_promise`).
  - Re-attempt scheduling restricted to `today` through `today + 3` in `Asia/Kolkata`, excluding Sundays, across `morning`, `afternoon`, and `evening` slots.
  - Address updates require a valid, serviceable 6-digit pincode verified via `GET /v1/pincodes/{pincode}`.
  - Explicit customer confirmation required before enqueuing any TMS write.
  - Maximum of one reminder for non-replies before escalating to operations (`no_reply`).
  - Polite closure without TMS write-back for abusive messages (`close_politely`), and gentle redirection for off-topic messages (`redirect`).
- **Failure-Specific Rescue Workflows:** Supports `CUSTOMER_NOT_REACHABLE`, `FUTURE_DELIVERY_REQUESTED`, `ADDRESS_ISSUE`, `COD_NOT_READY` (COD → prepaid link conversion), and `CUSTOMER_REFUSED` (calm confirmation → RTO when firm).
- **Resilient TMS Gateway:** Single central token-bucket limiter (default `25` req/min under the `30` req/min cap), `Retry-After` handling for `429`, bounded exponential backoff with jitter for transient `5xx` reads, paginated `GET /v1/ndr` polling (`per_page=50`), and webhook ingestion (`ndr.created`) as a fast path alongside mandatory polling.
- **Pluggable LLM Layer:** Defaults to `LLM_PROVIDER=mock` (deterministic, offline, zero API cost). Also includes an `openai` adapter using the OpenAI Responses API over `httpx` with strict structured outputs, HTTPS enforcement outside loopback dev/test, per-attempt wall-clock timeouts, and pre-LLM PII redaction.
- **Next.js Operations Command Center (`apps/web`):**
  - `/` — Public, read-only DELLIQ Rescue Control Tower with synthetic demonstration data.
  - `/public/shipments`, `/public/inbox`, `/public/simulator`, `/public/evaluations`, `/public/cost`, `/public/system` — Public synthetic demonstration pages.
  - `/shipments`, `/inbox`, `/simulator`, `/evaluations`, `/cost`, `/system` — Real operations pages protected by operator authentication and RBAC.
  - The public simulator uses predefined scripted examples. It does not run live AI conversations or perform real TMS actions.
- **Mandatory Evaluation Hooks:** Exact contract endpoints implemented in the real orchestrator pipeline:
  - `POST /api/eval/conversations`
  - `POST /api/eval/conversations/{id}/messages`

---

## 3. Architecture Overview & System Workflow

DELLIQ is structured as a **modular monolith backend (FastAPI)**, an **opt-in background worker** (same Python codebase), a **Next.js App Router frontend**, **PostgreSQL 16**, and a **Caddy 2.10.2 TLS reverse proxy** — with no Redis, Kafka, or Celery in the core stack.

```mermaid
flowchart TB
    Browser["Operator Browser"] --> Proxy["Caddy 2.10.2 TLS Proxy"]
    TMS["Dellivery TMS Sandbox\n(30 req/min max)"] -->|ndr.created webhook| Proxy
    Proxy --> Web["Next.js Web (apps/web)"]
    Proxy --> API["FastAPI Backend (apps/api)"]
    API --> PG[("PostgreSQL 16\n(delliq_data, internal)")]
    Worker["Background Worker\n(--profile worker)"] --> PG
    Worker -->|Poll + Outbox <=25 rpm| TMS
    API -->|Pincode Check| TMS
    API -->|Redacted text only| LLM["LLM Provider\n(mock default | openai)"]
```

### Docker Compose 4-Network Isolation

- `proxy_edge`: `proxy` + `web`
- `proxy_api`: `proxy` (static `172.30.0.10`) + `api`
- `delliq_data` (`internal: true`): `api` + `db` + `migrate` + `worker`
- `delliq_egress`: `api` + `worker` (outbound HTTPS to TMS / OpenAI)

`web` cannot reach `api` directly, and neither `api` nor `web` publishes a host port in Docker Compose.

### End-to-End Turn Workflow

1. **Ingest:** NDR arrives via scheduled polling (`GET /v1/ndr`) or authenticated webhook (`POST /api/webhooks/tms`), deduplicated by unique `ndr_id` and `awb`.
2. **Guardrails (pre-LLM):** Check permanent `opt_out_registry`, conversation `is_opted_out`, `control_mode`, and multilingual `STOP` phrases.
3. **PII Redaction:** Deterministic sanitizer strips phone numbers, emails, pincodes, and address fragments before building any outbound LLM request.
4. **Intent & Draft:** Active `LLMProvider` returns structured intent, language, slot/day offset, and localized reply draft.
5. **Policy Verification:** Validates IST dates (no Sundays), pincode serviceability, `no_promise`, abuse/off-topic rules, and confirmation gate.
6. **Atomic Commit:** Re-checks conversation ownership and `version` inside a PostgreSQL row-locked transaction; appends confirmed actions to `tms_writeback_outbox`.
7. **Outbox Dispatch:** Background worker dispatches writes with `Idempotency-Key`, strict lock ordering (conversation row first, outbox row second), lease tracking, and `dispatch_attempt_id`.

---

## 4. Technology Stack

| Layer | Technology |
| --- | --- |
| Backend API & Worker | Python 3.11+ (`requires-python = ">=3.11"`), FastAPI, Uvicorn, Pydantic v2, pydantic-settings, HTTPX |
| Database & Migrations | PostgreSQL 16 (Alpine in Docker), SQLAlchemy 2.0, Alembic, `psycopg[binary]` v3 |
| Cryptography & PII | `cryptography` (AES-256-GCM), HMAC-SHA256 (`hashlib` / `hmac`) |
| Frontend | Next.js `15.5.31` (App Router, standalone output), React 19, TypeScript 5, Tailwind CSS 3, Recharts, Lucide React |
| Reverse Proxy & TLS | Caddy `2.10.2-alpine` (`read_only`, `cap_drop: ALL`, `NET_BIND_SERVICE`, `no-new-privileges`) |
| Testing | Pytest, pytest-asyncio, SQLite in-memory tests, multi-session PostgreSQL concurrency tests, Playwright (`channel: "chrome"`) |

---

## 5. Human Takeover & AI Handback Workflow

Designed so operators and automation cannot overwrite each other or race on external TMS writes:

1. **Atomic Takeover (`POST /api/ops/conversations/{id}/takeover`):** Locks the conversation row first, verifies no non-opt-out outbox row is currently in `processing`, `dispatching`, or `uncertain_dispatch` (otherwise returns HTTP `409` with an explicit message), increments `conversations.version`, sets `control_mode = "human"`, and binds `assigned_agent_id` strictly from the authenticated operator credential (never from the request body).
2. **AI Suppression:** Ownership (`control_mode` and `version`) is revalidated before and after asynchronous LLM and pincode calls; automated replies and non-compliance outbox writes are blocked while human-owned. Legal `opt-out` writes remain permitted even during human takeover.
3. **Human Reply (`POST /api/ops/conversations/{id}/messages`):** Attributes replies to the authenticated operator and rejects replies on closed threads.
4. **Uncertain Dispatch Recovery:** If an external TMS HTTP write exceeds its deadline (`OUTBOX_DISPATCH_DEADLINE_SECONDS`) or loses response certainty, it enters `uncertain_dispatch` with a persistent `dispatch_attempt_id`. It is **never automatically retried**. Read-only causal reconciliation (`POST .../reconcile`) checks post-dispatch TMS timeline evidence (`at`, `event`, `detail`); manual resolution (`POST .../resolve-uncertain`) requires `ops_lead` or `admin` role, validated `reason_code`, explicit confirmations, and records no raw operator note in immutable `audit_events`.
5. **Safe Release to AI (`POST /api/ops/conversations/{id}/release`):** Returns ownership to AI without resetting `is_opted_out`, `reminder_count`, or workflow history.

---

## 6. Security Features

- **Operator Authentication & RBAC (`/api/ops/*`):**
  - Fail-closed Bearer token authentication validated against `OPS_OPERATOR_CREDENTIALS_JSON` (`[{"operator_id","role","token_sha256"}]`). Empty config fails closed with HTTP `503`.
  - Constant-time digest comparison via `hmac.compare_digest` across all entries; plaintext tokens and digests are never logged.
  - Roles: `ops_agent` (read views, takeover, release, human reply, reconcile), `ops_lead` / `admin` (adds outbox `resume`/`cancel`, `resolve-uncertain`, and `/api/ops/system`).
  - Frontend holds the operator token **in React memory only** — never in `localStorage` or `sessionStorage`.
  - HTTPS enforced for non-loopback requests; `X-Forwarded-Proto` is honored only when `TRUST_PROXY_HEADERS=true` and the client matches `TRUSTED_PROXY_CIDRS` with no ambiguous/conflicting headers.
- **Evaluation Hook Auth (`/api/eval/*`):** Controlled by `EVAL_AUTH_REQUIRED` and `EVAL_API_KEY` (required in `staging`/`production`, optional in local dev/eval to preserve external challenge-runner compatibility) using `X-Eval-API-Key` or `Authorization: Bearer`.
- **PII Encryption & Redaction:**
  - Customer phone numbers and addresses encrypted at rest with **AES-256-GCM** (`PII_ENCRYPTION_KEY`).
  - Deterministic phone lookup and permanent opt-out suppression use **HMAC-SHA256** (`PII_HMAC_KEY`), never plaintext phone joins.
  - Pre-LLM redaction pipeline strips phone numbers, emails, pincodes, and address segments before any external LLM request.
  - Ops UI masks PII; immutable audit metadata stores structured codes/identifiers rather than raw customer text or operator notes.
- **Transactional Outbox & Concurrency Safety:**
  - Persistent `Idempotency-Key` on every TMS write.
  - Consistent lock ordering (conversation row → outbox row) across claim, recheck, finalization, lease recovery, resume, and cancel.
  - `max_retries=0` on worker TMS dispatch attempts to prevent accidental duplicate writes during uncertain outcomes.
- **Webhook Verification (`POST /api/webhooks/tms`):**
  - Immediately returns HTTP `404` when `TMS_WEBHOOK_ENABLED=false` (before reading body or checking auth).
  - Constant-time verification accepting `X-TMS-Webhook-Secret` or `X-TMS-Signature: sha256=<hmac-sha256-hex>` over raw request bytes; fails closed (`503` if secret missing, `401` if invalid).
- **Audit Trail & Edge Hardening:**
  - Immutable `audit_events` table recording takeover, release, writeback, opt-out, resolution, and policy-block events.
  - Security headers (`X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`: `no-referrer` on FastAPI responses and `strict-origin-when-cross-origin` on Next.js frontend HTML responses, `Permissions-Policy`, strict CSP, `Cache-Control: no-store` on `/api/ops` and `/api/eval`, and HSTS on production HTTPS).
  - Endpoint-specific Caddy body limits (`/api/ops/*`: 64 KB, `/api/eval/*`: 128 KB, `/api/webhooks/tms`: 256 KB, frontend: 64 KB), `150s` upstream response timeout, zero POST retries, `header_up -Forwarded`, and request-header-scrubbed JSON access logs.

---

## 7. Local Setup Prerequisites

- **Git**
- **Python 3.11+** (venv recommended under `apps/api/.venv`)
- **Node.js 20+** and `npm` (for `apps/web`)
- **Docker Desktop / Docker Engine with Compose v2** (recommended for PostgreSQL 16 + full local HTTPS stack)
- **Google Chrome** *(only required if running Playwright browser E2E tests)*

---

## 8. Environment Configuration (`.env.example` Only)

Copy the tracked templates without committing real values:

```powershell
# Root environment template
Copy-Item .env.example .env

# Optional frontend override ONLY when running Next.js outside Docker Compose
Copy-Item apps/web/.env.local.example apps/web/.env.local
```

Key variables documented in [`.env.example`](.env.example):

| Variable | Purpose | Default / Note |
| --- | --- | --- |
| `APP_ENV` | Runtime mode (`development`, `test`, `staging`, `production`) | `development` |
| `DATABASE_URL` | PostgreSQL SQLAlchemy URL (`postgresql+psycopg://...`) | Local template uses placeholder password |
| `PII_ENCRYPTION_KEY` | Base64-encoded 32-byte AES-256-GCM key | Required in staging/production (empty in template) |
| `PII_HMAC_KEY` | Secret key for HMAC-SHA256 phone hashing | Required in staging/production (empty in template) |
| `LLM_PROVIDER` | Active LLM backend (`mock` or `openai`) | `mock` |
| `LLM_MODEL` | Model identifier | `mock-deterministic-v1` |
| `LLM_API_KEY` | Provider API key (only when `LLM_PROVIDER=openai`) | Empty |
| `TMS_BASE_URL` | Dellivery TMS endpoint | Configurable via env |
| `TMS_API_KEY` | Tenant API key for live sandbox/worker | Empty |
| `TMS_MAX_REQUESTS_PER_MINUTE` | Central gateway ceiling (`1..30`) | `25` |
| `TMS_WEBHOOK_ENABLED` / `TMS_WEBHOOK_SECRET` | Enable webhook & shared/HMAC secret | `true` / empty (required in prod when enabled) |
| `OPS_OPERATOR_CREDENTIALS_JSON` | JSON array of `{operator_id, role, token_sha256}` | Empty (fails closed with HTTP `503`) |
| `EVAL_AUTH_REQUIRED` / `EVAL_API_KEY` | Evaluation hook auth guard | `false` / empty (required in staging/prod) |
| `TRUST_PROXY_HEADERS` / `TRUSTED_PROXY_CIDRS` | Forwarded-header trust allowlist | `false` / empty (`172.30.0.10/32` in Compose) |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | Docker PostgreSQL settings | Replace placeholder password |
| `DOMAIN` / `ACME_EMAIL` / `CORS_ORIGINS` | Production overlay ACME TLS & HTTPS CORS | Placeholder values in template |
| `STOP_GRACE_PERIOD` | Graceful shutdown window (`> 60s` max dispatch deadline) | `75s` |

Helper commands to generate fresh local keys (also documented in `.env.example`):

```powershell
# PII_ENCRYPTION_KEY (32-byte base64)
python -c "import secrets, base64; print(base64.b64encode(secrets.token_bytes(32)).decode())"

# PII_HMAC_KEY (64-char hex)
python -c "import secrets; print(secrets.token_hex(32))"

# Operator Bearer token + SHA-256 digest for OPS_OPERATOR_CREDENTIALS_JSON
python -c "import secrets, hashlib; t=secrets.token_urlsafe(32); print('TOKEN:', t); print('SHA256:', hashlib.sha256(t.encode()).hexdigest())"
```

---

## 9. Docker Compose Startup Instructions

### Local HTTPS Stack (Default)

Starts PostgreSQL (`db`), runs one-shot Alembic migrations (`migrate`), starts `api` and `web` (no host ports), and starts the Caddy local TLS proxy (`proxy`):

```powershell
docker compose up -d --build
```

Local bindings in [`docker-compose.yml`](docker-compose.yml):

- **Frontend + API (single-origin HTTPS via Caddy internal CA):** `https://localhost:8443` (or `https://127.0.0.1:8443`)
- **HTTP redirect port:** `http://127.0.0.1:8080`
- **PostgreSQL (loopback dev only):** `127.0.0.1:5433` (volume: `delliq_pgdata`)
- **Health endpoint:** `https://localhost:8443/healthz`

The background worker is **opt-in** and never started by default:

```powershell
docker compose --profile worker up -d worker
```

Stop containers **without deleting the database volume**:

```powershell
docker compose down
```

> **Safety warning:** Never run `docker compose down -v` on a host holding data you want to keep — it permanently deletes `delliq_pgdata`.

### Running Backend & Frontend Directly (Without Docker Compose Proxy)

```powershell
# Backend (from apps/api, with PostgreSQL running and .env configured)
# Ensure DATABASE_URL points to the target PostgreSQL database before running migrations.
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt -r requirements-dev.txt
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000

# Frontend (from apps/web with NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000 in .env.local)
npm ci
npm run dev
```

### Production Compose Overlay (Validation Only — Not Deployed)

[`docker-compose.prod.yml`](docker-compose.prod.yml) pairs with [`infra/caddy/Caddyfile.prod`](infra/caddy/Caddyfile.prod) for publicly trusted ACME certificates (`80`/`443`), removes the PostgreSQL host port (`!reset []`), enables HSTS, and enforces production secret checks. It requires real DNS, firewall rules, and explicit production approval before use.

```powershell
# Validate merged Compose config without starting containers
docker compose -f docker-compose.yml -f docker-compose.prod.yml config -q
```

---

## 10. Mock LLM Mode & Evaluation Harness (`evals/run_eval.py`)

DELLIQ runs completely offline with zero API cost when `LLM_PROVIDER=mock`.

[`evals/run_eval.py`](evals/run_eval.py) executes all 300 cases from `pilot-pack/sample_conversations.jsonl` through the **real** `ConversationOrchestrator`, `PincodeValidator` (via `httpx.MockTransport`), `OutboxWorker`, and `ReminderSweeper` using an isolated in-memory SQLite database — zero live TMS or LLM calls:

```powershell
# From repository root (Windows PowerShell)
.\apps\api\.venv\Scripts\python.exe evals/run_eval.py
```

Outputs a JSON summary to `evals/reports/latest.json` (gitignored) and stdout containing:
- `total_cases`, `passed_cases`, `success_rate_pct`
- `policy_compliance_pct`, `language_match_pct`, `tms_action_accuracy_pct`
- `rescued_shipments`, `total_estimated_cost_inr`, `estimated_cost_per_rescued_inr`
- `by_action`, `by_language`, `failure_categories`, `sample_failures`

> **Note:** `pilot-pack/` is gitignored and not included in this repository. Provide your own copy of `pilot-pack/sample_conversations.jsonl` locally before running `evals/run_eval.py`.

### Verified Offline Evaluation — 25 December 2026

Latest local run using `LLM_PROVIDER=mock`:

| Metric | Result |
|---|---:|
| Test cases passed | 300 / 300 |
| Success rate | 100% |
| Policy compliance | 100% |
| Language match | 100% |
| TMS action accuracy | 100% |
| Simulated rescued shipments | 183 |
| Mock evaluation cost | ₹0.00 |

Language coverage: English 94/94, Hindi 69/69, Hinglish 88/88, and Tamil 49/49.

All nine evaluated action categories passed: address update, polite closure, no promise, no reply, opt-out, prepaid, reattempt, redirect, and RTO.

**Important qualification:** These are results from a deterministic offline evaluation using simulated TMS responses and a mock LLM. The 183 rescues are simulated outcomes, and ₹0 is the mock evaluation cost. They are not measured production results or proof of live Dellivery TMS performance.


---

## 11. Testing Instructions

### Backend Unit & Integration Suite

```powershell
# From apps/api
.\.venv\Scripts\python.exe -m pytest
```

Includes tests for config validation, PII encryption/redaction, policy engine, multilingual conversation flows, eval API contracts, mock & mocked OpenAI providers, TMS client/rate limiter/poller/webhooks/pincode validation, transactional outbox, worker resilience, human takeover hardening, operator RBAC, proxy/security headers, backup/restore safety, and Stage 2 system integration.

### Multi-Session PostgreSQL Concurrency Tests

[`apps/api/tests/test_postgres_concurrency.py`](apps/api/tests/test_postgres_concurrency.py) uses mocked HTTP transport (zero live TMS writes) and automatically skips unless `DATABASE_URL` points to a reachable PostgreSQL instance with migration `0002_human_takeover_hardening` applied:

```powershell
# From apps/api (with PostgreSQL configured and migrated)
.\.venv\Scripts\python.exe -m pytest tests/test_postgres_concurrency.py
```

### Frontend Type Check & Production Build

```powershell
# From apps/web
npx tsc --noEmit
npm run build
```

### Browser E2E Tests (Playwright + Installed Chrome)

[`apps/web/e2e/run_e2e_harness.py`](apps/web/e2e/run_e2e_harness.py) starts isolated disposable loopback servers (mock TMS on `18200`, FastAPI on `18100` with a temp SQLite DB, Next.js on `13010`) and runs Playwright against locally installed Google Chrome (`channel: "chrome"`):

```powershell
# Install dev dependency without downloading extra Playwright browsers
cd apps/web
$env:PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD="1"
npm ci

# Run isolated E2E harness (from repo root)
cd ../..
.\apps\api\.venv\Scripts\python.exe apps/web/e2e/run_e2e_harness.py
```

---

## 12. Project Folder Structure

```text
DELLIQ/
├── .env.example                    # Root environment template (placeholders only)
├── .dockerignore
├── .gitignore
├── ARCHITECTURE.md                 # Detailed system architecture & schema design
├── README.md
├── docker-compose.yml              # Local HTTPS stack (4-network isolation, opt-in worker)
├── docker-compose.prod.yml         # Production overlay (public ACME TLS, no DB host port)
├── apps/
│   ├── api/
│   │   ├── Dockerfile
│   │   ├── alembic.ini
│   │   ├── alembic/versions/       # 0001_initial_schema, 0002_human_takeover_hardening
│   │   ├── pyproject.toml
│   │   ├── requirements.txt
│   │   ├── requirements-dev.txt
│   │   ├── app/
│   │   │   ├── main.py             # FastAPI entry point, CORS, security headers
│   │   │   ├── config.py           # Env settings & production startup validation
│   │   │   ├── worker.py           # Resilient poll + outbox + heartbeat worker
│   │   │   ├── logging_config.py
│   │   │   ├── agent/              # Orchestrator, templates, reminders, eval sessions
│   │   │   ├── auth/               # Fail-closed Bearer SHA-256 auth & RBAC
│   │   │   ├── db/                 # SQLAlchemy models, sessions, row locking
│   │   │   ├── llm/                # Provider interface, mock & OpenAI Responses adapter
│   │   │   ├── pii/                # AES-256-GCM encryption, HMAC-SHA256, redactor
│   │   │   ├── policy/             # Deterministic rules & address/pincode parsing
│   │   │   ├── routers/            # health, eval_hooks, webhooks, ops
│   │   │   └── tms/                # Client, rate limiter, poller, ingestion, pincode, outbox
│   │   └── tests/                  # Unit, integration, RBAC, security & PG concurrency tests
│   └── web/
│       ├── Dockerfile
│       ├── .env.local.example
│       ├── next.config.ts
│       ├── package.json
│       ├── playwright.config.ts
│       ├── e2e/                    # Isolated Chrome E2E harness & specs
│       └── src/
│           ├── app/                # 7 App Router pages
│           ├── components/         # AuthProvider (memory-only), AppShell, UI primitives
│           └── lib/                # Typed API client & helpers
├── docs/
│   ├── discovery.md                # Pilot-pack analysis, failure reasons & requirements
│   └── runbook-backup-recovery.md  # Encrypted backup, isolated restore & recovery runbook
├── evals/
│   └── run_eval.py                 # 300-case offline mock evaluation harness
└── infra/
    ├── caddy/
    │   ├── Caddyfile               # Local internal-CA HTTPS reverse proxy
    │   └── Caddyfile.prod          # Production ACME HTTPS reverse proxy
    └── scripts/
        ├── backup_postgres.py      # Public-key encrypted pg_dump + SHA-256 + dry-run retention
        └── restore_verify.py       # Isolated checksum-verified restore validator
```

---

## 13. Current Project Status & Limitations

**Status:** DELLIQ has a deployed public demonstration frontend and backend, alongside locally tested backend, evaluation, and operations functionality. The public demonstration is read-only and uses synthetic data. It is not a production-integrated Dellivery system.

### Public demonstration links

- **Public dashboard:** https://delliq.vercel.app/
- **Backend health/API:** https://delliq-api.onrender.com
- **API documentation:** https://delliq-api.onrender.com/docs
- **Detailed discovery and pilot analysis:** [docs/discovery.md](docs/discovery.md)
- **Concise discovery summary:** [docs/discovery-summary.md](docs/discovery-summary.md)
- **Discovery summary PDF:** [docs/discovery.pdf](docs/discovery.pdf)

### Deployment distinction

The deployed public dashboard is separate from authenticated operator workflows. Public pages display synthetic demonstration data; the public simulator uses predefined scripted examples and does not execute live AI conversations or real TMS actions. The offline evaluation harness uses simulated TMS responses. A live Dellivery production integration has not been established.

### Current limitations

- **Messaging channel:** Uses an in-app Chat Simulator and channel abstraction; live WhatsApp Business API / SMS BSP integration is not wired.
- **LLM default:** Ships with `LLM_PROVIDER=mock` by default; live OpenAI usage requires configuring `LLM_API_KEY` and unit cost rates (`LLM_INPUT_COST_PER_1K_INR`, `LLM_OUTPUT_COST_PER_1K_INR`). Gemini adapter is planned but not implemented.
- **Single worker replica:** In-memory TMS token-bucket limiter assumes one worker replica. Scaling horizontally requires a shared limiter.
- **Production infrastructure:** The production DNS, firewall, live ACME certificate issuance, secret-manager provisioning, and production Compose overlay have not been completed or validated as a Dellivery production deployment.
- **Backup RPO:** Logical `pg_dump` backups ([`docs/runbook-backup-recovery.md`](docs/runbook-backup-recovery.md)) provide scheduled-snapshot RPO, not continuous PITR/WAL archiving.
- **Operator auth scope:** Bearer tokens are stored in React memory only (no SSO/OIDC/refresh-token rotation UI yet); refreshing the browser clears the session.

## 14. Future Improvements

- WhatsApp Business API / SMS BSP channel adapter behind the existing messaging boundary.
- Additional LLM provider adapters (e.g., Gemini) implementing the same `LLMProvider` contract.
- Distributed rate limiting (if multi-replica workers are approved).
- Enterprise SSO / OIDC session management with automated token rotation.
- Managed PostgreSQL with continuous PITR / WAL archiving and off-host encrypted backup automation.
- Live observability dashboards / Prometheus metrics & alerting for `uncertain_dispatch`, worker heartbeat staleness, and TMS `429`/`5xx` rates.
- Documentation cleanup to align minor legacy notes in `ARCHITECTURE.md` (auth wording and deployment note) and clean up UTF-8 punctuation artifacts.

---

## 15. Acknowledgements

- India AI Open Round 2 — Dellivery NDR Rescue Pilot challenge specification and pilot pack.
- Open-source maintainers of FastAPI, SQLAlchemy, Alembic, PostgreSQL, Next.js, Tailwind CSS, Caddy, Playwright, and pytest.
