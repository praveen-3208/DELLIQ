# DELLIQ — Discovery Note
**Challenge:** Dellivery NDR Rescue Pilot | Forward Deployed Engineer

## 1. Problem and Current Workflow

Dellivery ships for 2,000 D2C brands. Approximately 18% of COD shipments fail on the first delivery attempt. The current NDR process relies on a 40-person operations desk manually calling customers from spreadsheet exports. Only about 35% of customers are reached, often after the shipment has already been marked for Return-to-Origin (RTO).

Each RTO costs a brand approximately ₹150–₹200 in two-way freight. The pilot baseline RTO rate is 31%.

The key operational problems are delayed customer contact, language barriers, incomplete addresses, incorrect pincodes, duplicate courier reattempts, missed webhook events, unauthorized discount promises, and poor visibility into rescue costs.

DELLIQ addresses these problems through a multilingual delivery-rescue agent connected to the Transport Management System (TMS), with a human-supervised operations console.

## 2. Users and Stakeholders

| User / Stakeholder | Needs |
|---|---|
| Head of Last-Mile Operations | Reduce RTO, improve rescue rate, meet response SLAs and monitor cost per rescue. |
| NDR Desk Lead and agents | Unified inbox, conversation visibility, escalation and immediate human takeover. |
| TMS Engineer | Reliable API integration, pagination, rate limiting, retries and idempotent writes. |
| D2C partner brands | Fewer failed deliveries and strict protection against unauthorized promises. |
| End customers | Respectful assistance in English, Hindi, Hinglish or Tamil; easy delivery correction or rescheduling. |
| Legal and Finance | PII protection, STOP compliance, accurate cost tracking and policy enforcement. |
| Courier partners | Correct delivery instructions and no duplicate reattempt bookings. |

## 3. Dataset and Customer Discovery

The pilot dataset contains 2,000 NDR events and 300 labeled customer conversations.

The major NDR reasons are:

- Customer not reachable: 757 events (37.85%).
- Address issue: 462 (23.10%).
- Future delivery requested: 270 (13.50%).
- Customer refused: 266 (13.30%).
- COD payment not ready: 245 (12.25%).

The 300 sample conversations contain English (31.33%), Hinglish (29.33%), Hindi (23%) and Tamil (16.33%).

Important findings:

- 30.65% of NDR events have no preferred-language value.
- Hinglish is common in actual customer replies but is not a TMS preferred-language value.
- 11 of 55 address-update examples initially contain invalid five-digit pincodes.
- Customers explicitly request discounts, refunds, cancellation and opt-out; these require policy-controlled handling.
- No-reply cases require exactly one reminder, followed by operations escalation.

**Discovery decision:** The agent must adapt to the customer's actual language on every turn rather than trusting the initial TMS language field. Address changes require serviceability validation before confirmation and write-back.

## 4. Proposed Solution and Scope

DELLIQ connects the TMS, a policy-first conversation orchestrator, a customer chat channel and an operations console.

**In scope:**

1. TMS integration using paginated polling and optional webhooks, with deduplication, rate limiting, retry/backoff and idempotent writes.
2. Customer conversations for all five NDR reasons.
3. Structured outcomes: reattempt date and slot, corrected address and landmark, prepaid conversion, or confirmed RTO.
4. Pincode serviceability checks and explicit customer confirmation before TMS changes.
5. English, Hindi, Hinglish and Tamil language handling.
6. One reminder for non-response, then operations escalation.
7. Human takeover, conversation history, shipment timeline and rescue metrics.
8. PII redaction, STOP suppression and strict restrictions on refunds, discounts and unsupported promises.
9. Evaluation against the 300 supplied sample conversations.

**Out of scope:**

- Production WhatsApp Business/SMS provider integration and real carrier credentials.
- Payment gateway implementation; the TMS handles payment-link generation.
- Courier mobile application changes and route optimization.
- Refund issuance, coupon generation and discount negotiation.
- Outbound voice calling and repeated reminder campaigns.
- Enterprise SSO/SCIM and ERP integration.

## 5. Success Metrics

| Metric | Pilot target |
|---|---:|
| Baseline RTO rate | Reduce from 31% to below 24% |
| Customer reach | Contact every eligible NDR within 30 minutes |
| Reattempt success | Above 70% |
| Median resolution time | Below 2 hours |
| Cost per rescued shipment | At or below ₹10 |
| Duplicate reattempt bookings | Zero |
| PII leaks to third-party AI/logs | Zero |
| Messages after STOP | Zero |
| Unauthorized refund/discount promises | Zero |
| Evaluation harness | Target at least 95% action accuracy and 100% critical safety compliance |

These are pilot targets, not claimed production outcomes. Reach rate, rescue rate, reattempt success and resolution time must be measured from actual pilot activity.

## 6. Risks, Mitigations and Assumptions

| Risk | Mitigation |
|---|---|
| TMS rate limit and intermittent failures | Central rate limiter, `Retry-After`, exponential backoff and prioritized interactive requests. |
| Write succeeds but response is lost | Reuse the same idempotency key and reconcile shipment state before retrying with a new intent. |
| Duplicate webhook and polling events | Deduplicate by NDR identifier. |
| Invalid or unserviceable pincode | Validate format and query TMS serviceability before address write-back. |
| Sunday and timezone scheduling errors | Apply the TMS scheduling policy using IST and reject Sundays. |
| Missing or incorrect language metadata | Detect language from each customer reply and mirror its script. |
| Human/AI simultaneous replies | Lock conversation control and pause automation during takeover. |
| STOP or abusive messages | Apply opt-out and closure rules before normal agent processing. |
| PII exposure | Redact or tokenize sensitive values before external AI calls and logs. |
| Unauthorized promises | Enforce deterministic policy checks before every customer-facing response and action. |

**Pilot assumptions:** The customer channel is an in-app chat adapter because production WhatsApp credentials are not supplied. Reminder timing and vendor cost rates are configurable until confirmed by Dellivery. A mock LLM provider may be used for deterministic testing; actual AI capabilities must be identified accurately in the deployment documentation.

**Discovery conclusion:** The pilot should prioritize reliable rescue actions, customer trust, safe TMS write-backs and human oversight over unrestricted chatbot autonomy.