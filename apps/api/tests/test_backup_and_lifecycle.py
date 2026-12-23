"""Increment 5C.5 Backup, Recovery, Timeout & Lifecycle safety tests.

All tests use temporary directories / mocks only — NEVER touches the live DB or volumes.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.db.session import _engine_kwargs

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_script(name: str, rel_path: str):
    path = _REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


backup_mod = _load_script("delliq_backup_postgres", "infra/scripts/backup_postgres.py")
restore_mod = _load_script("delliq_restore_verify", "infra/scripts/restore_verify.py")


def test_backup_refuses_repo_interior_and_secret_files(tmp_path: Path) -> None:
    # Refuses repo root and subdir inside repo
    with pytest.raises(backup_mod.BackupSafetyError, match="repository"):
        backup_mod.validate_output_dir(_REPO_ROOT, repo_root=_REPO_ROOT)
    with pytest.raises(backup_mod.BackupSafetyError, match="repository"):
        backup_mod.validate_output_dir(_REPO_ROOT / "backups", repo_root=_REPO_ROOT)

    # Refuses dir containing .env or private key files
    for bad_name in (".env", ".env.local", "backup.key", "private_key.pem", "client_secret.json"):
        d = tmp_path / bad_name.replace(".", "_")
        d.mkdir()
        (d / bad_name).write_text("placeholder", encoding="utf-8")
        with pytest.raises(backup_mod.BackupSafetyError, match="disallowed"):
            backup_mod.validate_output_dir(d, repo_root=_REPO_ROOT)

    # Clean external dir succeeds
    clean = tmp_path / "clean_backups"
    assert backup_mod.validate_output_dir(clean, repo_root=_REPO_ROOT) == clean.resolve()


def test_backup_prod_requires_public_key_encryption() -> None:
    with pytest.raises(backup_mod.BackupSafetyError, match="MUST be encrypted"):
        backup_mod.validate_encryption_config(prod=True, age_recipient=None, gpg_recipient=None)

    with pytest.raises(backup_mod.BackupSafetyError, match="only one"):
        backup_mod.validate_encryption_config(
            prod=True, age_recipient="age1public", gpg_recipient="FPR123"
        )

    with pytest.raises(backup_mod.BackupSafetyError, match="PUBLIC key"):
        backup_mod.validate_encryption_config(
            prod=True, age_recipient="AGE-SECRET-KEY-1XXX", gpg_recipient=None
        )

    assert backup_mod.validate_encryption_config(
        prod=True, age_recipient="age1examplepubkey", gpg_recipient=None
    ) == ("age1examplepubkey", None)


def test_checksum_roundtrip_and_tamper_rejected(tmp_path: Path) -> None:
    archive = tmp_path / "delliq_test.dump"
    archive.write_bytes(b"PGDMP-dummy-archive-bytes")
    checksum_path, sha = backup_mod.write_checksum_file(archive)
    assert restore_mod.verify_sha256_file(archive, checksum_path) == sha

    # Flip 1 byte -> mismatch rejected
    archive.write_bytes(b"PGDMP-dummy-archive-bytet")
    with pytest.raises(restore_mod.RestoreSafetyError, match="checksum mismatch"):
        restore_mod.verify_sha256_file(archive, checksum_path)


def test_retention_defaults_dry_run_and_never_deletes_last_backup(tmp_path: Path) -> None:
    now = datetime.now(timezone.utc)
    old_ts = (now - timedelta(days=90)).timestamp()

    # Single old backup -> NEVER deleted
    sole = tmp_path / "delliq_db_1.dump.age"
    sole.write_bytes(b"one")
    os.utime(sole, (old_ts, old_ts))
    assert backup_mod.plan_retention_deletions(tmp_path, keep_latest=1, max_age_days=7, now=now) == []

    # Three backups: 1 recent, 2 old
    mid = tmp_path / "delliq_db_2.dump.age"
    mid.write_bytes(b"two")
    mid_sha = tmp_path / "delliq_db_2.dump.age.sha256"
    mid_sha.write_text("0" * 64 + "  delliq_db_2.dump.age\n", encoding="utf-8")
    os.utime(mid, (old_ts + 100, old_ts + 100))

    newest = tmp_path / "delliq_db_3.dump.age"
    newest.write_bytes(b"three")
    now_ts = now.timestamp()
    os.utime(newest, (now_ts, now_ts))

    # Dry-run deletes nothing
    planned, applied = backup_mod.run_retention(
        tmp_path, keep_latest=1, max_age_days=7, apply_retention=False, now=now
    )
    assert not applied and len(planned) == 2
    assert sole.exists() and mid.exists() and newest.exists()

    # Missing explicit confirmation refuses deletion
    with pytest.raises(backup_mod.BackupSafetyError, match="confirm-delete-expired"):
        backup_mod.run_retention(
            tmp_path,
            keep_latest=1,
            max_age_days=7,
            apply_retention=True,
            confirm_delete_expired=False,
            now=now,
        )

    # Both flags delete expired only, preserving newest
    deleted, applied = backup_mod.run_retention(
        tmp_path,
        keep_latest=1,
        max_age_days=7,
        apply_retention=True,
        confirm_delete_expired=True,
        now=now,
    )
    assert applied and len(deleted) == 2
    assert newest.exists()
    assert not sole.exists() and not mid.exists() and not mid_sha.exists()


def test_restore_target_guards_and_empty_db_check(monkeypatch: pytest.MonkeyPatch) -> None:
    for protected in ("delliq", "postgres", "template0", "template1"):
        with pytest.raises(restore_mod.RestoreSafetyError, match="protected"):
            restore_mod.validate_restore_target(target_db=protected, target_host="127.0.0.1")

    with pytest.raises(restore_mod.RestoreSafetyError, match="non-local"):
        restore_mod.validate_restore_target(target_db="delliq_verify", target_host="db.prod.example.com")

    with pytest.raises(restore_mod.RestoreSafetyError, match="production DOMAIN"):
        restore_mod.validate_restore_target(
            target_db="delliq_verify",
            target_host="ops.example.com",
            prod_domain="ops.example.com",
            allow_non_local_host=True,
        )

    # Allowed isolated local target
    restore_mod.validate_restore_target(target_db="delliq_restore_verify", target_host="127.0.0.1")

    # Mismatched connected DB rejected
    monkeypatch.setattr(restore_mod, "_psql_query", lambda *a, **k: "delliq|127.0.0.1|0")
    with pytest.raises(restore_mod.RestoreSafetyError, match="does not match"):
        restore_mod.verify_target_identity_and_empty(
            target_db="delliq_restore_verify", db_user="postgres", db_host="127.0.0.1", db_port=5432, container=None
        )

    # Non-empty DB rejected
    monkeypatch.setattr(restore_mod, "_psql_query", lambda *a, **k: "delliq_restore_verify|127.0.0.1|9")
    with pytest.raises(restore_mod.RestoreSafetyError, match="NOT empty"):
        restore_mod.verify_target_identity_and_empty(
            target_db="delliq_restore_verify", db_user="postgres", db_host="127.0.0.1", db_port=5432, container=None
        )

    # Empty matching DB passes
    monkeypatch.setattr(restore_mod, "_psql_query", lambda *a, **k: "delliq_restore_verify|127.0.0.1|0")
    assert (
        restore_mod.verify_target_identity_and_empty(
            target_db="delliq_restore_verify", db_user="postgres", db_host="127.0.0.1", db_port=5432, container=None
        )
        == "127.0.0.1"
    )


def test_session_engine_kwargs_sqlite_unchanged_postgres_timeouts() -> None:
    sq = _engine_kwargs("sqlite:///:memory:")
    assert sq == {"connect_args": {"check_same_thread": False}, "future": True}

    pg = _engine_kwargs(
        "postgresql+psycopg://u:p@localhost:5432/delliq",
        connect_timeout_seconds=4,
        pool_timeout_seconds=12.5,
        statement_timeout_ms=25000,
    )
    assert pg["pool_pre_ping"] is True
    assert pg["pool_timeout"] == 12.5
    assert pg["connect_args"]["connect_timeout"] == 4
    assert pg["connect_args"]["options"] == "-c statement_timeout=25000"


def test_prod_compose_lifecycle_and_local_preserved() -> None:
    prod_text = (_REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    local_text = (_REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "stop_grace_period: ${STOP_GRACE_PERIOD:-75s}" in prod_text
    assert '["CMD-SHELL", "nc -z 127.0.0.1 443"]' in prod_text
    assert "caddy" in local_text and "validate" in local_text
    assert "stop_grace_period" not in local_text
