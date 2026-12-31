from typing import Annotated, Literal

from fastapi import APIRouter, File, Request, UploadFile
from pydantic import BaseModel

from ..core.errors import ApiError
from ..services import importing
from ..services.audit import record
from ..services.tabular import MAX_BYTES
from .deps import CurrentUser, Db, permissions_of

router = APIRouter(prefix="/imports", tags=["imports"])


class Column(BaseModel):
    name: str
    required: bool
    help: str


class KindOut(BaseModel):
    kind: str
    label: str
    about: str
    columns: list[Column]


class RowError(BaseModel):
    row: int
    column: str | None
    message: str


class ImportOut(BaseModel):
    kind: str
    saved: bool
    rows: int
    created: int
    updated: int
    skipped: int
    error_count: int
    errors: list[RowError]
    notes: list[str]


@router.get("")
def kinds(user: CurrentUser) -> list[KindOut]:
    """What this user may import."""
    mine = permissions_of(user)
    return [KindOut(kind=k, **v) for k, v in importing.KINDS.items() if v["permission"] in mine]


@router.post("/{kind}")
def import_file(kind: Literal[tuple(importing.KINDS)], file: Annotated[UploadFile, File()], request: Request, db: Db,
                user: CurrentUser, dry_run: bool = True) -> ImportOut:
    if importing.KINDS[kind]["permission"] not in permissions_of(user):
        raise ApiError(403, "forbidden", "Your role does not allow this.")
    result = importing.run(db, user, kind, file.filename or "", file.file.read(MAX_BYTES + 1), dry_run)
    if result["saved"]:
        record(db, request, user, f"import.{kind}", "import", None,
               {"file": [None, (file.filename or "")[:200]], "created": [None, result["created"]],
                "updated": [None, result["updated"]]})
    return result
