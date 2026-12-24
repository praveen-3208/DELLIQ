"""Read-only evaluator authentication endpoint."""

from fastapi import APIRouter, Depends

from app.auth.evaluator_auth import require_evaluator

router = APIRouter(prefix="/api/evaluator", tags=["evaluator"])


@router.get("/me")
def evaluator_me(
    identity: dict = Depends(require_evaluator),
) -> dict:
    return identity