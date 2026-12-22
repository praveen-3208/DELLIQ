"""Encrypted in-memory tenant key store for multi-turn evaluation sessions.

`POST /api/eval/conversations` supplies `tms_api_key` once, while subsequent
`POST /api/eval/conversations/{id}/messages` calls supply only `{"text": "..."}`.
Keys are encrypted at rest in memory via AES-256-GCM (AAD-bound to conversation_id)
and are never logged or returned in API responses.
"""

from __future__ import annotations

from functools import lru_cache

from app.pii.crypto import PIICryptoService


class EvalKeyStore:
    """Stores per-conversation TMS sandbox keys encrypted with AES-256-GCM."""

    def __init__(self) -> None:
        self._store: dict[str, bytes] = {}

    def put(
        self, conversation_id: str, tms_api_key: str, crypto: PIICryptoService
    ) -> None:
        if not tms_api_key:
            return
        self._store[conversation_id] = crypto.encrypt_text(
            tms_api_key, associated_data=f"eval_key:{conversation_id}"
        )

    def get(
        self, conversation_id: str, crypto: PIICryptoService
    ) -> str | None:
        blob = self._store.get(conversation_id)
        if blob is None:
            return None
        return crypto.decrypt_text(
            blob, associated_data=f"eval_key:{conversation_id}"
        )

    def delete(self, conversation_id: str) -> None:
        self._store.pop(conversation_id, None)


@lru_cache(maxsize=1)
def get_eval_key_store() -> EvalKeyStore:
    return EvalKeyStore()
