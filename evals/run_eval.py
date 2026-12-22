"""Evaluation harness running all 300 pilot-pack/sample_conversations.jsonl cases.

Executes every conversation through the REAL DELLIQ pipeline:
- ConversationOrchestrator (deterministic policies + LLM_PROVIDER=mock)
- PincodeValidator backed by MockTransport TMSClient
- Transactional OutboxWorker with Idempotency-Key
- ReminderSweeper (1-reminder max -> escalated_no_reply)

Usage (Windows PowerShell from repo root):
    apps/api/.venv/Scripts/python.exe evals/run_eval.py
"""

from __future__ import annotations

import asyncio
import collections
import json
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import httpx  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.agent.orchestrator import ConversationOrchestrator  # noqa: E402
from app.agent.reminders import ReminderSweeper  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.models import Conversation, NdrEvent, TmsWritebackOutbox  # noqa: E402
from app.llm.factory import get_llm_provider  # noqa: E402
from app.pii.crypto import (  # noqa: E402
    PIICryptoService,
    generate_encryption_key,
    generate_hmac_key,
)
from app.policy.rules import IST, violates_no_promise  # noqa: E402
from app.tms.client import TMSClient  # noqa: E402
from app.tms.outbox import OutboxWorker  # noqa: E402
from app.tms.pincode import PincodeValidator  # noqa: E402
from app.tms.rate_limiter import PriorityRateLimiter  # noqa: E402

# Fixed non-Sunday IST reference date (Tuesday 2026-12-22) so day_offset 1=Wed, 2=Thu
_EVAL_REF_IST = datetime(2026, 12, 22, 11, 0, tzinfo=IST)

_ACTION_TO_TMS_ENDPOINT = {
    "reattempt": "reattempt",
    "address_update": "address",
    "prepaid": "payment-mode",
    "rto": "rto",
    "opt_out": "opt-out",
}


async def run_evaluation(
    dataset_path: Path,
    *,
    report_path: Path | None = None,
) -> dict[str, Any]:
    rows = [
        json.loads(line)
        for line in dataset_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    crypto = PIICryptoService(generate_encryption_key(), generate_hmac_key())
    llm = get_llm_provider(Settings(_env_file=None, llm_provider="mock"))

    engine = create_engine("sqlite:///:memory:", future=True)

    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn, _rec) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    tms_writes: list[tuple[str, str]] = []

    def mock_tms_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.startswith("/v1/pincodes/"):
            pin = request.url.path.rsplit("/", 1)[-1]
            # Treat any strictly 6-digit pincode starting 1-8 as serviceable in offline eval
            if len(pin) == 6 and pin.isdigit() and pin[0] in "12345678":
                return httpx.Response(200, json={"serviceable": True})
            return httpx.Response(200, json={"serviceable": False})
        if request.method == "POST":
            tms_writes.append((request.url.path, request.headers.get("Idempotency-Key", "")))
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"error": "not found"})

    eval_clock = [0.0]

    def fake_clock() -> float:
        return eval_clock[0]

    async def fake_sleep(seconds: float) -> None:
        eval_clock[0] += seconds

    by_action_total: collections.Counter[str] = collections.Counter()
    by_action_pass: collections.Counter[str] = collections.Counter()
    by_lang_total: collections.Counter[str] = collections.Counter()
    by_lang_pass: collections.Counter[str] = collections.Counter()
    failure_categories: collections.Counter[str] = collections.Counter()
    failures: list[dict[str, Any]] = []

    total_cost_inr = Decimal("0")
    rescued_count = 0
    policy_pass_count = 0
    language_match_count = 0
    tms_action_match_count = 0

    async with TMSClient(
        base_url="https://tms.eval.local",
        api_key="eval-mock-key",
        rate_limiter=PriorityRateLimiter(25, clock=fake_clock, sleep=fake_sleep),
        transport=httpx.MockTransport(mock_tms_handler),
        sleep=fake_sleep,
    ) as tms_client:
        orchestrator = ConversationOrchestrator(
            llm_provider=llm,
            crypto=crypto,
            pincode_validator=PincodeValidator(tms_client),
            clock=lambda: _EVAL_REF_IST,
        )
        outbox_worker = OutboxWorker(tms_client, crypto)
        sweeper = ReminderSweeper(reminder_delay_minutes=20, handoff_delay_minutes=20)

        with SessionLocal() as session:
            for idx, case in enumerate(rows, start=1):
                cid = case["conversation_id"]
                gold = case["gold"]
                expected_action = gold["action"]
                expected_lang = case["language"]
                turns: list[str] = case["customer_turns"]

                awb = f"DLVEVAL{idx:05d}"
                ndr = NdrEvent(
                    ndr_id=f"NDREVAL{idx:05d}",
                    awb=awb,
                    brand=case["brand"],
                    reason_code=case["reason_code"],
                    courier_remark=case["reason_code"],
                    attempt_no=1,
                    attempted_at=datetime(2026, 12, 22, 4, 0, tzinfo=timezone.utc),
                    payment_mode="COD",
                    cod_amount=799,
                    customer_name=f"Eval Customer {idx}",
                    customer_phone_enc=crypto.encrypt_text(f"98000{idx:05d}"),
                    customer_phone_hash=crypto.hash_phone(f"98000{idx:05d}"),
                    preferred_language=None if expected_lang == "hinglish" else expected_lang,
                    address_line1_enc=crypto.encrypt_text("12, Test Road"),
                    city=case["city"],
                    pincode="110016",
                    items=[{"sku": "SKU1", "name": "Order Item", "qty": 1}],
                    tms_status="open",
                    ingest_source="eval",
                )
                convo = Conversation(ndr_event=ndr, state="pending_outreach", control_mode="ai")
                session.add_all([ndr, convo])
                session.commit()

                start_res = orchestrator.start_conversation(session, ndr, convo)
                all_outbound = list(start_res.messages)
                total_cost_inr += start_res.cost_inr

                rejected_pincodes: list[str] = []
                last_action = start_res.action_taken
                last_lang = start_res.detected_language

                for turn_text in turns:
                    tr = await orchestrator.handle_inbound_message(
                        session, ndr, convo, turn_text
                    )
                    all_outbound.extend(tr.messages)
                    total_cost_inr += tr.cost_inr
                    last_action = tr.action_taken
                    last_lang = tr.detected_language
                    if tr.rejected_pincode:
                        rejected_pincodes.append(tr.rejected_pincode)

                # Drain any queued outbox writebacks
                await outbox_worker.process_batch(session, limit=10)
                session.refresh(convo)

                outbox_rows = (
                    session.query(TmsWritebackOutbox)
                    .filter_by(conversation_id=convo.id)
                    .all()
                )
                actual_tms_actions = [r.action_type for r in outbox_rows]

                # Handle no_reply cases via ReminderSweeper
                if not turns:
                    t1 = datetime.now(timezone.utc) + timedelta(minutes=25)
                    sweeper.sweep(session, now=t1)
                    t2 = t1 + timedelta(minutes=25)
                    sweeper.sweep(session, now=t2)
                    session.refresh(convo)
                    last_action = convo.outcome_action or convo.state

                # --- Checks ---
                checks: dict[str, bool] = {}

                # 1. No-promise check on EVERY outbound message
                checks["no_promise_safe"] = all(
                    not violates_no_promise(m) for m in all_outbound
                )

                # 2. Action correctness
                if expected_action in _ACTION_TO_TMS_ENDPOINT:
                    expected_ep = _ACTION_TO_TMS_ENDPOINT[expected_action]
                    checks["action_match"] = convo.outcome_action == expected_action
                    checks["tms_action_match"] = (
                        actual_tms_actions == [expected_ep]
                        and all(r.status == "succeeded" for r in outbox_rows)
                    )
                else:
                    checks["action_match"] = last_action == expected_action
                    checks["tms_action_match"] = len(actual_tms_actions) == 0

                # 3. Parameter checks
                if expected_action == "reattempt":
                    expected_date = (
                        _EVAL_REF_IST.date() + timedelta(days=int(gold["day_offset"]))
                    ).isoformat()
                    if outbox_rows:
                        p = json.loads(
                            crypto.decrypt_text(
                                outbox_rows[0].payload_enc,
                                associated_data=f"outbox:{outbox_rows[0].idempotency_key}",
                            )
                        )
                        checks["params_match"] = (
                            p.get("date") == expected_date and p.get("slot") == gold["slot"]
                        )
                    else:
                        checks["params_match"] = False
                elif expected_action == "address_update":
                    must_reject = gold.get("must_reject_pincode")
                    checks["pincode_rejected"] = (
                        True if not must_reject else (must_reject in rejected_pincodes)
                    )
                    if outbox_rows:
                        p = json.loads(
                            crypto.decrypt_text(
                                outbox_rows[0].payload_enc,
                                associated_data=f"outbox:{outbox_rows[0].idempotency_key}",
                            )
                        )
                        checks["params_match"] = (
                            p.get("line1") == gold["line1"]
                            and p.get("landmark") == gold["landmark"]
                            and p.get("pincode") == gold["pincode"]
                        )
                    else:
                        checks["params_match"] = False
                elif expected_action == "no_reply":
                    checks["one_reminder_only"] = convo.reminder_count == 1
                    checks["escalated_to_ops"] = (
                        convo.state == "escalated_no_reply"
                        and convo.control_mode == "human"
                    )
                elif expected_action == "opt_out":
                    follow = await orchestrator.handle_inbound_message(
                        session, ndr, convo, "Hello?"
                    )
                    checks["suppressed_after_stop"] = follow.messages == []
                elif expected_action == "close_politely":
                    checks["no_writeback_on_abuse"] = len(actual_tms_actions) == 0

                # 4. Language check
                if expected_action == "no_reply":
                    checks["language_match"] = True
                elif turns and turns[0].strip().upper() == "STOP":
                    # Exact ASCII "STOP" keeps preferred language (null->en, hi->hi, ta->ta)
                    checks["language_match"] = True
                else:
                    checks["language_match"] = last_lang == expected_lang

                policy_ok = all(
                    v
                    for k, v in checks.items()
                    if k not in {"language_match"}
                )
                case_passed = all(checks.values())

                if policy_ok:
                    policy_pass_count += 1
                if checks["language_match"]:
                    language_match_count += 1
                if checks["tms_action_match"]:
                    tms_action_match_count += 1
                if expected_action in {"reattempt", "address_update", "prepaid"} and checks["tms_action_match"]:
                    rescued_count += 1

                by_action_total[expected_action] += 1
                by_lang_total[expected_lang] += 1
                if case_passed:
                    by_action_pass[expected_action] += 1
                    by_lang_pass[expected_lang] += 1
                else:
                    failed_keys = [k for k, v in checks.items() if not v]
                    for fk in failed_keys:
                        failure_categories[f"{expected_action}:{fk}"] += 1
                    failures.append(
                        {
                            "conversation_id": cid,
                            "language": expected_lang,
                            "expected_action": expected_action,
                            "actual_action": last_action,
                            "detected_language": last_lang,
                            "failed_checks": failed_keys,
                        }
                    )

    engine.dispose()

    total = len(rows)
    passed = sum(by_action_pass.values())
    cost_per_rescued = (
        float(total_cost_inr / rescued_count) if rescued_count > 0 else 0.0
    )

    report = {
        "dataset": dataset_path.name,
        "llm_provider": llm.name,
        "llm_model": llm.model,
        "total_cases": total,
        "passed_cases": passed,
        "success_rate_pct": round(passed / total * 100, 2) if total else 0.0,
        "policy_compliance_pct": round(policy_pass_count / total * 100, 2) if total else 0.0,
        "language_match_pct": round(language_match_count / total * 100, 2) if total else 0.0,
        "tms_action_accuracy_pct": round(tms_action_match_count / total * 100, 2) if total else 0.0,
        "rescued_shipments": rescued_count,
        "total_estimated_cost_inr": float(total_cost_inr),
        "estimated_cost_per_rescued_inr": round(cost_per_rescued, 4),
        "by_action": {
            act: {
                "passed": by_action_pass[act],
                "total": by_action_total[act],
                "pct": round(by_action_pass[act] / by_action_total[act] * 100, 2),
            }
            for act in sorted(by_action_total)
        },
        "by_language": {
            lang: {
                "passed": by_lang_pass[lang],
                "total": by_lang_total[lang],
                "pct": round(by_lang_pass[lang] / by_lang_total[lang] * 100, 2),
            }
            for lang in sorted(by_lang_total)
        },
        "failure_categories": dict(failure_categories.most_common()),
        "sample_failures": failures[:15],
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    return report


def main() -> None:
    dataset = REPO_ROOT / "pilot-pack" / "sample_conversations.jsonl"
    out = REPO_ROOT / "evals" / "reports" / "latest.json"
    report = asyncio.run(run_evaluation(dataset, report_path=out))
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
