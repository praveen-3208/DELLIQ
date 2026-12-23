#!/usr/bin/env python3
"""Safe isolated PostgreSQL restore & metadata verification tool (Increment 5C.5).

Security guarantees:
- Verifies SHA-256 checksum via constant-time `hmac.compare_digest` BEFORE restore.
- Hard-refuses live/system database names (`delliq`, `postgres`, `template0`,
  `template1`) unless explicitly overridden.
- Hard-refuses non-local / production hosts unless explicitly overridden.
- Verifies actual connected `current_database()` AND confirms `public` schema
  contains ZERO tables before running `pg_restore`.
- Prints metadata ONLY (Alembic revision, table names, row counts) — NEVER
  customer PII, message bodies, names, phones, addresses, or secrets.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

_PROTECTED_DB_NAMES: frozenset[str] = frozenset({"delliq", "postgres", "template0", "template1"})
_LOCAL_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1", ""})
_REQUIRED_TABLES: tuple[str, ...] = (
    "ndr_events",
    "opt_out_registry",
    "conversations",
    "messages",
    "tms_writeback_outbox",
    "cost_ledger",
    "audit_events",
    "eval_runs",
)


class RestoreSafetyError(RuntimeError):
    """Raised when a restore safety guard prevents unsafe execution."""


@dataclass(frozen=True, slots=True)
class RestoreVerification:
    target_db: str
    server_addr: str
    alembic_revision: str | None
    table_counts: dict[str, int]
    missing_tables: tuple[str, ...]


def verify_sha256_file(archive_path: Path, checksum_path: Path) -> str:
    if not archive_path.exists():
        raise RestoreSafetyError("Backup archive does not exist.")
    if not checksum_path.exists():
        raise RestoreSafetyError("Checksum file does not exist.")

    line = checksum_path.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    parts = line.split(None, 1)
    if not parts or not re.match(r"^[0-9a-fA-F]{64}$", parts[0]):
        raise RestoreSafetyError("Checksum file format is invalid.")
    expected = parts[0].lower()

    digest = hashlib.sha256()
    with archive_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    actual = digest.hexdigest().lower()

    if not hmac.compare_digest(actual, expected):
        raise RestoreSafetyError("SHA-256 checksum mismatch; refusing to restore archive.")
    return actual


def validate_restore_target(
    *,
    target_db: str,
    target_host: str | None,
    prod_domain: str | None = None,
    allow_live_db_name: bool = False,
    allow_non_local_host: bool = False,
) -> None:
    cleaned_db = (target_db or "").strip()
    if not cleaned_db or not re.match(r"^[A-Za-z0-9_]+$", cleaned_db):
        raise RestoreSafetyError("target_db must contain only alphanumeric characters and underscores.")

    if not allow_live_db_name and cleaned_db.lower() in _PROTECTED_DB_NAMES:
        raise RestoreSafetyError(
            f"Refusing to restore into protected/live database name '{cleaned_db}'."
        )

    cleaned_host = (target_host or "").strip().lower()
    if prod_domain and cleaned_host and cleaned_host == prod_domain.strip().lower():
        raise RestoreSafetyError(
            "Refusing to restore against configured production DOMAIN host."
        )

    if not allow_non_local_host and cleaned_host not in _LOCAL_HOSTS:
        raise RestoreSafetyError(
            f"Refusing to restore into non-local host '{cleaned_host}' without explicit override."
        )


def _psql_query(
    sql: str,
    *,
    db_name: str,
    db_user: str,
    db_host: str | None,
    db_port: int,
    container: str | None,
) -> str:
    base = [
        "psql",
        "--username",
        db_user,
        "--dbname",
        db_name,
        "--tuples-only",
        "--no-align",
        "--set",
        "ON_ERROR_STOP=1",
        "--command",
        sql,
    ]
    cmd = (
        ["docker", "exec", container, *base]
        if container
        else ([*base, "--host", db_host, "--port", str(db_port)] if db_host else base)
    )
    res = subprocess.run(cmd, capture_output=True, text=True, env=os.environ.copy())
    if res.returncode != 0:
        raise RestoreSafetyError("PostgreSQL verification query failed.")
    return res.stdout.strip()


def verify_target_identity_and_empty(
    *,
    target_db: str,
    db_user: str,
    db_host: str | None,
    db_port: int,
    container: str | None,
) -> str:
    sql = (
        "SELECT current_database() || '|' || "
        "coalesce(host(inet_server_addr()), 'local') || '|' || "
        "(SELECT count(*) FROM pg_tables WHERE schemaname = 'public');"
    )
    out = _psql_query(
        sql,
        db_name=target_db,
        db_user=db_user,
        db_host=db_host,
        db_port=db_port,
        container=container,
    )
    parts = out.split("|")
    if len(parts) != 3:
        raise RestoreSafetyError("Unexpected target identity response from PostgreSQL.")
    actual_db, server_addr, table_count_raw = parts[0], parts[1], parts[2]
    if actual_db != target_db:
        raise RestoreSafetyError(
            f"Connected database '{actual_db}' does not match requested target '{target_db}'."
        )
    if int(table_count_raw) != 0:
        raise RestoreSafetyError(
            f"Target database '{target_db}' is NOT empty ({table_count_raw} public tables). "
            "Refusing to overwrite existing data."
        )
    return server_addr


def _decrypt_if_needed(
    archive_path: Path,
    *,
    age_identity: Path | None,
    gpg_decrypt: bool,
    tmp_dir: Path,
) -> Path:
    suffix = archive_path.suffix.lower()
    if suffix == ".age":
        if not age_identity or not age_identity.exists():
            raise RestoreSafetyError("Encrypted .age archive requires --age-identity.")
        if not shutil.which("age"):
            raise RestoreSafetyError("Required decryption tool 'age' is not installed.")
        out_path = tmp_dir / "restored.dump"
        res = subprocess.run(
            ["age", "-d", "-i", str(age_identity), "-o", str(out_path), str(archive_path)],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise RestoreSafetyError("age decryption failed.")
        return out_path
    if suffix == ".gpg":
        if not gpg_decrypt:
            raise RestoreSafetyError("Encrypted .gpg archive requires --gpg-decrypt.")
        if not shutil.which("gpg"):
            raise RestoreSafetyError("Required decryption tool 'gpg' is not installed.")
        out_path = tmp_dir / "restored.dump"
        res = subprocess.run(
            ["gpg", "--batch", "--yes", "--decrypt", "--output", str(out_path), str(archive_path)],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise RestoreSafetyError("GPG decryption failed.")
        return out_path
    return archive_path


def restore_and_verify(
    *,
    archive_path: Path,
    checksum_path: Path,
    target_db: str,
    db_user: str = "postgres",
    target_host: str | None = None,
    target_port: int = 5432,
    container: str | None = None,
    prod_domain: str | None = None,
    age_identity: Path | None = None,
    gpg_decrypt: bool = False,
    allow_live_db_name: bool = False,
    allow_non_local_host: bool = False,
) -> RestoreVerification:
    if container and target_host:
        raise RestoreSafetyError("Specify either --container or --target-host, not both.")
    validate_restore_target(
        target_db=target_db,
        target_host=target_host,
        prod_domain=prod_domain,
        allow_live_db_name=allow_live_db_name,
        allow_non_local_host=allow_non_local_host,
    )
    verify_sha256_file(archive_path, checksum_path)
    server_addr = verify_target_identity_and_empty(
        target_db=target_db,
        db_user=db_user,
        db_host=target_host,
        db_port=target_port,
        container=container,
    )

    with tempfile.TemporaryDirectory(prefix="delliq_restore_") as tmp_dir_str:
        dump_path = _decrypt_if_needed(
            archive_path,
            age_identity=age_identity,
            gpg_decrypt=gpg_decrypt,
            tmp_dir=Path(tmp_dir_str),
        )
        restore_base = [
            "pg_restore",
            "--no-owner",
            "--no-acl",
            "--exit-on-error",
            "--username",
            db_user,
            "--dbname",
            target_db,
        ]
        if container:
            cmd = ["docker", "exec", "-i", container, *restore_base]
            with dump_path.open("rb") as fh:
                res = subprocess.run(cmd, stdin=fh, capture_output=True, env=os.environ.copy())
        else:
            cmd = [*restore_base, *( ["--host", target_host, "--port", str(target_port)] if target_host else [] ), str(dump_path)]
            res = subprocess.run(cmd, capture_output=True, env=os.environ.copy())
        if res.returncode != 0:
            raise RestoreSafetyError("pg_restore failed during isolated restore.")

    tables_raw = _psql_query(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename;",
        db_name=target_db,
        db_user=db_user,
        db_host=target_host,
        db_port=target_port,
        container=container,
    )
    present_tables = {t.strip() for t in tables_raw.splitlines() if t.strip()}
    missing = tuple(t for t in _REQUIRED_TABLES if t not in present_tables)

    alembic_rev: str | None = None
    if "alembic_version" in present_tables:
        alembic_rev = (
            _psql_query(
                "SELECT version_num FROM alembic_version LIMIT 1;",
                db_name=target_db,
                db_user=db_user,
                db_host=target_host,
                db_port=target_port,
                container=container,
            )
            or None
        )

    counts: dict[str, int] = {}
    for tbl in _REQUIRED_TABLES:
        if tbl in present_tables:
            raw_cnt = _psql_query(
                f"SELECT count(*) FROM {tbl};",
                db_name=target_db,
                db_user=db_user,
                db_host=target_host,
                db_port=target_port,
                container=container,
            )
            counts[tbl] = int(raw_cnt)

    return RestoreVerification(
        target_db=target_db,
        server_addr=server_addr,
        alembic_revision=alembic_rev,
        table_counts=counts,
        missing_tables=missing,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DELLIQ safe isolated PostgreSQL restore verifier")
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--checksum", required=True, type=Path)
    parser.add_argument("--target-db", required=True)
    parser.add_argument("--db-user", default="postgres")
    parser.add_argument("--target-host", default=None)
    parser.add_argument("--target-port", type=int, default=5432)
    parser.add_argument("--container", default=None)
    parser.add_argument("--prod-domain", default=None)
    parser.add_argument("--age-identity", type=Path, default=None)
    parser.add_argument("--gpg-decrypt", action="store_true")
    parser.add_argument("--allow-live-db-name", action="store_true")
    parser.add_argument("--allow-non-local-host", action="store_true")
    args = parser.parse_args(argv)

    try:
        result = restore_and_verify(
            archive_path=args.archive,
            checksum_path=args.checksum,
            target_db=args.target_db,
            db_user=args.db_user,
            target_host=args.target_host,
            target_port=args.target_port,
            container=args.container,
            prod_domain=args.prod_domain,
            age_identity=args.age_identity,
            gpg_decrypt=args.gpg_decrypt,
            allow_live_db_name=args.allow_live_db_name,
            allow_non_local_host=args.allow_non_local_host,
        )
        print(
            f"RESTORE_VERIFY_OK target_db={result.target_db} server={result.server_addr} "
            f"alembic={result.alembic_revision} missing_tables={list(result.missing_tables)} "
            f"row_counts={result.table_counts}"
        )
        return 0 if not result.missing_tables else 1
    except RestoreSafetyError as exc:
        print(f"RESTORE_BLOCKED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
