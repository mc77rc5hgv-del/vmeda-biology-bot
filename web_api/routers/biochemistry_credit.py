"""Authenticated biochemistry credit reading routes."""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from services import biochemistry_credit as credit
from .subjects import _check_subject_maintenance
from ..deps import get_current_user_id, get_fresh_bot_module


def require_credit_access(_user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)) -> None:
    _check_subject_maintenance(tb, "biochemistry")


PREFIX = "/api/v1/subjects/biochemistry/credit"
router = APIRouter(prefix=PREFIX, tags=["biochemistry-credit"], dependencies=[Depends(require_credit_access)])


@router.get("/tickets")
def list_tickets() -> dict:
    return credit.ticket_catalog()


@router.get("/tickets/{number}")
def read_ticket(number: int) -> dict:
    ticket = credit.ticket(number)
    if ticket is None:
        raise HTTPException(404, detail="Билет не найден")
    return ticket


@router.get("/questions")
def list_questions() -> dict:
    return credit.catalog()


@router.get("/questions/{number}")
def read_question(number: int) -> dict:
    question = credit.question(number)
    if question is None:
        raise HTTPException(404, detail="Вопрос не найден")
    return {
        **question,
        "diagrams": [
            {**diagram, "url": f"{PREFIX}/questions/{number}/diagrams/{index}"}
            for index, diagram in enumerate(question["diagrams"], start=1)
        ],
    }


@router.get("/questions/{number}/diagrams/{index}")
def read_diagram(number: int, index: int) -> FileResponse:
    path = credit.diagram_path(number, index)
    if path is None:
        raise HTTPException(404, detail="Схема не найдена")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})
