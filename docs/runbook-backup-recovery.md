# DELLIQ — PostgreSQL Backup, Recovery & Lifecycle Runbook

## 1. Critical Rules

1. **NEVER run `docker compose down -v`** on a host holding live `delliq_pgdata`. That permanently deletes the PostgreSQL volume.
2. **NEVER store `.env` files, `PII_ENCRYPTION_KEY`, `PII_HMAC_KEY`, or private decryption keys alongside backup archives.** Keep encryption keys in a separate secret manager / offline escrow.
3. **NEVER prune `opt_out_registry`.** It is a permanent legal suppression ledger.
4. **Always take & verify a backup before running future Alembic migrations** (`alembic upgrade head`).
5. **Encrypt every production backup archive.** Even though phone numbers and addresses are AES-256-GCM encrypted at column level, `messages.body_utf8`, `ndr_events.customer_name`, `awb`, `audit_events`, and `tms_writeback_outbox` are plaintext in PostgreSQL.

## 2. RPO / RTO Expectations

- Logical backups (`pg_dump --format=custom`) provide **scheduled-snapshot RPO** (e.g., hourly or daily), **not** continuous Point-in-Time Recovery (PITR).
- If continuous sub-hour RPO is later required, add PostgreSQL WAL archiving / managed PostgreSQL PITR.

## 3. Encrypted Production Backup Procedure

Store backups **outside the repository working tree** (e.g. `D:\delliq-backups` or `/var/backups/delliq`, mode `0700` on Linux / restricted ACL on Windows) using an **`age` or `GPG` public key only**:

```powershell
# Using age public key (recommended; backup host holds NO private key)
.\apps\api\.venv\Scripts\python.exe infra/scripts/backup_postgres.py `
  --output-dir D:\delliq-backups `
  --container delliq-db-1 `
  --db-name delliq `
  --db-user postgres `
  --prod `
  --age-recipient age1YOUR_PUBLIC_KEY_HERE
```

What the script enforces:
- Runs `pg_dump --format=custom --no-owner --no-acl`.
- Verifies TOC integrity with `pg_restore --list`.
- Encrypts via public key (`age` or `gpg`) and removes the plaintext temp dump unconditionally in `finally`.
- Writes `<archive>.sha256`.
- Refuses repository-interior output paths and directories containing `.env` or private-key files.
- Retention defaults to **dry-run**. Actual deletion requires **both** `--apply-retention` and `--confirm-delete-expired`, and **never** deletes the sole remaining backup.

### Retention Recommendation
- Daily backups: keep latest `7`–`14`.
- Weekly archives: keep `4` off-host.
- Monthly archives: keep `3`–`12` off-host (immutable/versioned object storage with least-privilege write-only credentials).

## 4. Isolated Restore Verification Drill

Never restore directly over the live `delliq` database. Restore into a **fresh, empty, isolated** database or disposable container:

```powershell
.\apps\api\.venv\Scripts\python.exe infra/scripts/restore_verify.py `
  --archive D:\delliq-backups\delliq_delliq_20261223T060000Z.dump.age `
  --checksum D:\delliq-backups\delliq_delliq_20261223T060000Z.dump.age.sha256 `
  --age-identity C:\secure-offline\delliq-backup.key `
  --container delliq-restore-scratch `
  --target-db delliq_restore_verify `
  --db-user postgres
```

What the script enforces & reports:
- Verifies SHA-256 checksum (`hmac.compare_digest`) **before** touching PostgreSQL.
- Hard-refuses live/protected DB names (`delliq`, `postgres`, `template0`, `template1`) and non-local hosts by default.
- Verifies `current_database()` identity and confirms **zero** tables exist in `public`.
- Outputs **metadata only** (Alembic revision, missing required tables, per-table row counts) — never customer PII, message text, or secrets.

### Real Recovery Cutover Checklist (After Verification)
1. Stop `worker` (if running) and `api` cleanly (allow `stop_grace_period: 75s` for in-flight TMS writes to finish).
2. Restore verified archive into a **new** PostgreSQL volume/database (preserving the broken volume for forensics until sign-off).
3. Restore matching `PII_ENCRYPTION_KEY` and `PII_HMAC_KEY` from separate key escrow.
4. Run `alembic current` to confirm expected revision (`0002_human_takeover_hardening` or newer).
5. Point `api` at the recovered DB, verify `/healthz` reports `"status": "ok"`, inspect any `uncertain_dispatch` rows in the Ops Inbox **before** re-enabling `worker`.
6. Confirm `opt_out_registry` row count matches pre-incident baseline before sending any customer messages.

## 5. Lifecycle, Timeouts & Maintenance

- **Graceful shutdown:** `docker-compose.prod.yml` configures `stop_grace_period: ${STOP_GRACE_PERIOD:-75s}` on `api` and `worker` (> max `60s` `OUTBOX_DISPATCH_DEADLINE_SECONDS`), reducing avoidable `uncertain_dispatch` rows during deploys. Never add blind TMS retries.
- **Database timeouts:** `DB_CONNECT_TIMEOUT_SECONDS` (default `3`), `DB_POOL_TIMEOUT_SECONDS` (default `10`), `DB_STATEMENT_TIMEOUT_MS` (default `30000` on PostgreSQL only; SQLite unaffected; Alembic DDL runs without `statement_timeout`).
- **Routine maintenance:** Monitor growth of `messages`, `audit_events` (immutable!), `cost_ledger`, and `tms_writeback_outbox`; rely on PostgreSQL autovacuum and schedule monthly restore drills. Never purge `opt_out_registry`.
- **Health monitoring note:** `/healthz` returns HTTP `200` with JSON `"status": "degraded"` when PostgreSQL is unreachable; external uptime monitors must inspect the JSON body rather than HTTP status alone.
