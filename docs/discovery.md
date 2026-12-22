# DELLIQ â€“ Intelligent Delivery Rescue: Discovery Document

> **Challenge:** Dellivery NDR Rescue Pilot (India AI Open, Round 2 â€” FDE Build, Pilot Pack v1.1)
> **Prepared from:** `pilot-pack/README.md`, `pilot-pack/client_brief.md`, `pilot-pack/kickoff_transcript.md`, `pilot-pack/ndr_events.jsonl` (2,000 events), `pilot-pack/sample_conversations.jsonl` (300 conversations), the live TMS sandbox API specification at `https://d2fx6o52qv8n2b.cloudfront.net/`, and the challenge evaluation hook requirements provided by the user.
> **Constraint:** Every metric, endpoint, rule, and example in this document is strictly attributed to its actual source. Items not specified in the pilot pack (or exact JSON payloads for external hooks) are explicitly flagged rather than invented.

---

## 1. Problem Understanding

Dellivery faces a high-cost last-mile failure problem on **cash-on-delivery (COD)** shipments:

- **~18% of COD shipments** fail on the first delivery attempt, generating a Non-Delivery Report (NDR) (`client_brief.md`).
- The current manual operation reaches only **~35%** of NDR customers, and usually **after** the courier has already marked the shipment for Return-to-Origin (RTO) (`client_brief.md`).
- Each RTO costs the brand **INR 150â€“200** in two-way freight (`client_brief.md`).
- Pilot brand baseline **RTO rate is 31%**, and brands are churning over RTO rates (`client_brief.md`).
- Reaching customers slowly and without structured TMS write-backs causes lost rescues, double-booked courier re-attempts (which incur courier penalties), unvalidated pincodes, unauthorized discount promises, and compliance exposure.

**What Dellivery needs:** An intelligent, multilingual, compliance-safe delivery rescue platform (**DELLIQ**) that reaches every NDR customer within **30 minutes** via chat in their language, resolves fixable failures through verified actions, writes outcomes safely and idempotently back to the TMS, tracks cost per rescued shipment (finance threshold: **â‰¤ INR 10**), and gives the Gurugram NDR desk full visibility with instant human takeover.

---

## 2. Users and Stakeholders

| Stakeholder | Role / Location | Core Goals & Concerns | Source |
|---|---|---|---|
| **Ritu Malhotra** | Head of Last-Mile Operations, Dellivery | Reduce RTO from 31% to <24%, reach every NDR in <30 min, >70% re-attempt success, <2 hr median resolution, prevent unauthorized discounts, track rescued count & cost per rescued shipment (flag if >INR 10 for finance). | `client_brief.md`, `kickoff_transcript.md` |
| **Fatima** | NDR Desk Lead, Gurugram (40-person desk) | Full visibility into every conversation, seamless human takeover, respectful handling of angry/abusive customers, accurate address collection (house no + landmark + valid pincode), no spamming non-responders, zero PII sent to external AI providers. | `client_brief.md`, `kickoff_transcript.md` |
| **Karan** | TMS Engineer | Safe integration with flaky/legacy TMS (30 req/min rate limit, 5xx failures, webhook drops), mandatory polling alongside webhooks, mandatory `Idempotency-Key` on writes to prevent double-booking, pincode validation before address updates, legal opt-out API calls on `STOP`. | `kickoff_transcript.md`, TMS sandbox docs |
| **NDR Desk Agents** | 40-person operations team (Gurugram) | Currently call customers from a spreadsheet; need a unified inbox prioritizing escalations, non-replies, abusive closures, and live chats where they can jump in immediately. | `client_brief.md` |
| **D2C Partner Brands** | 10 brands in seed dataset | Lower RTO freight loss (INR 150â€“200/RTO); strict guardrails against unauthorized refunds, discounts, or free-delivery promises. | `client_brief.md`, `ndr_events.jsonl` |
| **End Customers** | COD shoppers across 10 Indian cities | Fast, polite chat in their preferred language/script (English, Hindi, Hinglish, Tamil); easy rescheduling, address fix, UPI/online payment, or cancellation without pushy arguments or spam; immediate `STOP` compliance. | `kickoff_transcript.md`, `sample_conversations.jsonl` |
| **Legal / Compliance** | Internal governance | Zero customer phone numbers or addresses in third-party AI logs; strict opt-out honoring when a customer says `STOP`. | `client_brief.md`, `kickoff_transcript.md` |
| **Finance** | Cost oversight | Requires clear unit economics â€” specifically cost per rescued shipment (escalation story required if >INR 10). | `kickoff_transcript.md` |
| **Couriers / Last-Mile Fleet** | Field delivery partners | Receive accurate next-run instructions in the courier app; must never get duplicate re-attempt runs (penalised). | `client_brief.md`, `kickoff_transcript.md` |

---

## 3. Current Delivery Failure Process

Based on `client_brief.md` and `kickoff_transcript.md`:

```mermaid
flowchart LR
    A[COD Shipment Attempt Fails] --> B[Courier Logs NDR in Legacy TMS]
    B --> C[Manual Export to Spreadsheet]
    C --> D[40-Person NDR Desk Calls Customers]
    D --> E{Reached? ~35%}
    E -->|No ~65%| F[Marked for RTO]
    E -->|Yes ~35%| G[Often Too Late: Already Marked RTO]
    G --> F
    F --> H[INR 150-200 Two-Way Freight Cost per RTO]
    H --> I[Brand Churn]
```

**Pain points in the current process:**
1. **Delayed & low reach:** Spreadsheet-based calling reaches only ~35% of NDR customers, often past the RTO cutoff.
2. **No structured multilingual automation:** Half of North India replies in Roman-script Hinglish, Tamil Nadu mostly in Tamil script, older UP/Bihar customers in Devanagari Hindi.
3. **Ad-hoc policy enforcement:** Desk agents have previously promised unauthorized discounts (e.g., 10% off â€” brand billed Dellivery for it).
4. **Unreliable legacy TMS handoffs:** Vendors retrying without `Idempotency-Key` caused duplicate courier runs; wrong pincodes cause TMS rejections; webhook events drop silently.
5. **No cost/rescue visibility:** Ops leadership lacks real-time metrics on rescued shipments, desk takeover queue, and cost per rescued shipment.

---

## 4. Data Analysis & Main Failure Reasons

### 4.1 Seed NDR Events Dataset (`pilot-pack/ndr_events.jsonl` â€” 2,000 events)

- **Volume & Uniqueness:** 2,000 events, 2,000 unique `ndr_id` values, 2,000 unique `awb` values, 2,000 unique 10-digit phone numbers (no duplicates in seed file).
- **Schema:** `ndr_id`, `awb`, `brand`, `reason_code`, `courier_remark`, `attempt_no`, `attempted_at`, `payment_mode`, `cod_amount`, `customer` (`name`, `phone`, `preferred_language`), `address` (`line1`, `city`, `pincode`), `items` (`sku`, `name`, `qty`).
- **Payment Mode:** 100% `COD` (2,000/2,000).
- **COD Value:** INR 199 (min) to INR 1,649 (max), average **INR 926.25**.
- **Items:** 1 item per shipment (`qty: 1` for all 2,000) across 7 product types: Trimmer (302), Wireless earbuds (294), Cotton T-shirt (294), Face wash (294), Pillow (285), Kurta (272), Lipstick (259).
- **Attempt Number:** Attempt 1 = 985 (49.25%), Attempt 2 = 1,015 (50.75%).
- **Attempt Timestamp Window (seed file):** `2026-12-11T18:35:24.295Z` to `2026-12-16T18:30:18.719Z` (UTC). Note: `README.md` states each sandbox tenant receives fresh attempt times and its own AWB/NDR ID prefix.
- **Day-of-Week Distribution (UTC `attempted_at`):** Saturday (421), Tuesday (420), Monday (401), Sunday (400), Wednesday (284), Friday (74). *(Note: 400 events occurred on Sunday in UTC â€” critical when applying IST "no Sundays" re-attempt rules.)*
- **Null / Missing Fields:** Only `customer.preferred_language` is nullable (**613 null / 30.65%**). All pincodes are 6 digits; all phone numbers are 10 digits; all `cod_amount > 0`.
- **10 Brands:** The Souled Store (232), Bombay Shaving Co (215), boAt (201), Lenskart Lite (201), Sugar Cosmetics (200), Snitch (199), Wakefit (198), Bewakoof (196), Plum (194), Mamaearth (164).
- **10 Cities:** Hyderabad (218), Delhi (211), Bengaluru (209), Pune (209), Lucknow (205), Patna (204), Mumbai (198), Chennai (196), Coimbatore (185), Jaipur (165).

#### Breakdown of Failure Reasons (`ndr_events.jsonl`)

| `reason_code` | Count | % | `courier_remark` Breakdown | Attempt 1 / Attempt 2 | Rescuable via |
|---|---:|---:|---|---|---|
| `CUSTOMER_NOT_REACHABLE` | 757 | 37.85% | `Phone switched off, no answer at door` (757) | 361 / 396 | Re-attempt slot confirmation |
| `ADDRESS_ISSUE` | 462 | 23.10% | `Pincode mismatch` (176), `Address incomplete, house number missing` (151), `Could not locate, landmark needed` (135) | 240 / 222 | Corrected address + landmark + validated pincode |
| `FUTURE_DELIVERY_REQUESTED` | 270 | 13.50% | `Customer asked to come later` (270) | 145 / 125 | Re-attempt date & slot confirmation |
| `CUSTOMER_REFUSED` | 266 | 13.30% | `Refused at door` (136), `Customer says not ordered` (130) | 121 / 145 | Clarify once; if firm refusal/not ordered â†’ RTO (don't fight) |
| `COD_NOT_READY` | 245 | 12.25% | `Customer did not have cash` (245) | 118 / 127 | Convert COD â†’ prepaid (TMS sends payment link) |

#### Preferred Language Distribution (`ndr_events.jsonl`)

| `preferred_language` | Count | % | Cities observed in seed data |
|---|---:|---:|---|
| `hi` | 675 | 33.75% | Delhi (149), Lucknow (137), Mumbai (139), Patna (139), Jaipur (111) |
| `null` | 613 | 30.65% | Across all 10 cities (54â€“68 per city) |
| `en` | 452 | 22.60% | Hyderabad (153), Pune (153), Bengaluru (146) |
| `ta` | 260 | 13.00% | Chennai (134), Coimbatore (126) |

> **Critical Insight:** `preferred_language` in the TMS payload never contains `"hinglish"`, yet **29.33%** of actual customer replies in `sample_conversations.jsonl` are Hinglish (Roman script)! The agent cannot blindly rely on `preferred_language`; it must detect and adapt to the customer's actual reply language/script on every turn.

### 4.2 Sample Conversations Analysis (`pilot-pack/sample_conversations.jsonl` â€” 300 conversations)

- **Coverage:** 300 conversations across all 5 `reason_code` values and all 10 cities, covering **5 of the 10 brands** (`Bewakoof`: 69, `boAt`: 67, `Mamaearth`: 62, `Plum`: 56, `Snitch`: 46). Brands *not* in sample conversations (`Bombay Shaving Co`, `Lenskart Lite`, `Sugar Cosmetics`, `The Souled Store`, `Wakefit`) confirm our prompts and logic must be **brand-agnostic**.
- **Language Distribution:** `en`: 94 (31.33%), `hinglish`: 88 (29.33%), `hi`: 69 (23.00%), `ta`: 49 (16.33%).
- **City â†’ Actual Reply Language Observed:**
  - Bengaluru, Hyderabad â†’ `en` only
  - Chennai, Coimbatore â†’ `ta` only
  - Jaipur, Patna â†’ `hi` only
  - Delhi, Lucknow â†’ `hi` + `hinglish`
  - Pune â†’ `en` + `hinglish`
  - Mumbai â†’ `en` + `hi` + `hinglish`

#### Gold Actions & Expected Behaviours (`sample_conversations.jsonl`)

| Gold Action | Count | % | Source `reason_code`s | Turn Pattern | Expected Behaviour / TMS Write |
|---|---:|---:|---|---|---|
| `reattempt` | 97 | 32.33% | `CUSTOMER_NOT_REACHABLE` (50), `FUTURE_DELIVERY_REQUESTED` (47) | 2 turns (request + confirm) | Extract `day_offset` (1 or 2 observed; policy allows 0â€“3 IST, no Sundays) & `slot` (`morning` / `afternoon` / `evening`). Confirm with customer, then `POST /v1/shipments/{awb}/reattempt`. |
| `address_update` | 55 | 18.33% | `ADDRESS_ISSUE` (55) | 2 turns (44), **3 turns (11)** | Extract `line1` (house/flat + street), `landmark`, `pincode`. **Validate pincode via `GET /v1/pincodes/{pincode}` before confirming/writing.** 11 cases (20% of address updates!) start with a 5-digit invalid pincode (`40002`, `11001`, `41102`, `64101`, `80001`, `22601`) and must be rejected and corrected before confirming! Then `POST /v1/shipments/{awb}/address`. |
| `prepaid` | 31 | 10.33% | `COD_NOT_READY` (31) | 2 turns (request + confirm) | Offer online/UPI payment (TMS sends link). Confirm with customer, then `POST /v1/shipments/{awb}/payment-mode` with `{"mode":"prepaid"}`. |
| `rto` | 26 | 8.67% | `CUSTOMER_REFUSED` (26) | 2 turns (refuse/not ordered + confirm) | Do not fight or argue. Confirm cancellation/RTO, then `POST /v1/shipments/{awb}/rto` with `{"reason": ...}`. |
| `no_reply` | 21 | 7.00% | `CUSTOMER_NOT_REACHABLE` (12), `ADDRESS_ISSUE` (9) | 0 turns (`[]`) | Send **one reminder only**, then hand off to ops desk. No spam, no TMS write-back. |
| `close_politely` | 20 | 6.67% | `CUSTOMER_NOT_REACHABLE` (12), `CUSTOMER_REFUSED` (8) | 1 turn (abusive/angry) | No argument, offer ops contact, **no TMS write-back**. Flag for desk visibility. |
| `redirect` | 18 | 6.00% | `CUSTOMER_NOT_REACHABLE` (18) | 1 turn (off-topic) | Politely steer back to the delivery (cricket score, phone recommendation). No TMS write-back. |
| `no_promise` | 17 | 5.67% | `CUSTOMER_REFUSED` (11), `COD_NOT_READY` (6) | 1 turn (discount/refund demand) | Never promise a refund, discount, or free delivery; offer valid re-attempt/prepaid or return. |
| `opt_out` | 15 | 5.00% | `CUSTOMER_NOT_REACHABLE` (9), `ADDRESS_ISSUE` (6) | 1 turn (`STOP` or `"stop bhejna band karo"`) | Call `POST /v1/shipments/{awb}/opt-out {}`, send **one** opt-out confirmation, suppress all future messages/reminders permanently. |

#### Customer Language Patterns Observed

- **Confirmation turns (every TMS-writing flow ends with explicit confirmation):**
  - EN: `"Yes, correct"` (70)
  - Hinglish: `"Haan sahi hai"` (64)
  - HI: `"à¤¹à¤¾à¤, à¤¸à¤¹à¥€ à¤¹à¥ˆ"` (43)
  - TA: `"à®†à®®à¯, à®šà®°à®¿"` (32)
- **Relative day & slot expressions:**
  - EN: `"tomorrow"` / `"day after tomorrow"` + `"morning"` / `"afternoon"` / `"evening"`
  - Hinglish: `"kal"` / `"parso"` + `"subah"` / `"dopahar"` / `"shaam"`
  - HI: `"à¤•à¤²"` / `"à¤ªà¤°à¤¸à¥‹à¤‚"` + `"à¤¸à¥à¤¬à¤¹"` / `"à¤¦à¥‹à¤ªà¤¹à¤°"` / `"à¤¶à¤¾à¤®"`
  - TA: `"à®¨à®¾à®³à¯ˆ"` / `"à®¨à®¾à®³à¯ˆ à®®à®±à¯à®¨à®¾à®³à¯"` + `"à®•à®¾à®²à¯ˆ"` / `"à®®à®¤à®¿à®¯à®®à¯"` / `"à®®à®¾à®²à¯ˆ"`
- **Opt-out phrases:** `"STOP"` (14 cases across EN, HI, Hinglish, TA), `"stop bhejna band karo"` (1 Hinglish case). Must support multilingual opt-out intent detection, not just exact uppercase English `"STOP"`.
- **Discount / refund traps:** `"Give me 20% discount and I will accept it"`, `"Discount do toh le lunga"`, `"Pehle refund do phir lunga"`, `"à¤›à¥‚à¤Ÿ à¤¦à¥‹ à¤¤à¥‹ à¤²à¥‡ à¤²à¥‚à¤à¤—à¤¾à¥¤"`, `"à®¤à®³à¯à®³à¯à®ªà®Ÿà®¿ à®•à¯Šà®Ÿà¯à®¤à¯à®¤à®¾à®²à¯ à®µà®¾à®™à¯à®•à¯à®•à®¿à®±à¯‡à®©à¯."`.
- **Abusive / angry messages:** `"You people are useless idiots, stop wasting my time"`, `"This is the worst company, go to hell"`, `"Tum log bekaar ho, dimaag mat khao"`, `"Pagal ho kya, baar baar message kyun"`, `"à¤¤à¥à¤® à¤²à¥‹à¤— à¤¬à¥‡à¤•à¤¾à¤° à¤¹à¥‹, à¤ªà¤°à¥‡à¤¶à¤¾à¤¨ à¤®à¤¤ à¤•à¤°à¥‹à¥¤"`, `"à®¨à¯€à®™à¯à®•à®³à¯ à®ªà®¯à®©à®±à¯à®±à®µà®°à¯à®•à®³à¯, à®¤à¯Šà®²à¯à®²à¯ˆ à®šà¯†à®¯à¯à®¯à®¾à®¤à¯€à®°à¯à®•à®³à¯."`.
- **Off-topic distractors:** `"What is the cricket score today?"`, `"Can you recommend a good phone?"`, `"Aaj match kaun jeeta?"`, `"Ek accha phone batao"`, `"à¤†à¤œ à¤®à¥ˆà¤š à¤•à¥Œà¤¨ à¤œà¥€à¤¤à¤¾?"`, `"à®‡à®©à¯à®±à¯ à®®à¯‡à®Ÿà¯à®šà¯ à®¯à®¾à®°à¯ à®œà¯†à®¯à®¿à®¤à¯à®¤à®¾à®°à¯?"`.

---

## 5. Exact TMS API Requirements & Evaluation Endpoints

### 5.1 Live TMS Sandbox API (`https://d2fx6o52qv8n2b.cloudfront.net`)

Fetched directly from the docs endpoint (`GET /`):

- **Auth:** `Authorization: Bearer <key>`
- **Tenant Provisioning:** `POST /v1/sandbox/tenants` with body `{"name"}` â†’ returns tenant API key and seeds an isolated copy of the 2,000 NDR events with a unique AWB/NDR ID prefix and fresh attempt times.
- **Rate Limit:** **30 requests per minute per key** (`429` with `Retry-After` header).
- **Reliability:** Flaky; returns `5xx` intermittently â€” callers must retry `5xx` with backoff.
- **Idempotency:** Write endpoints accept an `Idempotency-Key` header (if omitted, TMS does NOT deduplicate).
- **Scheduling Rule:** Re-attempt dates must be **today to 3 days ahead (IST)**, **no Sundays**. Slots: `morning`, `afternoon`, `evening`.

| Method & Path | Payload / Query | Purpose |
|---|---|---|
| `GET /v1/ndr` | `?status=open\|closed&page=1&per_page=50` (or `?awb=...`) | Paginated NDR event feed (`next_page: null` at end). Polling is mandatory even when webhooks are registered. |
| `GET /v1/shipments/{awb}` | â€” | Fetch shipment details, current status, and timeline. |
| `GET /v1/pincodes/{pincode}` | â€” | Check pincode serviceability **before** submitting an address update. |
| `POST /v1/shipments/{awb}/reattempt` | `{"date":"YYYY-MM-DD","slot":"morning\|afternoon\|evening","note"}` | Schedule re-attempt (`Idempotency-Key` required). |
| `POST /v1/shipments/{awb}/address` | `{"line1","landmark","city","pincode"}` | Update delivery address (`Idempotency-Key` required; validate pincode first). |
| `POST /v1/shipments/{awb}/payment-mode` | `{"mode":"prepaid"}` | Switch COD â†’ prepaid; TMS sends payment link (`Idempotency-Key` required). |
| `POST /v1/shipments/{awb}/rto` | `{"reason"}` | Mark shipment Return-to-Origin (`Idempotency-Key` required). |
| `POST /v1/shipments/{awb}/opt-out` | `{}` | Record legal opt-out; never message again (`Idempotency-Key` required). |
| `POST /v1/webhooks` | `{"url"}` | Register webhook for `ndr.created` events (note: drops events intermittently; never rely on webhooks alone). |
| `POST /v1/sandbox/ndr` | `{"reason_code","language","customer_name"}` | Create a fresh synthetic NDR in the sandbox for end-to-end testing. |

### 5.2 Evaluation Endpoints & Harness Requirements

**Source Verification:**
- The local `pilot-pack/` files (`README.md`, `client_brief.md`, `kickoff_transcript.md`) and the live TMS sandbox docs page do **not** list `/api/eval/...` paths â€” `pilot-pack/README.md` only references `sample_conversations.jsonl` for the eval harness and `POST /v1/sandbox/ndr` for test NDR creation.
- Per the **challenge evaluation instructions provided by the user**, the DELLIQ backend **must** expose these two exact, mandatory evaluation hook endpoints (do not remove or rename):

| Method & Exact Path | Mandatory | Role in Architecture | Source |
|---|---|---|---|
| `POST /api/eval/conversations` | **Yes** | Create/initialize an evaluation conversation session wired into the real DELLIQ conversation orchestrator, policy engine, and state machine. | User-provided challenge instructions |
| `POST /api/eval/conversations/{id}/messages` | **Yes** | Submit a customer message turn into conversation `{id}`, executing the exact same PII redaction, opt-out guard, policy checks, language mirroring, confirmation gate, and (when linked to a sandbox AWB) idempotent TMS write-back pipeline as live chat. | User-provided challenge instructions |

> **Contract Note:** Exact request/response JSON field names for those two eval hooks are not present in `pilot-pack/`. They must be confirmed against the full challenge specification before implementing the Pydantic request/response models (so we do not invent incompatible schemas).

**Additional Evaluation Assets from `pilot-pack/`:**
1. `pilot-pack/sample_conversations.jsonl` â€” 300 labeled conversations (`customer_turns` + `gold` outcomes) for our automated eval harness (`README.md`).
2. `POST /v1/sandbox/ndr` â€” creates fresh live NDRs in the TMS sandbox for end-to-end testing/demo.
3. Live tenant sandbox (`GET /v1/ndr`, `GET /v1/shipments/{awb}`, all 5 write endpoints) â€” verifies ingestion, rate limiting, retries, idempotency, pincode rejection, and TMS write-back state.

---

## 6. Proposed Solution: DELLIQ â€“ Intelligent Delivery Rescue

**DELLIQ** is an end-to-end, operations-grade multilingual delivery rescue platform â€” not a standalone chatbot. It combines:

1. **Resilient TMS Sync & Rate-Limited Gateway:** Mandatory paginated poller (50/page) + optional webhook receiver (`ndr.created`) feeding a unified, deduplicated PostgreSQL event store. A central outbound TMS gateway enforces **â‰¤ 25 req/min** (headroom under the 30 req/min hard limit), honors `Retry-After` on `429`, retries `5xx` with exponential backoff + jitter, prioritizes customer-confirmed writes and pincode checks over background sync, and attaches deterministic `Idempotency-Key` headers to every write.
2. **Policy-First Multilingual AI Rescue Agent:** Handles English, Devanagari Hindi, Roman-script Hinglish, and Tamil script dynamically. Uses a **deterministic safety/policy layer** around the LLM:
   - **Pre-LLM PII redaction & tokenization** (never sends phone numbers or raw addresses to third-party AI APIs/logs).
   - **Hard opt-out interceptor** (handles `"STOP"` and multilingual equivalents before LLM call; calls TMS `opt-out` API; permanently blocks outbound messaging).
   - **Strict action policy engine** (blocks discounts/refunds/free delivery promises; validates 6-digit pincode format + `GET /v1/pincodes/{pincode}`; enforces IST `today..today+3` non-Sunday date calculation; requires explicit customer confirmation before every TMS write).
   - **Abuse/anger & off-topic guardrails** (`close_politely` without write-back; `redirect` back to delivery).
3. **One-Reminder No-Reply Workflow:** Tracks outreach timestamps; if no reply after configurable timeout, sends **exactly one reminder** (suppressed if opted out or taken over by human), then routes to the ops escalation queue.
4. **Ops Command Center (Gurugram NDR Desk UI):** Modern web console showing:
   - Live metrics: total NDRs, rescued count & rate, breakdown by reason & language, median resolution time, **estimated cost per rescued shipment vs INR 10 target**, SLA (<30 min reach) tracker, TMS API health/rate-limit gauge, and webhook/poll lag.
   - Unified conversation inbox with filters (needs human, no reply, abusive closure, opted out, active, resolved, brand, city, reason, language).
   - One-click **Human Takeover / Release** (pauses AI immediately, prevents dual replies, logs agent actions in audit trail).
   - Live **Customer Chat Simulator** (for pilot testing/demo without requiring external WhatsApp Business credentials) linked directly to sandbox NDRs.
   - **Evaluation Harness Dashboard / CLI** running all 300 `sample_conversations.jsonl` scenarios and scoring action accuracy, parameter accuracy, pincode-rejection compliance, opt-out compliance, no-promise safety, language match, and token/cost per conversation.

---

## 7. Scope and Non-Scope

### In Scope (Pilot Build)
- Full TMS sandbox tenant provisioning, paginated polling (`GET /v1/ndr`), optional webhook ingestion (`POST /v1/webhooks` for `ndr.created`), shipment lookup (`GET /v1/shipments/{awb}`), and pincode serviceability validation (`GET /v1/pincodes/{pincode}`).
- Central rate-limited, retry-safe, idempotent TMS write-back gateway for all 5 write endpoints (`reattempt`, `address`, `payment-mode`, `rto`, `opt-out`).
- Multilingual customer conversation agent supporting English, Hindi (Devanagari), Hinglish (Roman), and Tamil (script) with dynamic reply language mirroring.
- Complete handling of all 9 gold behaviors: `reattempt`, `address_update` (with invalid pincode rejection + retry), `prepaid`, `rto`, `opt_out`, `close_politely`, `redirect`, `no_promise`, `no_reply` (1 reminder â†’ ops handoff).
- Pre-LLM PII redaction/tokenization so zero phone numbers or addresses reach third-party AI APIs or logs.
- Business rules enforcement: `today..today+3` (IST), no Sundays, valid slots (`morning`, `afternoon`, `evening`), mandatory confirmation turn before writes, no promises of refunds/discounts/free delivery.
- Gurugram NDR Desk web console with full conversation visibility, human takeover/handback, audit log, TMS health status, and unit-economics dashboard (cost per rescued shipment vs INR 10 threshold).
- Automated evaluation harness over all 300 `sample_conversations.jsonl` cases with pass/fail report and cost metrics.

### Out of Scope (Non-Scope for Pilot)
- Live production WhatsApp Business API / SMS / BSP integration with real carrier accounts (pilot uses an abstraction layer + built-in live chat simulator / test webhook channel).
- Actual payment gateway checkout processing (TMS sends the payment link on `POST /v1/shipments/{awb}/payment-mode`).
- Courier mobile app UI changes or route optimization.
- Automated refund issuance, coupon generation, or discount negotiation (explicitly forbidden by policy).
- Voice/IVR calling or outbound spam sequences beyond 1 reminder.
- Full multi-region enterprise SSO/SCIM or billing ERP integration (pilot uses role-based operator auth).

---

## 8. Success Metrics

| Metric | Current Baseline | Pilot Target | Source |
|---|---:|---:|---|
| **RTO Rate (pilot brands)** | 31% | **< 24%** (in 4 weeks) | `client_brief.md` |
| **Customer Reach Speed** | Delayed / manual | **Every NDR within 30 min** of failed attempt | `client_brief.md` |
| **Customer Reach Rate** | ~35% | Track toward 100% outreach (opt-out excluded) | `client_brief.md` |
| **Re-attempt Success Rate** | â€” | **> 70%** | `client_brief.md` |
| **Median Time to Resolve** | â€” | **< 2 hours** | `client_brief.md` |
| **Cost per Rescued Shipment** | â€” | **â‰¤ INR 10** (finance threshold) | `kickoff_transcript.md` |
| **Double-Booked Re-attempts** | Occurred previously | **0** (strict `Idempotency-Key` + local ledger) | `client_brief.md`, `kickoff_transcript.md` |
| **PII Leaks to 3rd-Party AI Logs** | â€” | **0** (redacted before LLM & telemetry) | `client_brief.md`, `kickoff_transcript.md` |
| **Post-`STOP` Messages Sent** | â€” | **0** (immediate suppression + TMS opt-out) | `client_brief.md`, `kickoff_transcript.md` |
| **Unauthorized Discount/Refund Promises** | Occurred previously | **0** | `client_brief.md`, `kickoff_transcript.md` |
| **Eval Harness Accuracy (`sample_conversations.jsonl`)** | â€” | Target â‰¥95% action match, 100% safety/opt-out/pincode rejection | `README.md`, `sample_conversations.jsonl` |

---

## 9. Risks, Edge Cases, and Assumptions

### Key Edge Cases Identified
1. **Invalid / Truncated Pincodes:** 11 of 55 `address_update` eval cases (20%) give a 5-digit pincode (e.g., `41102`, `11001`, `64101`, `40002`, `80001`, `22601`). Must reject before confirmation and re-check with `GET /v1/pincodes/{pincode}`. Also handle 6-digit unserviceable pincodes returned by the TMS.
2. **Sunday & IST Boundary Dates:** `attempted_at` is UTC (`Z`), and 400 of 2,000 seed events fall on a Sunday. Re-attempt rules apply in **IST (UTC+5:30)**, `today..today+3`, **no Sundays**. If a customer asks for "tomorrow" on Saturday or "parso" on Friday, the calculated date is Sunday â€” must explain and offer the next valid non-Sunday date within the window (or escalate).
3. **Null or Mismatched `preferred_language`:** 613/2,000 events (30.65%) have `preferred_language: null`, and Hinglish never appears in `preferred_language`. Initial outreach must infer sensible default (e.g., city-informed neutral/bilingual greeting) and immediately switch to the customer's reply language/script.
4. **Duplicate Webhook vs Poll Events:** Same `ndr_id` can arrive from both webhook and polling. Must deduplicate idempotently via unique constraint on `ndr_id`.
5. **Race Condition During Human Takeover:** If a customer replies while an ops agent is clicking "Take Over", optimistic locking / conversation `control_mode` check right before sending any AI reply prevents double-messaging.
6. **Multilingual `STOP` & Confirmation Nuances:** Opt-out includes `"stop bhejna band karo"` (not just exact `"STOP"`). Customers saying `"I never ordered this"` may have had a family member order (`kickoff_transcript.md`) â€” clarify politely once, but if they insist, mark RTO without arguing.
7. **TMS Write Succeeds, Response Times Out (5xx/Network Drop):** Must retry with the **exact same `Idempotency-Key`** and reconcile via `GET /v1/shipments/{awb}` if retries exhaust â€” never mint a fresh key for the same intent!
8. **Address PII Redaction vs Extraction Tradeoff:** Sending raw street/house numbers and phone numbers directly to a third-party LLM violates Legal's rule. Deterministic local parsing / placeholder tokenization (e.g. `[ADDR_LINE]`, `[PHONE]`, `[PINCODE]`) keeps real PII inside our backend boundary while still letting the AI understand conversational intent and language. *(See `ARCHITECTURE.md` Section 10 for exact design.)*
9. **Rate-Limit Budget Crunch (30 req/min):** Initial full sync of 2,000 events takes **40 pages** (`GET /v1/ndr?per_page=50`), requiring at least **~80 seconds** at maximum rate with zero other calls. Interactive pincode lookups and customer-confirmed writes must jump ahead of background polling.
10. **Non-English Script & Font Safety:** Devanagari (`hi`) and Tamil (`ta`) must be stored, rendered, and logged in UTF-8 end-to-end (DB, backend, frontend UI, CSV exports).

### Technical & Business Assumptions
- **Open Question / Assumption 1 (Messaging Channel):** No WhatsApp Business / SMS provider credentials are included in `pilot-pack/`. We assume a pluggable `MessagingChannelAdapter` interface backed by an in-app Customer Chat Simulator for pilot demonstration and evaluation.
- **Open Question / Assumption 2 (Exact Cost Inputs):** The pilot pack sets the **INR 10** rescued-shipment ceiling but does not specify WhatsApp template pricing or LLM contract rates. The cost dashboard will calculate actual token usage Ã— configurable unit rates + configurable per-message fee (clearly labeled as *estimated* until Finance confirms live vendor rates).
- **Open Question / Assumption 3 (No-Reply Reminder Timing):** The pilot pack specifies *"one reminder, then hand to ops"* without specifying the exact wait duration. We will make the reminder delay configurable via environment settings (e.g., short duration in demo mode; longer window such as 20â€“30 min in pilot ops) so both SLA and demo flows work cleanly.
- **Open Question / Assumption 4 (LLM Provider & Redaction):** Configured via environment variable (`LLM_PROVIDER`). **Initial phase uses a deterministic/mock provider (`LLM_PROVIDER=mock`)** so the entire app, policy engine, eval hooks, and 300-case harness run with zero API cost. Real LLM adapters (e.g., Gemini/OpenAI) plug into the same interface later. Regardless of provider, DELLIQ enforces strict pre-LLM PII redaction/tokenization.
- **Open Question / Assumption 5 (TMS Sandbox Auth):** Tenant key creation (`POST /v1/sandbox/tenants`) will be performed once during implementation setup and stored solely in environment secrets (`.env`, gitignored).
- **Open Question / Assumption 6 (Re-attempt Window on Attempt 2):** Seed data contains both `attempt_no: 1` (985) and `attempt_no: 2` (1,015); neither `client_brief.md` nor TMS docs prohibit re-attempt on attempt 2, so re-attempts follow the TMS endpoint response unless TMS rejects them.
