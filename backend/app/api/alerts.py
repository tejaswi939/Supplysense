from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy import case, func, select

from ..core.config import settings
from ..core.errors import ApiError
from ..models import Alert, Company, User
from ..services import alerts
from ..services.audit import record
from .deps import Db, Paging, PathId, given, require
from .schemas import Input, Output, PageOut

router = APIRouter(prefix="/alerts", tags=["alerts"])
Severity = Literal["info", "warning", "critical"]


class AlertOut(Output):
    id: int
    alert_type: str
    severity: Severity
    status: Literal["open", "acknowledged", "resolved"]
    title: str
    recommended_action: str
    details: dict | None
    created_at: datetime
    resolved_at: datetime | None


class StatusOut(BaseModel):
    checked_at: datetime | None
    every_minutes: int                       # automatic checks; 0: none
    open: dict[Severity, int]


class CheckOut(BaseModel):
    new: int
    resolved: int
    skipped: dict[str, str]                  # checks that were not possible, and why


class StatusIn(Input):
    status: Literal["open", "acknowledged"]


@router.get("/status")
def status(db: Db, user: User = require("alerts:read")) -> StatusOut:
    found = dict(db.execute(select(Alert.severity, func.count()).where(Alert.company_id == user.company_id, Alert.status == "open").group_by(Alert.severity)).all())
    checked = db.scalar(select(Company.alerts_checked_at).where(Company.id == user.company_id))
    return StatusOut(checked_at=checked, every_minutes=settings.alert_minutes, open={s: found.get(s, 0) for s in ("critical", "warning", "info")})


@router.post("/check")
def check(db: Db, user: User = require("alerts:write")) -> CheckOut:
    return CheckOut(**alerts.check(db, user.company_id))


@router.get("")
def index(db: Db, paging: Paging, q: Annotated[str, Query(max_length=100)] = "", severity: Severity | None = None, alert_type: str | None = None,
          status: Literal["open", "acknowledged", "resolved"] = "open", user: User = require("alerts:read")) -> PageOut[AlertOut]:
    where = [Alert.company_id == user.company_id, Alert.status == status, *given((severity, lambda v: Alert.severity == v), (alert_type, lambda v: Alert.alert_type == v))]
    if q.strip():
        where.append(Alert.title.icontains(q.strip(), autoescape=True))
    rank = case({"critical": 0, "warning": 1}, value=Alert.severity, else_=2)
    rows = db.scalars(select(Alert).where(*where).order_by(rank, Alert.created_at.desc(), Alert.id).offset(paging.offset).limit(paging.size)
                      .execution_options(populate_existing=True)).all()
    return PageOut(items=rows, total=db.scalar(select(func.count()).select_from(Alert).where(*where)), page=paging.page, size=paging.size)


@router.patch("/{alert_id}")
def change(alert_id: PathId, body: StatusIn, request: Request, db: Db, user: User = require("alerts:write")) -> AlertOut:
    """Take note of an alert, or put it back. Alerts are closed by the check that no longer finds the risk."""
    row = db.scalar(select(Alert).where(Alert.id == alert_id, Alert.company_id == user.company_id).with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise ApiError(404, "not_found", "This alert does not exist.")
    if row.status == "resolved":
        raise ApiError(409, "wrong_status", "This risk is already gone.")
    if row.status != body.status:
        record(db, request, user, f"alert.{body.status}", "alert", row.id)
        row.status = body.status
        db.flush()
    return row
