#!/usr/bin/env python3
"""Safe logical PostgreSQL backup utility for DELLIQ (Increment 5C.5).

Security guarantees:
- Uses `pg_dump --format=custom --no-owner --no-acl` for consistent snapshots.
- Verifies archive TOC integrity via `pg_restore --list` before finalizing.
- Writes SHA-256 checksum file (`<archive>.sha256`).
- Production mode (`--prod`) REQUIRES asymmetric public-key encryption via
  `--age-recipient` or `--gpg-recipient` (never stores private keys with backups).
- Refuses output directories inside the repository working tree and refuses
  directories containing `.env` or private-key files.
- Retention defaults to dry-run; deletion requires BOTH `--apply-retention` and
  `--confirm-delete-expired`, and NEVER deletes the sole remaining backup.
- Never prints database passwords, customer PII, or `.env` contents.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_FORBIDDEN_NAMES_RE = re.compile(
    r"(?i)(?:^\.env(?:\.|$)|\.key$|^id_(?:rsa|ed25519|ecdsa)$|secret|privkey|private.*key)"
)
_BACKUP_GLOBS = ("*.dump", "*.dump.age", "*.dump.gpg")


class BackupSafetyError(RuntimeError):
    """Raised when a backup safety invariant would be violated."""


@dataclass(frozen=True, slots=True)
class BackupSummary:
    archive_path: Path
    checksum_path: Path
    sha256: str
    size_bytes: int
    encrypted: bool
    toc_entries: int


def compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_checksum_file(archive_path: Path) -> tuple[Path, str]:
    sha = compute_sha256(archive_path)
    checksum_path = archive_path.with_name(f"{archive_path.name}.sha256")
    checksum_path.write_text(f"{sha}  {archive_path.name}\n", encoding="utf-8")
    _chmod_owner_only(checksum_path)
    return checksum_path, sha


def _chmod_owner_only(path: Path) -> None:
    if os.name == "posix":
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def validate_output_dir(output_dir: Path, *, repo_root: Path = _REPO_ROOT) -> Path:
    """Refuse repo-interior output directories and dirs containing .env or private keys."""
    resolved = output_dir.expanduser().resolve()
    repo_resolved = repo_root.resolve()

    if resolved == repo_resolved or repo_resolved in resolved.parents:
        raise BackupSafetyError(
            "Refusing to write backups inside the repository working tree. "
            "Provide an isolated external --output-dir."
        )

    resolved.mkdir(parents=True, exist_ok=True)
    for entry in resolved.iterdir():
        if entry.is_file() and _FORBIDDEN_NAMES_RE.search(entry.name):
            raise BackupSafetyError(
                f"Output directory contains disallowed secret/key/env file pattern: '{entry.name}'. "
                "Never store .env files or private decryption keys alongside backups."
            )
    return resolved


def validate_encryption_config(
    *,
    prod: bool,
    age_recipient: str | None,
    gpg_recipient: str | None,
) -> tuple[str | None, str | None]:
    age_r = (age_recipient or "").strip() or None
    gpg_r = (gpg_recipient or "").strip() or None

    if age_r and gpg_r:
        raise BackupSafetyError("Specify only one of --age-recipient or --gpg-recipient.")

    if age_r and ("AGE-SECRET-KEY" in age_r or age_r.lower().endswith(".key")):
        raise BackupSafetyError("Pass an age PUBLIC key recipient, never a private key.")

    if prod and not (age_r or gpg_r):
        raise BackupSafetyError(
            "Production backups (--prod) MUST be encrypted with --age-recipient or --gpg-recipient."
        )

    return age_r, gpg_r


def _build_pg_dump_cmd(
    *,
    db_name: str,
    db_user: str,
    db_host: str | None,
    db_port: int,
    container: str | None,
) -> list[str]:
    base = [
        "pg_dump",
        "--format=custom",
        "--no-owner",
        "--no-acl",
        "--username",
        db_user,
        "--dbname",
        db_name,
    ]
    if container:
        return ["docker", "exec", "-i", container, *base]
    if db_host:
        return [*base, "--host", db_host, "--port", str(db_port)]
    return base


def _build_pg_restore_list_cmd(dump_path: Path, *, container: str | None) -> list[str]:
    if container:
        return ["docker", "exec", "-i", container, "pg_restore", "--list"]
    return ["pg_restore", "--list", str(dump_path)]


def verify_dump_toc(dump_path: Path, *, container: str | None) -> int:
    """Verify pg_dump custom archive readability using `pg_restore --list`."""
    cmd = _build_pg_restore_list_cmd(dump_path, container=container)
    if container:
        with dump_path.open("rb") as stdin_fh:
            res = subprocess.run(cmd, stdin=stdin_fh, capture_output=True, text=True)
    else:
        res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise BackupSafetyError("Archive integrity check (`pg_restore --list`) failed.")
    lines = [ln for ln in res.stdout.splitlines() if ln.strip() and not ln.startswith(";")]
    if not lines:
        raise BackupSafetyError("Archive TOC is empty; backup rejected.")
    return len(lines)


def _encrypt_archive(
    plain_path: Path,
    dest_path: Path,
    *,
    age_recipient: str | None,
    gpg_recipient: str | None,
) -> None:
    if age_recipient:
        if not shutil.which("age"):
            raise BackupSafetyError("Required encryption tool 'age' is not installed in PATH.")
        res = subprocess.run(
            ["age", "-r", age_recipient, "-o", str(dest_path), str(plain_path)],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise BackupSafetyError("age public-key encryption failed.")
    elif gpg_recipient:
        if not shutil.which("gpg"):
            raise BackupSafetyError("Required encryption tool 'gpg' is not installed in PATH.")
        res = subprocess.run(
            [
                "gpg",
                "--batch",
                "--yes",
                "--trust-model",
                "always",
                "--encrypt",
                "--recipient",
                gpg_recipient,
                "--output",
                str(dest_path),
                str(plain_path),
            ],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise BackupSafetyError("GPG public-key encryption failed.")
    _chmod_owner_only(dest_path)


def create_backup(
    *,
    output_dir: Path,
    db_name: str,
    db_user: str,
    db_host: str | None = None,
    db_port: int = 5432,
    container: str | None = None,
    prod: bool = False,
    age_recipient: str | None = None,
    gpg_recipient: str | None = None,
    repo_root: Path = _REPO_ROOT,
) -> BackupSummary:
    if ".env" in db_name.lower():
        raise BackupSafetyError("Invalid database name.")
    out_dir = validate_output_dir(output_dir, repo_root=repo_root)
    age_r, gpg_r = validate_encryption_config(
        prod=prod, age_recipient=age_recipient, gpg_recipient=gpg_recipient
    )
    if container and db_host:
        raise BackupSafetyError("Specify either --container or --host, not both.")

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_db = re.sub(r"[^A-Za-z0-9._\-]", "_", db_name)
    ext = ".dump.age" if age_r else (".dump.gpg" if gpg_r else ".dump")
    final_path = out_dir / f"delliq_{safe_db}_{ts}{ext}"

    child_env = os.environ.copy()
    tmp_fd, tmp_name = tempfile.mkstemp(prefix="delliq_pgdump_", suffix=".dump", dir=str(out_dir))
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)
    _chmod_owner_only(tmp_path)

    try:
        dump_cmd = _build_pg_dump_cmd(
            db_name=db_name,
            db_user=db_user,
            db_host=db_host,
            db_port=db_port,
            container=container,
        )
        with tmp_path.open("wb") as out_fh:
            res = subprocess.run(dump_cmd, stdout=out_fh, stderr=subprocess.PIPE, env=child_env)
        if res.returncode != 0 or tmp_path.stat().st_size == 0:
            raise BackupSafetyError("pg_dump failed or produced an empty archive.")

        toc_entries = verify_dump_toc(tmp_path, container=container)

        if age_r or gpg_r:
            _encrypt_archive(
                tmp_path, final_path, age_recipient=age_r, gpg_recipient=gpg_r
            )
            encrypted = True
        else:
            shutil.move(str(tmp_path), str(final_path))
            _chmod_owner_only(final_path)
            encrypted = False

        if not final_path.exists() or final_path.stat().st_size == 0:
            raise BackupSafetyError("Final backup archive is missing or empty.")

        checksum_path, sha = write_checksum_file(final_path)
        return BackupSummary(
            archive_path=final_path,
            checksum_path=checksum_path,
            sha256=sha,
            size_bytes=final_path.stat().st_size,
            encrypted=encrypted,
            toc_entries=toc_entries,
        )
    finally:
        # Always remove plaintext temporary dump
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def list_backup_archives(output_dir: Path) -> list[Path]:
    found: list[Path] = []
    for pattern in _BACKUP_GLOBS:
        found.extend(output_dir.glob(pattern))
    return sorted(set(found), key=lambda p: p.stat().st_mtime, reverse=True)


def plan_retention_deletions(
    output_dir: Path,
    *,
    keep_latest: int = 7,
    max_age_days: int = 30,
    now: datetime | None = None,
) -> list[Path]:
    """Return expired backup archives while ALWAYS preserving at least 1 newest backup."""
    if keep_latest < 1:
        raise BackupSafetyError("keep_latest must be >= 1.")
    archives = list_backup_archives(output_dir)
    if len(archives) <= 1:
        return []

    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=max_age_days)
    to_delete: list[Path] = []
    for idx, archive in enumerate(archives):
        # Always keep the newest archive and up to keep_latest newest archives
        if idx == 0 or idx < keep_latest:
            continue
        mtime = datetime.fromtimestamp(archive.stat().st_mtime, tz=timezone.utc)
        if mtime < cutoff:
            to_delete.append(archive)
    return to_delete


def run_retention(
    output_dir: Path,
    *,
    keep_latest: int = 7,
    max_age_days: int = 30,
    apply_retention: bool = False,
    confirm_delete_expired: bool = False,
    now: datetime | None = None,
) -> tuple[list[Path], bool]:
    """Plan or execute backup retention; defaults strictly to dry-run."""
    if apply_retention and not confirm_delete_expired:
        raise BackupSafetyError(
            "Actual deletion requires BOTH --apply-retention and --confirm-delete-expired."
        )
    expired = plan_retention_deletions(
        output_dir, keep_latest=keep_latest, max_age_days=max_age_days, now=now
    )
    if not (apply_retention and confirm_delete_expired):
        return expired, False

    deleted: list[Path] = []
    for archive in expired:
        sha_file = archive.with_name(f"{archive.name}.sha256")
        archive.unlink(missing_ok=True)
        sha_file.unlink(missing_ok=True)
        deleted.append(archive)
    return deleted, True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DELLIQ safe PostgreSQL backup tool")
    parser.add_argument("--output-dir", required=True, type=Path, help="External directory outside repo")
    parser.add_argument("--db-name", required=True)
    parser.add_argument("--db-user", default="postgres")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--container", default=None, help="Run pg_dump via docker exec <container>")
    parser.add_argument("--prod", action="store_true", help="Require public-key encryption")
    parser.add_argument("--age-recipient", default=None)
    parser.add_argument("--gpg-recipient", default=None)
    parser.add_argument("--keep-latest", type=int, default=7)
    parser.add_argument("--max-age-days", type=int, default=30)
    parser.add_argument("--apply-retention", action="store_true")
    parser.add_argument("--confirm-delete-expired", action="store_true")
    args = parser.parse_args(argv)

    try:
        summary = create_backup(
            output_dir=args.output_dir,
            db_name=args.db_name,
            db_user=args.db_user,
            db_host=args.host,
            db_port=args.port,
            container=args.container,
            prod=args.prod,
            age_recipient=args.age_recipient,
            gpg_recipient=args.gpg_recipient,
        )
        print(
            f"BACKUP_OK file={summary.archive_path.name} size_bytes={summary.size_bytes} "
            f"encrypted={summary.encrypted} toc_entries={summary.toc_entries} "
            f"sha256={summary.sha256}"
        )
        expired, applied = run_retention(
            args.output_dir.resolve(),
            keep_latest=args.keep_latest,
            max_age_days=args.max_age_days,
            apply_retention=args.apply_retention,
            confirm_delete_expired=args.confirm_delete_expired,
        )
        mode = "DELETED" if applied else "DRY_RUN"
        print(f"RETENTION_{mode} count={len(expired)}")
        return 0
    except BackupSafetyError as exc:
        print(f"BACKUP_BLOCKED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
