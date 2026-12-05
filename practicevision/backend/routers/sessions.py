"""Practice session listing and user-scoped retention/deletion endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from practicevision.backend.dependencies import get_current_user, get_db
from practicevision.backend.models.schemas import DeleteResponse, SessionSummary
from practicevision.core.exceptions import AuthorizationError, NotFoundError
from practicevision.database.models import User
from practicevision.database.repositories import PracticeRepository

router = APIRouter(prefix="/sessions", tags=["Sessions"])


@router.get(
    "",
    response_model=list[SessionSummary],
    summary="List authenticated user's practice sessions",
)
def list_sessions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[SessionSummary]:
    rows = PracticeRepository(db).list_user_sessions(current_user.id)
    return [
        SessionSummary(
            id=r.id,
            title=r.title,
            adapter_name=r.adapter_name,
            screenshot_stored=r.screenshot_stored,
            expires_at=r.expires_at,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.delete(
    "/{session_id}",
    response_model=DeleteResponse,
    summary="Delete a single owned practice session and cascading records",
)
def delete_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DeleteResponse:
    repo = PracticeRepository(db)
    existing = repo.get_session(session_id)
    if existing is None:
        raise NotFoundError(f"Practice session '{session_id}' not found.")
    if existing.user_id != current_user.id:
        raise AuthorizationError("You do not have permission to delete this session.")
    repo.delete_session(session_id=session_id, user_id=current_user.id)
    return DeleteResponse(deleted_count=1, message=f"Deleted session {session_id}.")


@router.delete(
    "",
    response_model=DeleteResponse,
    summary="Delete all practice records associated with the authenticated user",
)
def delete_all_user_sessions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DeleteResponse:
    deleted = PracticeRepository(db).delete_user_records(current_user.id)
    return DeleteResponse(
        deleted_count=deleted,
        message="Deleted user practice sessions and usage records.",
    )
