#!/usr/bin/env python3
"""Isolated Stage 1 browser E2E test harness.

Spawns strictly disposable loopback processes:
  - Mock TMS HTTP server : 127.0.0.1:18200
  - FastAPI backend      : 127.0.0.1:18100 (fresh temp SQLite DB in %TEMP%)
  - Next.js web server   : 127.0.0.1:13010 (NEXT_PUBLIC_API_BASE_URL -> 18100)

NEVER touches existing Docker containers, volumes, host PostgreSQL 5432,
.env, .env.local, or any live external TMS/OpenAI endpoints.
"""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
API_DIR = REPO_ROOT / "apps" / "api"
WEB_DIR = REPO_ROOT / "apps" / "web"
VENV_PY = API_DIR / ".venv" / "Scripts" / "python.exe"

MOCK_TMS_PORT = 18200
API_PORT = 18100
WEB_PORT = 13010

MOCK_NDR = {
    "ndr_id": "NDR_E2E_SIM1",
    "awb": "AWB_E2E_SIM1",
    "brand": "Plum",
    "reason_code": "CUSTOMER_NOT_REACHABLE",
    "courier_remark": "Phone switched off",
    "attempt_no": 1,
    "attempted_at": "2026-12-22T10:00:00+00:00",
    "payment_mode": "COD",
    "cod_amount": 499,
    "customer": {
        "name": "Test Customer",
        "phone": "9000000001",
        "preferred_language": "en",
    },
    "address": {
        "line1": "10 Synthetic Street",
        "city": "Pune",
        "pincode": "411021",
    },
    "items": [{"sku": "SKU-1", "name": "Vitamin C Serum", "qty": 1}],
    "status": "open",
}


class _MockTMSHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, _format: str, *_args) -> None:
        return  # Keep output quiet

    def _send_json(self, status_code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        if parsed.path == "/v1/ndr":
            awb = (qs.get("awb") or [""])[0]
            if awb == MOCK_NDR["awb"] and (qs.get("status") or ["open"])[0] == "open":
                self._send_json(200, {"items": [MOCK_NDR], "next_page": None})
            else:
                self._send_json(200, {"items": [], "next_page": None})
            return
        if parsed.path.startswith("/v1/shipments/"):
            awb = parsed.path.rsplit("/", 1)[-1]
            if awb == MOCK_NDR["awb"]:
                self._send_json(200, {"awb": awb, "status": "ndr", "timeline": []})
            else:
                self._send_json(404, {"error": "not_found"})
            return
        if parsed.path.startswith("/v1/pincodes/"):
            pin = parsed.path.rsplit("/", 1)[-1]
            if pin == "411021":
                self._send_json(200, {"pincode": pin, "serviceable": True, "city": "Pune"})
            else:
                self._send_json(200, {"pincode": pin, "serviceable": False})
            return
        self._send_json(404, {"error": "unknown_route"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or "0")
        if length:
            _ = self.rfile.read(length)
        self._send_json(200, {"status": "ok"})


def _seed_temp_db(db_url: str, enc_key: str, hmac_key: str) -> dict[str, str]:
    seed_code = """
import json, os, uuid
from datetime import datetime, timezone
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.db.base import Base
from app.db.models import Conversation, Message, NdrEvent, OptOutRegistry, TmsWritebackOutbox
from app.pii.crypto import PIICryptoService
from app.tms.outbox import enqueue_writeback

engine = create_engine(os.environ['DATABASE_URL'], connect_args={'check_same_thread': False})
Base.metadata.create_all(engine)
Session = sessionmaker(bind=engine)
crypto = PIICryptoService(encryption_key_b64=os.environ['PII_ENCRYPTION_KEY'], hmac_key=os.environ['PII_HMAC_KEY'])
ids = {}

with Session() as db:
    # 1. Active AI-owned conversation (Takeover / Draft / Reply / Release flow)
    n1 = NdrEvent(
        ndr_id='NDR_E2E_AI', awb='AWB_E2E_AI', brand='Plum',
        reason_code='CUSTOMER_NOT_REACHABLE', courier_remark='No answer',
        attempt_no=1, attempted_at=datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc),
        payment_mode='COD', cod_amount=650, customer_name='Demo User A',
        customer_phone_enc=crypto.encrypt_text('9000000011'),
        customer_phone_hash=crypto.hash_phone('9000000011'),
        preferred_language='en',
        address_line1_enc=crypto.encrypt_text('11 Synthetic Road'),
        city='Pune', pincode='411021',
        items=[{'sku': 'S1', 'name': 'Face Wash', 'qty': 1}],
        tms_status='open', ingest_source='poll',
    )
    c1 = Conversation(
        ndr_event=n1, state='awaiting_reply', control_mode='ai',
        detected_language='en',
        first_contacted_at=datetime(2026, 12, 22, 9, 5, tzinfo=timezone.utc),
    )
    m1 = Message(
        conversation=c1, direction='outbound', sender_type='ai',
        body_utf8='Hi, we missed your delivery for AWB_E2E_AI. When should we reattempt?',
        body_redacted='Hi, we missed your delivery. When should we reattempt?',
        language='en',
    )

    # 2. Uncertain dispatch conversation (RBAC hiding + Resolve Uncertain modal)
    n2 = NdrEvent(
        ndr_id='NDR_E2E_UNC', awb='AWB_E2E_UNC', brand='Dot & Key',
        reason_code='ADDRESS_INCOMPLETE', courier_remark='Landmark missing',
        attempt_no=2, attempted_at=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
        payment_mode='COD', cod_amount=899, customer_name='Demo User B',
        customer_phone_enc=crypto.encrypt_text('9000000022'),
        customer_phone_hash=crypto.hash_phone('9000000022'),
        preferred_language='en',
        address_line1_enc=crypto.encrypt_text('22 Synthetic Avenue'),
        city='Mumbai', pincode='400001',
        items=[{'sku': 'S2', 'name': 'Sunscreen', 'qty': 1}],
        tms_status='open', ingest_source='poll',
    )
    c2 = Conversation(
        ndr_event=n2, state='writeback_queued', control_mode='ai',
        detected_language='en',
        first_contacted_at=datetime(2026, 12, 22, 10, 5, tzinfo=timezone.utc),
    )

    # 3. Opted-out STOP conversation (composer disabled)
    n3 = NdrEvent(
        ndr_id='NDR_E2E_STOP', awb='AWB_E2E_STOP', brand='Plum',
        reason_code='CUSTOMER_REFUSED', courier_remark='Requested stop',
        attempt_no=1, attempted_at=datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc),
        payment_mode='PREPAID', cod_amount=400, customer_name='Demo User C',
        customer_phone_enc=crypto.encrypt_text('9000000033'),
        customer_phone_hash=crypto.hash_phone('9000000033'),
        preferred_language='en',
        address_line1_enc=crypto.encrypt_text('33 Synthetic Lane'),
        city='Bengaluru', pincode='560001',
        items=[{'sku': 'S3', 'name': 'Moisturizer', 'qty': 1}],
        tms_status='open', ingest_source='poll',
    )
    c3 = Conversation(
        ndr_event=n3, state='opted_out', control_mode='closed',
        is_opted_out=True, detected_language='en',
        first_contacted_at=datetime(2026, 12, 22, 8, 5, tzinfo=timezone.utc),
    )
    opt = OptOutRegistry(
        phone_hash=crypto.hash_phone('9000000033'), ndr_id='NDR_E2E_STOP', tms_sync_status='synced'
    )

    db.add_all([n1, c1, m1, n2, c2, n3, c3, opt])
    db.commit()

    ob_unc, _ = enqueue_writeback(
        db, crypto, ndr_event=n2, conversation=c2,
        action_type='reattempt', payload={'date': '2026-12-24', 'slot': 'morning', 'note': ''},
    )
    ob_unc.status = 'uncertain_dispatch'
    ob_unc.dispatch_attempt_id = uuid.uuid4()
    ob_unc.dispatch_started_at = datetime(2026, 12, 22, 10, 10, tzinfo=timezone.utc)
    db.commit()

    ids['ai_convo_id'] = str(c1.id)
    ids['unc_convo_id'] = str(c2.id)
    ids['unc_outbox_id'] = str(ob_unc.id)
    ids['stop_convo_id'] = str(c3.id)

print(json.dumps(ids))
"""
    env = {
        **os.environ,
        "DATABASE_URL": db_url,
        "PII_ENCRYPTION_KEY": enc_key,
        "PII_HMAC_KEY": hmac_key,
        "APP_ENV": "development",
    }
    res = subprocess.run(
        [str(VENV_PY), "-c", seed_code],
        cwd=str(API_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(res.stdout.strip().splitlines()[-1])


def _wait_http(url: str, timeout_s: float = 40.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status < 500:
                    return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError(f"Service did not become ready at {url}")


def _kill_tree(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    subprocess.run(
        ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def main() -> int:
    tmp_dir = Path(tempfile.mkdtemp(prefix="delliq_e2e_"))
    db_file = tmp_dir / "e2e.sqlite3"
    db_url = f"sqlite:///{db_file.as_posix()}"

    import base64

    enc_key = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    hmac_key = secrets.token_hex(32)
    agent_tok = "e2e-agent-" + secrets.token_hex(12)
    lead_tok = "e2e-lead-" + secrets.token_hex(12)
    eval_key = "e2e-eval-" + secrets.token_hex(12)
    creds = json.dumps(
        [
            {
                "operator_id": "agent-e2e",
                "role": "ops_agent",
                "token_sha256": hashlib.sha256(agent_tok.encode()).hexdigest(),
            },
            {
                "operator_id": "lead-e2e",
                "role": "ops_lead",
                "token_sha256": hashlib.sha256(lead_tok.encode()).hexdigest(),
            },
        ]
    )

    api_proc: subprocess.Popen | None = None
    web_proc: subprocess.Popen | None = None
    mock_server = http.server.ThreadingHTTPServer(("127.0.0.1", MOCK_TMS_PORT), _MockTMSHandler)
    mock_thread = threading.Thread(target=mock_server.serve_forever, daemon=True)

    try:
        print("[E2E] Seeding isolated temp SQLite DB...", flush=True)
        seeded = _seed_temp_db(db_url, enc_key, hmac_key)

        print(f"[E2E] Starting mock TMS on 127.0.0.1:{MOCK_TMS_PORT}...", flush=True)
        mock_thread.start()

        print(f"[E2E] Starting FastAPI on 127.0.0.1:{API_PORT}...", flush=True)
        api_env = {
            **os.environ,
            "APP_ENV": "development",
            "DATABASE_URL": db_url,
            "PII_ENCRYPTION_KEY": enc_key,
            "PII_HMAC_KEY": hmac_key,
            "LLM_PROVIDER": "mock",
            "LLM_MODEL": "mock-deterministic-v1",
            "TMS_BASE_URL": f"http://127.0.0.1:{MOCK_TMS_PORT}",
            "TMS_API_KEY": "e2e-sandbox-key",
            "CORS_ORIGINS": f"http://127.0.0.1:{WEB_PORT}",
            "OPS_OPERATOR_CREDENTIALS_JSON": creds,
            "EVAL_API_KEY": eval_key,
            "EVAL_AUTH_REQUIRED": "true",
        }
        api_proc = subprocess.Popen(
            [
                str(VENV_PY),
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(API_PORT),
                "--no-server-header",
            ],
            cwd=str(API_DIR),
            env=api_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_http(f"http://127.0.0.1:{API_PORT}/healthz")

        print("[E2E] Building Next.js production bundle for isolated API URL (strict CSP)...", flush=True)
        web_env = {
            **os.environ,
            "NEXT_PUBLIC_API_BASE_URL": f"http://127.0.0.1:{API_PORT}",
            "NEXT_TELEMETRY_DISABLED": "1",
        }
        next_bin = WEB_DIR / "node_modules" / "next" / "dist" / "bin" / "next"
        subprocess.run(
            ["node", str(next_bin), "build"],
            cwd=str(WEB_DIR),
            env=web_env,
            check=True,
        )

        print(f"[E2E] Starting Next.js production server on 127.0.0.1:{WEB_PORT}...", flush=True)
        web_proc = subprocess.Popen(
            ["node", str(next_bin), "start", "-p", str(WEB_PORT), "-H", "127.0.0.1"],
            cwd=str(WEB_DIR),
            env=web_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_http(f"http://127.0.0.1:{WEB_PORT}/", timeout_s=45.0)

        print("[E2E] Running Playwright browser suite (Chrome)...", flush=True)
        pw_env = {
            **os.environ,
            "E2E_API_URL": f"http://127.0.0.1:{API_PORT}",
            "E2E_AGENT_TOKEN": agent_tok,
            "E2E_LEAD_TOKEN": lead_tok,
            "E2E_EVAL_API_KEY": eval_key,
            "E2E_AI_CONVO_ID": seeded["ai_convo_id"],
            "E2E_UNC_CONVO_ID": seeded["unc_convo_id"],
            "E2E_STOP_CONVO_ID": seeded["stop_convo_id"],
            "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1",
        }
        pw_cli = WEB_DIR / "node_modules" / "@playwright" / "test" / "cli.js"
        res = subprocess.run(
            ["node", str(pw_cli), "test"],
            cwd=str(WEB_DIR),
            env=pw_env,
        )
        return res.returncode
    finally:
        print("[E2E] Cleaning up isolated processes and temp DB...", flush=True)
        _kill_tree(web_proc)
        _kill_tree(api_proc)
        mock_server.shutdown()
        mock_server.server_close()
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
