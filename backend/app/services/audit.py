from fastapi import Request
from sqlalchemy.orm import Session

from ..models import AuditLog, User


def record(db: Session, request: Request | None, user: User, action: str, entity: str, entity_id: int | None = None,
           changes: dict | None = None) -> None:
    """Adds an audit row to the current transaction, so it is saved only if the change itself is."""
    db.add(AuditLog(company_id=user.company_id, user_id=user.id, action=action, entity_type=entity, entity_id=entity_id,
                    changes=changes, request_id=getattr(request.state, "request_id", None) if request else None))


def apply_changes(row, values: dict) -> dict:
    """Set attributes and return {field: [old, new]} for those that really changed."""
    out = {}
    for k, v in values.items():
        old = getattr(row, k)
        if old != v:
            out[k] = [old if isinstance(old, (int, bool, type(None))) else str(old),
                      v if isinstance(v, (int, bool, type(None))) else str(v)]
            setattr(row, k, v)
    return out
