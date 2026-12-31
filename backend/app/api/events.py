from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select

from ..core.errors import ApiError
from ..models import Category, DemandEvent as E, Product, User
from ..services import events
from ..services.audit import apply_changes, record
from ..services.stock import owned, today
from .deps import Db, PathId, require
from .fields import Id, Text
from .schemas import Input

router = APIRouter(prefix="/events", tags=["events"])
LIMIT = 200


class EventIn(Input):
    kind: Literal["festival", "promotion"]
    name: Text(200)
    starts: date
    ends: date
    category_id: Id | None = None
    product_id: Id | None = None
    expected_change: Annotated[float, Field(ge=-1, le=10)] | None = None         # 0.3: 30% more than on ordinary days

    @model_validator(mode="after")
    def sensible(self):
        if not 0 <= (self.ends - self.starts).days <= 92:
            raise ValueError("The end must be on or after the start, and at most three months later")
        if self.category_id and self.product_id:
            raise ValueError("Choose a category or a product, not both")
        return self


class Effect(BaseModel):
    units: float
    usual_units: float                       # what ordinary days before and after would have given
    change: float
    sales_change: float                      # the same for the value after discount
    days_compared: int
    shared: list[str]                        # other events at the same time, which cannot be told apart


class EventOut(BaseModel):
    id: int
    kind: str
    name: str
    starts: date
    ends: date
    category_id: int | None
    product_id: int | None
    scope: str
    expected_change: float | None
    effect: Effect | None


class Festival(BaseModel):
    name: str
    day: date
    starts: date
    ends: date


class Weekday(BaseModel):
    key: int                                 # 0: Monday
    index: float                             # 1: an average day


class Month(BaseModel):
    start: date
    index: float


class Seasons(BaseModel):
    date_from: date | None
    date_to: date | None
    weekdays: list[Weekday]
    months: list[Month]


def _view(db, user: User, rows: list[E]) -> list[EventOut]:
    names, found = events.named(db, rows), events.effects(db, user.company, rows)
    return [EventOut(**{k: getattr(e, k) for k in ("id", "kind", "name", "starts", "ends", "category_id", "product_id", "expected_change")},
                     scope=names[e.id], effect=found.get(e.id)) for e in rows]


def _one(db, user: User, event_id: int) -> E:
    row = db.scalar(select(E).where(E.id == event_id, E.company_id == user.company_id).with_for_update())
    if row is None:
        raise ApiError(404, "not_found", "This event does not exist.")
    return row


def _check(db, user: User, body: EventIn) -> dict:
    for field, model in (("category_id", Category), ("product_id", Product)):
        if value := getattr(body, field):
            owned(db, model, user.company_id, value, field)
    change = body.expected_change
    return body.model_dump() | {"expected_change": None if change is None else round(Decimal(str(change)), 4)}


@router.get("")
def index(db: Db, user: User = require("forecasts:read")) -> list[EventOut]:
    """The latest first."""
    return _view(db, user, list(db.scalars(select(E).where(E.company_id == user.company_id).order_by(E.starts.desc(), E.id.desc()).limit(LIMIT))))


@router.get("/festivals")
def festivals(db: Db, user: User = require("forecasts:read")) -> list[Festival]:
    """Festivals of the last and the next 12 months that have not been added yet."""
    day = today(user.company)
    have = {(n, d) for n, d in db.execute(select(E.name, E.ends).where(E.company_id == user.company_id, E.kind == "festival"))}
    found = events.festivals(db, user.company, day - timedelta(days=365), day + timedelta(days=365))
    return [f for f in found if (f["name"], f["ends"]) not in have]


@router.get("/seasons")
def seasons(db: Db, category_id: int | None = None, product_id: int | None = None, user: User = require("forecasts:read")) -> Seasons:
    return Seasons(**events.seasons(db, user.company, category_id, product_id))


@router.post("", status_code=201)
def add(body: EventIn, request: Request, db: Db, user: User = require("forecasts:write")) -> EventOut:
    row = E(company_id=user.company_id, **_check(db, user, body))
    db.add(row)
    db.flush()
    record(db, request, user, "demand_event.created", "demand_event", row.id, {"name": [None, row.name]})
    return _view(db, user, [row])[0]


@router.put("/{event_id}")
def change(event_id: PathId, body: EventIn, request: Request, db: Db, user: User = require("forecasts:write")) -> EventOut:
    row = _one(db, user, event_id)
    if changes := apply_changes(row, _check(db, user, body)):
        record(db, request, user, "demand_event.updated", "demand_event", row.id, changes)
        db.flush()
    return _view(db, user, [row])[0]


@router.delete("/{event_id}", status_code=204)
def delete(event_id: PathId, request: Request, db: Db, user: User = require("forecasts:write")) -> None:
    row = _one(db, user, event_id)
    record(db, request, user, "demand_event.deleted", "demand_event", row.id, {"name": [row.name, None]})
    db.delete(row)
    db.flush()
