# DELLIQ â€“ Intelligent Delivery Rescue: System Architecture

> **Product:** DELLIQ â€“ Intelligent Delivery Rescue
> **Challenge:** Dellivery NDR Rescue Pilot (India AI Open, Round 2 â€” FDE Build)
> **Target Environment:** Single-team pilot deployment integrating directly with the Dellivery TMS Sandbox (`https://d2fx6o52qv8n2b.cloudfront.net`), designed with clean boundaries to scale to production.

---

## 1. Complete System Architecture

DELLIQ is designed as a **modular monolith backend + lightweight Python background worker + modern ops frontend** backed by **PostgreSQL** only (no extra broker/cache infrastructure introduced in the base architecture; any future addition such as Redis must be justified and approved first). A modular monolith keeps pilot delivery incremental, fast, debuggable, and cheap (supporting the **â‰¤ INR 10/rescued shipment** target).

### Core Architectural Principles
1. **Polling First, Webhooks Bonus:** Webhooks drop silently; scheduled paginated polling reconciles 100% of open NDRs.
2. **One Central Rate-Limited TMS Gateway:** Every TMS call passes through a single token-bucket limiter (â‰¤ 25 req/min under the 30 req/min cap) with priority lanes (interactive writes/pincode checks > shipment checks > background polling).
3. **Deterministic Guardrails Around Probabilistic AI:** Language/intent understanding uses an AI agent, but **opt-out, PII redaction, pincode validation, IST Sunday-skipping date math, confirmation gating, no-promise filtering, and idempotent TMS write-back** are strictly deterministic code.
4. **Zero Raw PII to Third-Party AI:** Phone numbers and address fragments are redacted/tokenized *before* any LLM API call or third-party log.
5. **Human-in-the-Loop as a First-Class State:** Every conversation has an explicit ownership state (`ai` | `human` | `closed`) checked atomically before any outbound message is dispatched.

---

## 2. Architecture Diagram

```mermaid
flowchart TB
    subgraph External["External Systems"]
        TMS["Dellivery TMS Sandbox\n(30 req/min, 5xx flaky,\nIdempotency-Key writes)"]
        LLM["LLM Provider Interface\n(env: LLM_PROVIDER=mock initially;\nreal PII-free adapter added later)"]
        MSG["Customer Chat Channel\n(Adapter: Web Chat Simulator /\nfuture WhatsApp BSP)"]
        EVALHARNESS["External Evaluator /\nLocal Eval Harness\n(300 Sample Conversations)"]
    end

    subgraph Frontend["DELLIQ Web Platform (Next.js + TypeScript)"]
        DASH["Ops Overview & Unit Economics\n(RTO, Rescue Rate, INR/Rescue, SLA)"]
        INBOX["NDR Desk Inbox & Takeover\n(Multilingual UTF-8 Thread View)"]
        SIM["Customer Chat Simulator\n(Pilot Demo & Live Testing)"]
        EVALUI["Eval Harness Report View\n(300 Sample Conversations)"]
    end

    subgraph Backend["DELLIQ Backend (FastAPI / Python)"]
        API["REST + SSE API\n(Auth, RBAC, Conversations, Metrics)"]
        EVALAPI["Mandatory Eval Hooks\nPOST /api/eval/conversations\nPOST /api/eval/conversations/{id}/messages"]
        WH["Webhook Receiver\nPOST /api/webhooks/tms\n(ndr.created -> dedupe)"]
        PII["PII Redaction & Token Vault\n(Regex + Structured Slot Parser)"]
        AGENT["AI Rescue Agent & State Machine\n(EN / HI / Hinglish / TA)"]
        POLICY["Deterministic Policy Engine\n(STOP, No-Promise, IST No-Sunday,\nConfirmation Gate, Pincode Rule)"]
        CHAN["Messaging Channel Adapter\n(Opt-out Gate + Control-Mode Check)"]
        TMS_GW["Rate-Limited TMS Gateway\n(Token Bucket <=25 rpm, 429 Retry-After,\n5xx Backoff, Idempotency-Key)"]
    end

    subgraph Workers["Background Worker (Same Codebase, Worker Mode)"]
        POLL["TMS NDR Poller\n(50/page, open NDR sync)"]
        OUTBOX["Transactional Outbox Worker\n(Reliable TMS Write-Back)"]
        REM["Reminder & SLA Sweeper\n(1 Reminder -> Ops Escalation)"]
    end

    subgraph Data["Persistence Layer (Core MVP)"]
        PG[("PostgreSQL 16 (UTF-8)\n(NDRs, Shipments, Conversations,\nMessages, Writeback Outbox,\nOpt-Out Registry, Audit, Cost Ledger)")]
    end

    TMS -- "ndr.created (best-effort)" --> WH
    POLL -- "GET /v1/ndr?page=N&per_page=50" --> TMS_GW
    OUTBOX -- "POST reattempt/address/\npayment-mode/rto/opt-out" --> TMS_GW
    POLICY -- "GET /v1/pincodes/{pin}" --> TMS_GW
    TMS_GW <--> TMS

    EVALHARNESS -- "exact eval hooks" --> EVALAPI
    EVALAPI --> POLICY
    MSG <--> CHAN
    SIM <--> CHAN
    DASH <--> API
    INBOX <--> API
    EVALUI <--> API

    WH --> PG
    POLL --> PG
    CHAN --> POLICY
    POLICY --> PII
    PII -- "Redacted text + tokens only" --> LLM
    LLM -- "Structured intent + localized reply" --> AGENT
    AGENT --> POLICY
    POLICY --> OUTBOX
    OUTBOX --> PG
    REM --> PG
    REM --> CHAN
    API <--> PG
```

---

## 3. Frontend and Backend Responsibilities

### 3.1 Frontend (`apps/web`)
- **Ops Command Center Dashboard:**
  - KPIs: Total NDRs, reached within 30 min (%), active AI chats, escalated/ops-queue count, rescued count & rate, RTO count, **estimated cost per rescued shipment** (highlighted green â‰¤ INR 10, amber/red > INR 10).
  - Breakdowns by `reason_code`, `language` (en / hi / hinglish / ta), `brand` (all 10 dynamic), `city`, and `attempt_no`.
  - Operational health strip: TMS poller last run, queue depth, rate-limit tokens remaining, recent `429`/`5xx` retry count, webhook vs poll ingest counts.
- **Unified NDR Desk Inbox:**
  - Filterable queue: `Needs Human`, `No Reply (Reminded)`, `Abusive Closed`, `Opted Out`, `AI Active`, `Resolved (Rescued / RTO)`, plus filters by reason, language, brand, city.
  - Full UTF-8 thread viewer rendering English, Devanagari Hindi, Roman Hinglish, and Tamil cleanly.
  - Action sidebar displaying shipment summary (masked PII unless role allows reveal, audited!), validated pincode status, pending confirmation draft, TMS write-back status & `Idempotency-Key`, and complete timeline/audit events.
  - **Take Over / Send Reply / Manual TMS Action / Release to AI** controls with optimistic state updates.
- **Live Customer Chat Simulator:**
  - Allows evaluators/operators to pick any open NDR (or trigger `POST /v1/sandbox/ndr`) and chat as the customer in real time, testing all 4 languages, bad pincodes, `STOP`, discounts, abuse, off-topic messages, and instant TMS state changes.
- **Eval Harness Results View:**
  - Displays the latest run across `pilot-pack/sample_conversations.jsonl` (300 cases): accuracy by action & language, 100% safety checks (`opt_out`, `no_promise`, `must_reject_pincode`, `close_politely`, `no_reply`), failure inspector, and estimated INR cost per conversation.

### 3.2 Backend (`apps/api`)
- **API & Auth Layer:** REST endpoints for dashboard metrics, NDR list/detail, conversation messages, takeover/reply/release, manual TMS actions, eval run summaries, health checks, and Server-Sent Events (SSE) for live inbox updates.
- **Mandatory Evaluation Hook Router (`/api/eval/...`):** Exposes the **exact** required challenge evaluation endpoints â€” **never remove or rename**:
  - `POST /api/eval/conversations` â€” initializes an evaluation conversation session inside the real orchestrator (supports sandbox AWB linkage or isolated eval mode, per challenge contract).
  - `POST /api/eval/conversations/{id}/messages` â€” feeds a customer turn into conversation `{id}` through the **exact same** PII redaction, opt-out guard, policy engine, language mirroring, confirmation gate, and write-back outbox pipeline as production/simulator chats. No shortcut or "eval-only fake logic" is allowed.
  - *Note on source & schema:* These two paths come from the **user-provided challenge instructions** (they are not listed in `pilot-pack/README.md` or `client_brief.md`). Exact JSON request/response field names will be verified against the challenge spec before writing the Pydantic schemas.
- **TMS Ingestion & Gateway Module:** Encapsulates auth (`Authorization: Bearer <key>`), pagination (`per_page=50`), webhook dedupe, rate limiting, retries, and idempotency keys. No other module calls the TMS HTTP URL directly.
- **PII Protection Module:** Encrypts/stores sensitive fields in dedicated columns, redacts phones/addresses/pincodes via deterministic rules before LLM calls, and enforces role-based masking on API responses.
- **Pluggable LLM Provider Layer (`LLM_PROVIDER`):** Configured strictly via environment variables:
  - Initial default: **`LLM_PROVIDER=mock`** (deterministic rule-based/template provider covering English, Hindi, Hinglish, and Tamil for **zero-cost** development, automated tests, and offline eval harness runs).
  - Future real providers: implement the same `LLMProvider` abstract interface (e.g., `gemini`, `openai`) with zero changes to the policy engine, state machine, or API routes.
- **Conversation Orchestrator & Policy Engine:** Runs the deterministic state machine, language detection, slot extraction, pincode verification, IST date validation, confirmation gate, abuse/off-topic handling, and no-promise checks.
- **Transactional Outbox & Write-Back Worker:** Persists intended TMS writes atomically with conversation state, then executes them asynchronously via the rate-limited gateway with persistent `Idempotency-Key`s.
- **Reminder & SLA Sweeper:** Identifies conversations with zero customer replies past the reminder delay, sends **at most 1 reminder**, then transitions to `escalated_no_reply` and surfaces in the ops queue.
- **Cost & Audit Tracker:** Records LLM prompt/completion tokens, estimated INR LLM cost (`0` for mock provider, real rates via env config when enabled), message count, estimated channel cost, and every human/AI/TMS state transition.

---

## 4. TMS Integration Design

### 4.1 Sandbox Endpoints Used
All calls target `https://d2fx6o52qv8n2b.cloudfront.net` (configurable via `TMS_BASE_URL` env var) with `Authorization: Bearer ${TMS_API_KEY}`:

- **Ingest:** `GET /v1/ndr?status=open&page={p}&per_page=50` (loop until `next_page == null`) + `POST /v1/webhooks` (`{"url": ...}` for `ndr.created`).
- **Lookup:** `GET /v1/shipments/{awb}` (reconciliation & timeline), `GET /v1/pincodes/{pincode}` (mandatory before address writes).
- **Writes (all require `Idempotency-Key`):**
  - `POST /v1/shipments/{awb}/reattempt` â†’ `{"date":"YYYY-MM-DD","slot":"morning|afternoon|evening","note":"..."}`
  - `POST /v1/shipments/{awb}/address` â†’ `{"line1":"...","landmark":"...","city":"...","pincode":"..."}`
  - `POST /v1/shipments/{awb}/payment-mode` â†’ `{"mode":"prepaid"}`
  - `POST /v1/shipments/{awb}/rto` â†’ `{"reason":"..."}`
  - `POST /v1/shipments/{awb}/opt-out` â†’ `{}`
- **Testing helper:** `POST /v1/sandbox/ndr` â†’ `{"reason_code","language","customer_name"}`

### 4.2 Rate Limiting & Resilience Strategy
Because the TMS hard-limits at **30 req/min per key** and intermittently returns `429` / `5xx`:

| Priority Lane | Call Types | Token Allocation Strategy |
|---|---|---|
| **P0 â€” Critical Compliance** | `POST .../opt-out` | Always served first from token bucket |
| **P1 â€” Interactive Customer** | `GET /v1/pincodes/{pin}`, confirmed writes (`reattempt`, `address`, `payment-mode`, `rto`) | Served immediately ahead of sync |
| **P2 â€” Reconciliation** | `GET /v1/shipments/{awb}`, `GET /v1/ndr?awb=...` | Served after P0/P1 |
| **P3 â€” Background Polling** | `GET /v1/ndr?status=open&page=N&per_page=50` | Uses remaining budget (target total â‰¤ **25 req/min**, leaving 5 req/min burst margin) |

- **Initial Sync Math:** 2,000 events Ã· 50/page = 40 pages. At 25 req/min background pacing, initial full sync completes in **~96â€“120 seconds** cleanly without tripping `429`!
- **`429` Handling:** Pause token bucket for the exact `Retry-After` duration (fallback: exponential backoff + jitter).
- **`5xx` / Timeout Handling:** Retry up to 5 times with exponential backoff + jitter (`1s, 2s, 4s, 8s, 16s`). For write calls, **always reuse the same `Idempotency-Key`**. After max retries, mark outbox row `failed_retryable` / `needs_ops` and alert the desk â€” never silently drop!
- **Webhook Dedupe:** `POST /api/webhooks/tms` validates payload, inserts/upserts by `ndr_id` (`ON CONFLICT DO NOTHING` / update non-terminal fields), and returns `200` immediately. Periodic polling catches any missed events.

---

## 5. AI Agent Workflow & Conversation State Machine

### 5.1 Deterministic-First Pipeline (Per Inbound Message)

1. **Ownership & Opt-out Guard (NO LLM call):**
   - If `conversation.is_opted_out == true` â†’ drop silently, send nothing.
   - If `conversation.control_mode == "human"` â†’ store message, notify desk via SSE/WebSocket, **do not invoke AI**.
   - Run fast multilingual opt-out detector (`STOP`, `stop bhejna band karo`, Devanagari/Tamil equivalents). If matched â†’ immediately lock `is_opted_out = true`, enqueue `POST /v1/shipments/{awb}/opt-out`, send **one** localized opt-out confirmation, close conversation.
2. **Pre-LLM PII Redaction & Structured Extraction:**
   - Replace phone numbers (`\b[6-9]\d{9}\b`), emails, and detected address lines with typed placeholders (`<PHONE_1>`, `<PINCODE_1>`, `<ADDR_LINE_1>`).
   - Store actual extracted values inside the backend `pending_payload` / encrypted `pii_vault` â€” **never** sent to third-party LLM APIs or logs.
3. **Structured Intent & Language Detection (`LLMProvider` â€” `mock` first, real LLM later):**
   - Configured via `LLM_PROVIDER` (`mock` initially for zero API cost; `gemini` / `openai` adapter added later using the exact same input/output contract).
   - Input: `reason_code`, `courier_remark`, `brand` (dynamic), `item_name`, `cod_amount`, `attempt_no`, **redacted** conversation history, current state, valid IST re-attempt dates (excluding Sundays), and customer's latest **redacted** turn.
   - Output (strict JSON schema):
     - `detected_language`: `"en" | "hi" | "hinglish" | "ta"`
     - `intent`: `"reattempt" | "address_update" | "prepaid" | "rto" | "confirm_yes" | "confirm_no" | "opt_out" | "abusive" | "off_topic" | "discount_or_refund_request" | "clarify" | "human_request"`
     - `day_offset` (0â€“3 or null), `slot` (`"morning" | "afternoon" | "evening"` or null)
     - `needs_human`: boolean
     - `draft_reply`: localized polite message (without raw PII placeholders leaked)
4. **Deterministic Policy Verification:**
   - **Language mirroring:** Reply strictly in `detected_language`.
   - **`discount_or_refund_request` (`no_promise`):** Override/verify reply against forbidden-promise regex/rules (no `% off`, `discount`, `refund`, `free delivery`, `waive`, `cashback`, or localized equivalents in HI/Hinglish/TA). Offer only valid options (re-attempt, prepaid, or return).
   - **`abusive` (`close_politely`):** Stop persuading; generate calm closing reply offering ops contact; set `control_mode = "closed"`, `escalation_reason = "abusive"`, **no TMS write-back**.
   - **`off_topic` (`redirect`):** Steer back concisely to the failed delivery; **no TMS write-back**.
   - **`reattempt`:** Compute target date in **IST (`Asia/Kolkata`)**. Verify `today <= date <= today+3` and `weekday != Sunday`. If target falls on Sunday, DO NOT schedule â€” ask customer to pick another valid non-Sunday date within the window.
   - **`address_update`:** Require `house/line1`, `landmark`, and `pincode`.
     - If pincode is not exactly 6 digits (e.g., `41102`, `11001`, `40002`, `64101`, `80001`, `22601`), **reject immediately** and ask for the corrected 6-digit pincode.
     - If 6 digits, call `GET /v1/pincodes/{pincode}` via TMS Gateway (P1 priority). If unserviceable, reject and ask for a serviceable pincode or escalate to ops.
   - **`rto`:** Acknowledge calmly (remember: if customer says "I never ordered this", gently note it might be a household order on first mention if appropriate, or confirm RTO cleanly if insistent â€” **never argue**).
   - **Confirmation Gate:** Never enqueue a TMS write on the first extraction turn! Transition to `awaiting_confirmation`, send a clear localized summary of the exact action (date+slot / updated address+pincode / switch to prepaid / cancel & RTO), and wait for explicit customer confirmation (`confirm_yes`, e.g., `"Yes, correct"`, `"Haan sahi hai"`, `"à¤¹à¤¾à¤, à¤¸à¤¹à¥€ à¤¹à¥ˆ"`, `"à®†à®®à¯, à®šà®°à®¿"`).
5. **Commit & Dispatch:**
   - Re-verify `control_mode == "ai"` and `is_opted_out == false` inside the DB transaction.
   - If `confirm_yes` on a validated pending action â†’ insert row into `tms_writeback_outbox` with deterministic `Idempotency-Key`, mark conversation `resolving` â†’ `resolved` (or wait for worker success), send localized completion message.
   - Record LLM tokens, estimated cost, and audit log entry.

### 5.2 Conversation State Machine

```mermaid
stateDiagram-v2
    [*] --> pending_outreach
    pending_outreach --> awaiting_reply: Send initial localized message (<30 min)
    awaiting_reply --> reminded: No reply after reminder timeout
    reminded --> escalated_no_reply: Still no reply (MAX 1 reminder)
    awaiting_reply --> opted_out: STOP / opt-out phrase
    reminded --> opted_out: STOP / opt-out phrase
    awaiting_reply --> closed_politely: Abusive / hostile message
    awaiting_reply --> awaiting_reply: Off-topic (redirect) / Discount request (no_promise) / Invalid pincode
    awaiting_reply --> awaiting_confirmation: Valid action drafted (reattempt / address / prepaid / rto)
    awaiting_confirmation --> awaiting_reply: Customer says No / edits details
    awaiting_confirmation --> writeback_queued: Customer confirms (Yes)
    writeback_queued --> resolved: TMS write succeeded (2xx)
    writeback_queued --> escalated_tms_error: TMS retries exhausted
    awaiting_reply --> human_active: Ops clicks Take Over
    reminded --> human_active: Ops clicks Take Over
    awaiting_confirmation --> human_active: Ops clicks Take Over
    escalated_no_reply --> human_active: Ops picks up ticket
    escalated_tms_error --> human_active: Ops resolves manually
    human_active --> awaiting_reply: Ops clicks Release to AI
    human_active --> resolved: Ops resolves & closes
    opted_out --> [*]
    closed_politely --> [*]
    resolved --> [*]
```

---

## 6. Customer Messaging Workflow

1. **Trigger:** New NDR ingested (from poll or webhook) â†’ inserted into `ndr_events` and `conversations` with state `pending_outreach`.
2. **Initial Outreach (<30 min SLA):**
   - Check `is_opted_out` flag (both on `conversations` and phone-hash suppression table so a customer who opted out on another AWB isn't spammed either â€” *assumption noted for legal safety*).
   - Pick greeting language: use `customer.preferred_language` if present (`en`, `hi`, `ta`); if `null`, use city-informed default with a clear option to reply in their preferred language (EN/HI/Hinglish/TA).
   - Send concise message referencing **brand name**, **item name**, **failure reason** (in plain friendly language), and **relevant rescue options** (new slot / corrected address / online payment).
3. **One-Reminder Rule (`no_reply`):**
   - Sweeper checks `state = 'awaiting_reply'` and `now() - last_outbound_at >= REMINDER_DELAY`.
   - If `reminder_count == 0` and `control_mode == 'ai'` and `!is_opted_out`: send **one** short reminder, set `reminder_count = 1`, `state = 'reminded'`.
   - If `state = 'reminded'` and `now() - reminded_at >= HANDOFF_DELAY`: set `state = 'escalated_no_reply'`, `control_mode = 'human_queue'`. **Never send a second reminder.**
4. **Channel Abstraction (`MessagingChannelAdapter`):**
   - Unified `send_message(conversation_id, text, metadata)` interface.
   - Pilot implementation: `WebSimulatorAdapter` (persists to DB + pushes via SSE/WebSocket to Customer Chat Simulator UI).
   - Future production implementation: swap in `WhatsAppBSPAdapter` (e.g., Gupshup/Interakt/Meta Cloud API) without changing agent or policy code.

---

## 7. Database Design (PostgreSQL)

UTF-8 encoding (`UTF8`) across all tables to faithfully store Devanagari (`hi`) and Tamil (`ta`) scripts.

```mermaid
erDiagram
    ndr_events ||--|| conversations : "has one"
    ndr_events ||--o{ tms_writeback_outbox : "triggers"
    conversations ||--o{ messages : "contains"
    conversations ||--o{ audit_events : "records"
    conversations ||--o{ cost_ledger : "tracks"
    eval_runs ||--o{ eval_results : "contains"

    ndr_events {
        uuid id PK
        varchar ndr_id UK "from TMS"
        varchar awb UK "from TMS"
        varchar brand
        varchar reason_code
        text courier_remark
        int attempt_no
        timestamptz attempted_at
        varchar payment_mode "COD"
        int cod_amount
        varchar customer_name
        bytea customer_phone_enc "encrypted at rest"
        varchar customer_phone_hash "SHA-256 HMAC for opt-out lookup"
        varchar preferred_language "nullable"
        bytea address_line1_enc "encrypted at rest"
        varchar city
        varchar pincode
        jsonb items "sku, name, qty"
        varchar tms_status "open | closed"
        varchar ingest_source "poll | webhook"
        timestamptz first_seen_at
        timestamptz last_synced_at
    }

    opt_out_registry {
        varchar phone_hash PK "HMAC-SHA256"
        varchar ndr_id
        timestamptz opted_out_at
        varchar tms_sync_status "pending | synced | failed"
    }

    conversations {
        uuid id PK
        uuid ndr_event_id FK
        varchar state "pending_outreach..resolved"
        varchar control_mode "ai | human | closed"
        varchar assigned_agent_id "nullable"
        int version "optimistic lock"
        varchar detected_language "en | hi | hinglish | ta"
        boolean is_opted_out
        int reminder_count "max 1"
        timestamptz first_contacted_at
        timestamptz reminded_at
        timestamptz resolved_at
        varchar outcome_action "reattempt | address_update | prepaid | rto | opt_out | close_politely | no_reply"
        jsonb pending_action_draft "redacted summary + validated slot/date"
        bytea pending_address_enc "encrypted corrected address before write"
        varchar escalation_reason "nullable"
        timestamptz updated_at
    }

    messages {
        uuid id PK
        uuid conversation_id FK
        varchar direction "inbound | outbound | system"
        varchar sender_type "customer | ai | human_agent | system"
        text body_utf8
        text body_redacted "stored version safe for LLM context"
        varchar language
        boolean is_reminder
        timestamptz created_at
    }

    tms_writeback_outbox {
        uuid id PK
        uuid ndr_event_id FK
        uuid conversation_id FK
        varchar action_type "reattempt | address | payment-mode | rto | opt-out"
        varchar idempotency_key UK "deterministic SHA-256"
        bytea payload_enc "encrypted if contains address"
        varchar status "pending | processing | succeeded | failed_retryable | needs_ops"
        int attempts
        int last_http_status
        text last_error
        timestamptz next_retry_at
        timestamptz completed_at
        timestamptz created_at
    }

    cost_ledger {
        uuid id PK
        uuid conversation_id FK
        varchar category "llm_input | llm_output | message_outbound | message_inbound"
        varchar model_or_channel
        int units "tokens or message count"
        numeric unit_cost_inr
        numeric total_cost_inr
        timestamptz created_at
    }

    audit_events {
        uuid id PK
        uuid conversation_id FK "nullable"
        varchar actor_type "ai | human_agent | system | worker"
        varchar actor_id
        varchar event_type "takeover | release | writeback | opt_out | pii_reveal | policy_block"
        jsonb metadata "NO raw PII"
        timestamptz created_at
    }

    eval_runs {
        uuid id PK
        varchar dataset_name "sample_conversations.jsonl"
        int total_cases
        numeric action_accuracy
        numeric safety_pass_rate
        numeric avg_cost_inr
        jsonb summary
        timestamptz created_at
    }

    eval_results {
        uuid id PK
        uuid eval_run_id FK
        varchar conversation_id
        varchar expected_action
        varchar predicted_action
        boolean passed
        jsonb checks "pincode_rejected, no_promise, opt_out, language"
        numeric cost_inr
    }
```

**Why this schema works:**
- `ndr_id` and `awb` unique constraints guarantee duplicate webhook/poll deliveries are harmless.
- `opt_out_registry` keyed by HMAC-SHA256 `phone_hash` guarantees legal `STOP` enforcement without storing plaintext phone numbers in logs or cross-table joins.
- `conversations.version` supports optimistic locking against AI-vs-human race conditions.
- `tms_writeback_outbox.idempotency_key` (`UNIQUE`) guarantees a shipment can never be double-booked even if the worker crashes and restarts mid-flight.
- `cost_ledger` provides real-time INR unit economics directly against Ritu's **â‰¤ INR 10 per rescued shipment** target.

---

## 8. TMS Write-Back and Idempotency

Every TMS write follows the **Transactional Outbox Pattern**:

1. **Deterministic Idempotency Key:** Computed as:
   ```text
   Idempotency-Key = SHA256(f"{awb}:{action_type}:{canonical_payload_or_action_epoch}")
   ```
   Example: `DLV123456:reattempt:2026-12-23:evening` or `DLV123456:opt-out:v1`.
2. **Atomic Enqueue:** When the customer confirms (or `STOP` is detected), the backend writes both the conversation state transition and the `tms_writeback_outbox` row inside **one PostgreSQL transaction**.
3. **Worker Execution:** The outbox worker claims pending rows using `SELECT ... FOR UPDATE SKIP LOCKED`, sends the HTTP POST via the Rate-Limited TMS Gateway **with the stored `Idempotency-Key` header**, and records the result.
4. **Failure Recovery:**
   - `2xx`: mark `succeeded`, update `conversations.state = 'resolved'`, record rescue outcome.
   - `429`: pause gateway per `Retry-After`, reschedule `next_retry_at`.
   - `5xx` / timeout: retry with exponential backoff using the **EXACT same `Idempotency-Key`**. After 5 failures, reconcile via `GET /v1/shipments/{awb}` timeline; if not applied, mark `needs_ops` and alert the NDR desk.
   - `4xx` (non-429, e.g., rejected date/pincode): do NOT blind-retry; mark `needs_ops`, preserve error reason, and notify the desk.
5. **No Duplicate Courier Runs:** Even if an agent clicks a manual retry button or a container restarts mid-request, the combination of local `UNIQUE(idempotency_key)` + remote `Idempotency-Key` header guarantees zero duplicate bookings.

---

## 9. Human Takeover

Designed explicitly for Fatima's 40-person Gurugram NDR desk:

1. **Triggering Takeover:**
   - **Manual:** Any operator clicks **Take Over** on any conversation (AI active, reminded, or awaiting confirmation).
   - **Automatic:** Conversations escalate into the human queue on: `no_reply` after 1 reminder, customer explicitly requesting a human, TMS write-back exhaustion / `4xx` rejection, unserviceable pincode conflict, or repeated low-confidence intent turns.
2. **Race-Condition Prevention:**
   - Clicking **Take Over** atomically increments `conversations.version` and sets `control_mode = 'human'`, `assigned_agent_id = operator.id`.
   - Before the AI dispatches *any* outbound message (or reminder!), it re-reads `control_mode` and `version`; if changed, the AI message is aborted and logged (`policy_block: superseded_by_human`).
3. **Operator Capabilities During Takeover:**
   - Reply directly in the customer's language (optional non-PII AI-suggested reply draft available for convenience, never auto-sent).
   - Execute validated TMS actions manually (Re-attempt, Update Address with live pincode check, Prepaid Link, RTO, Opt-out) via the exact same idempotent outbox.
   - Toggle **Reveal PII** (role-restricted + audited in `audit_events`).
4. **Release to AI:** Operator can click **Release to AI** to resume automated handling from the current state (never resets `is_opted_out` or `reminder_count`).

---

## 10. Security and PII Protection

Legal requirement (`client_brief.md`, `kickoff_transcript.md`): **No customer phone numbers or addresses in third-party AI logs.**

### Layered Defense
1. **Encryption at Rest:** `customer_phone_enc`, `address_line1_enc`, and `pending_address_enc` are encrypted using AES-256-GCM (application-level envelope encryption via env key) inside PostgreSQL. Plaintext phone numbers are never used as join keys (`phone_hash = HMAC-SHA256(key, phone)` is used instead).
2. **Pre-LLM Redaction Pipeline (Hard Boundary):**
   - Before constructing *any* prompt sent to an external LLM API, DELLIQ passes text through a deterministic sanitizer:
     - Indian mobile numbers (10 digits, optional `+91` / spaces / dashes) â†’ `<PHONE>`
     - Email addresses â†’ `<EMAIL>`
     - 5â€“6 digit pincodes in address messages â†’ `<PINCODE>` (parsed locally into state!)
     - Free-form street/house/apartment/landmark segments â†’ `<ADDR_SEGMENT>` (parsed locally for TMS write-back!)
   - **Unit-tested guarantee:** Automated tests assert zero phone numbers and zero raw addresses ever appear in outbound LLM request payloads.
3. **Zero PII in Application / AI Logs:** Structured JSON logging runs through a log-redactor middleware stripping `phone`, `line1`, `address`, `landmark`, `Authorization`, and `TMS_API_KEY`.
4. **UI Masking & Audited Reveal:** Ops list views show masked phone (`******1521`) and city/pincode only. Revealing full phone or address requires an authenticated role and writes an immutable `pii_reveal` event to `audit_events`.
5. **Secrets Management:** `TMS_API_KEY`, `LLM_API_KEY`, `PII_ENCRYPTION_KEY`, and `DATABASE_URL` live strictly in `.env` (gitignored) / deployment secrets â€” never committed to git or exposed to the frontend bundle.
6. **API & Access Security:** JWT/session authentication for desk operators with RBAC (`ops_agent`, `ops_lead`, `admin`), CORS restricted to frontend origin, CSRF protection, and webhook signature/shared-secret verification.

---

## 11. Deployment & Incremental Build Approach

### Core Stack Only (No Unapproved Extra Infrastructure)
The base stack is strictly **FastAPI + PostgreSQL 16 + Next.js**. We do **not** introduce Redis, Celery, Kafka, RabbitMQ, or vector databases upfront. If scaling requirements later justify any extra component (for example, Redis for multi-replica rate-limit token sharing), it will be explained with trade-offs and approved before being added.

### Incremental Build Roadmap
1. **Increment 1 â€” Backend Core, DB & PII Layer:** FastAPI skeleton, PostgreSQL schema + Alembic migrations, AES-256-GCM PII encryption & redactor, HMAC opt-out registry, config with `LLM_PROVIDER=mock`.
2. **Increment 2 â€” Rate-Limited TMS Gateway & Outbox:** Exact TMS sandbox client (`https://d2fx6o52qv8n2b.cloudfront.net`), â‰¤25 rpm token bucket, `429`/`5xx` retry handling, `GET /v1/ndr` paginated poller, `POST /api/webhooks/tms` (`ndr.created`), pincode lookup, and transactional outbox worker with `Idempotency-Key`.
3. **Increment 3 â€” Policy Engine, Mock Multilingual Agent & Mandatory Eval Hooks:** Deterministic guardrails (`STOP`, no-promise, IST no-Sunday, confirmation gate, pincode rejection), `MockLLMProvider` (EN/HI/Hinglish/TA), **exact eval hooks** (`POST /api/eval/conversations` and `POST /api/eval/conversations/{id}/messages`), and `evals/run_eval.py` against all 300 `sample_conversations.jsonl` cases.
4. **Increment 4 â€” Next.js Ops Console & Simulator:** Dashboard (rescue rate, RTO, INR/rescue vs INR 10 target, TMS health), unified multilingual inbox with Human Takeover/Release, Customer Chat Simulator, and Eval Report UI.
5. **Increment 5 â€” Optional Real LLM Adapter & Verification:** Plug in a real `LLM_PROVIDER` adapter (e.g., Gemini/OpenAI) via env vars, compare eval accuracy & INR cost vs `mock`, and finalize Docker Compose verification.

### Local / Pilot Demo Setup (`docker-compose`)
1. **`db`:** PostgreSQL 16 (UTF-8 locale, persistent volume, automatic Alembic migrations on boot).
2. **`api`:** FastAPI backend serving REST API, mandatory `/api/eval/...` hooks, SSE live updates, and webhook endpoint.
3. **`worker`:** Separate container running the same Python codebase in worker mode (`poll` + `outbox` + `reminder` loops) so background jobs never block interactive chat latency.
4. **`web`:** Next.js production build serving the Ops Command Center, Inbox, Simulator, and Eval UI.

### Production / Cloud Deployment Path
- **Backend + Worker:** Containerized (single worker replica initially so the in-memory TMS token bucket stays exact; ask approval before adding Redis for multi-replica scaling).
- **Database:** Managed PostgreSQL with automated backups and encryption at rest.
- **Frontend:** Vercel or containerized Node deployment behind HTTPS.
- **Webhook Exposure:** Public HTTPS endpoint (`/api/webhooks/tms`) registered once via `POST /v1/webhooks` (polling runs continuously regardless).
- **Observability:** Health endpoint (`/healthz`), TMS gateway metrics (tokens, `429` count, `5xx` count, poll lag, outbox backlog), and PII-free structured JSON logs.
- **Cost Discipline:** Zero API cost on `LLM_PROVIDER=mock`; when switching to a real LLM adapter, deterministic fast-paths for `STOP`, pure confirmations, and pincode checks keep estimated **AI cost well under INR 1â€“2 per conversation** (ample headroom under Finance's **INR 10 per rescued shipment** target).
