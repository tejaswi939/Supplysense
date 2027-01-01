from fastapi import APIRouter, Request
from sqlalchemy import func, select

from ..core.errors import ApiError
from ..core.permissions import SUPPLIER
from ..models import (AuditLog, Category, Company, Driver, Product, Retailer, Role, SalesOrder, Supplier, User, Vehicle,
                      Warehouse)
from ..services import accounts
from ..services.audit import apply_changes, record
from ..services.stock import owned
from .deps import Db, Paging, require
from .schemas import AuditOut, CompanyOut, CompanyPatch, PageOut, RoleOut, UserIn, UserOut, UserPatch

router = APIRouter(tags=["company"])


@router.get("/overview")
def overview(db: Db, user: User = require("catalog:read")) -> dict:
    """Live record counts for the signed-in company."""
    tables = {"warehouses": Warehouse, "categories": Category, "products": Product, "suppliers": Supplier,
              "retailers": Retailer, "vehicles": Vehicle, "drivers": Driver, "sales_orders": SalesOrder}
    counts = [select(func.count()).select_from(m).where(m.company_id == user.company_id).scalar_subquery().label(n)
              for n, m in tables.items()]
    return {"counts": dict(db.execute(select(*counts)).mappings().one())}


@router.get("/company")
def get_company(user: User = require("catalog:read")) -> CompanyOut:
    return user.company


@router.patch("/company")
def patch_company(body: CompanyPatch, request: Request, db: Db, user: User = require("company:write")) -> CompanyOut:
    company = db.get(Company, user.company_id)
    changes = apply_changes(company, body.model_dump(exclude_unset=True))
    if changes:
        record(db, request, user, "company.updated", "company", company.id, changes)
        db.flush()
    return company


@router.get("/roles")
def roles(db: Db, user: User = require("users:manage")) -> list[RoleOut]:
    return db.scalars(select(Role).where(Role.company_id == user.company_id).order_by(Role.id)).all()


@router.get("/users")
def users(db: Db, paging: Paging, user: User = require("users:manage")) -> PageOut[UserOut]:
    mine = User.company_id == user.company_id
    rows = db.scalars(select(User).where(mine).order_by(User.id).offset(paging.offset).limit(paging.size)).all()
    total = db.scalar(select(func.count()).select_from(User).where(mine))
    return PageOut(items=rows, total=total, page=paging.page, size=paging.size)


def _own_role(db: Db, user: User, role_id: int) -> Role:
    role = db.scalar(select(Role).where(Role.id == role_id, Role.company_id == user.company_id))
    if role is None:
        raise ApiError(422, "unknown_role", "This role does not exist.")
    return role


def _check_supplier(db: Db, user: User, role: Role, supplier_id: int | None) -> None:
    """A supplier's login needs its supplier, and nobody else may have one."""
    if role.name != SUPPLIER:
        if supplier_id is not None:
            raise ApiError(422, "supplier_not_allowed", "Only the role Supplier belongs to a supplier.", fields={"supplier_id": "Not for this role"})
    elif supplier_id is None:
        raise ApiError(422, "supplier_needed", "Choose which supplier this login is for.", fields={"supplier_id": "Needed"})
    else:
        owned(db, Supplier, user.company_id, supplier_id, "supplier_id", active=True)


@router.post("/users", status_code=201)
def add_user(body: UserIn, request: Request, db: Db, user: User = require("users:manage")) -> UserOut:
    role = _own_role(db, user, body.role_id)
    _check_supplier(db, user, role, body.supplier_id)
    new = accounts.create_user(db, user.company_id, role.id, body.full_name, body.email, body.password.get_secret_value(), body.supplier_id)
    record(db, request, user, "user.created", "user", new.id, {"role": [None, role.name]})
    db.flush()
    db.refresh(new)
    return new


@router.patch("/users/{user_id}")
def patch_user(user_id: int, body: UserPatch, request: Request, db: Db,
               user: User = require("users:manage")) -> UserOut:
    target = db.scalar(select(User).where(User.id == user_id, User.company_id == user.company_id))
    if target is None:
        raise ApiError(404, "not_found", "This user does not exist.")
    values = body.model_dump(exclude_unset=True)
    if values.keys() & {"role_id", "supplier_id"}:
        role = _own_role(db, user, values.get("role_id", target.role_id))
        if role.name != SUPPLIER:
            values.setdefault("supplier_id", None)          # the link ends with the role
        _check_supplier(db, user, role, values.get("supplier_id", target.supplier_id))
    access = {k for k in ("role_id", "supplier_id", "is_active") if k in values and values[k] != getattr(target, k)}
    if access:
        if target.id == user.id:
            raise ApiError(409, "own_access", "You cannot change your own role or disable yourself.")
        accounts.ensure_an_owner_remains(db, target)
    changes = apply_changes(target, values)
    if access:
        accounts.end_all_sessions(db, target)
    if changes:
        record(db, request, user, "user.updated", "user", target.id, changes)
        db.flush()
        db.refresh(target)
    return target


@router.get("/audit-logs")
def audit_logs(db: Db, paging: Paging, user: User = require("audit:read")) -> PageOut[AuditOut]:
    mine = AuditLog.company_id == user.company_id
    rows = db.execute(select(AuditLog, User.full_name).outerjoin(User, User.id == AuditLog.user_id).where(mine)
                      .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                      .offset(paging.offset).limit(paging.size)).all()
    items = [AuditOut(id=a.id, created_at=a.created_at, user_name=n, action=a.action, entity_type=a.entity_type,
                      entity_id=a.entity_id, changes=a.changes) for a, n in rows]
    total = db.scalar(select(func.count()).select_from(AuditLog).where(mine))
    return PageOut(items=items, total=total, page=paging.page, size=paging.size)
