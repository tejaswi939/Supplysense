from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import BaseModel, StringConstraints

from ..models import User
from ..services import assistant
from .deps import Db, permissions_of, require
from .schemas import Input

router = APIRouter(prefix="/assistant", tags=["assistant"])


class QuestionIn(Input):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=300)]


class Column(BaseModel):
    label: str
    kind: Literal["text", "qty", "money", "percent", "date"]


class AnswerOut(BaseModel):
    status: Literal["answered", "not_understood", "not_allowed", "not_possible"]
    text: str
    topic: str | None = None
    how: str | None = None
    path: str | None = None
    scope: str | None = None
    ignored: list[str] = []                  # words of the question that had no effect on the answer
    columns: list[Column] = []
    rows: list[list[float | date | str | None]] = []
    total: int = 0


@router.get("/examples")
def examples(user: User = require("catalog:read")) -> list[str]:
    may = permissions_of(user)
    return [t.example for t in assistant.TOPICS if assistant.allowed(t, may)]


@router.post("/ask")
def ask(body: QuestionIn, db: Db, user: User = require("catalog:read")) -> AnswerOut:
    """Reads only. A question that is not understood gets no answer instead of a guess."""
    return AnswerOut(**assistant.ask(db, user, body.question, permissions_of(user)))
