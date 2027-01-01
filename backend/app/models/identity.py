from datetime import datetime

from sqlalchemy import BigInteger, Column, ForeignKey, Index, String, Table, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, Money, Name, Row, Tenant, Updated, check, one_of, tenant_args

role_permissions = Table(
    "role_permissions", Base.metadata,
    Column("role_id", BigInteger, ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    Column("permission_code", String(60), ForeignKey("permissions.code", ondelete="CASCADE"), primary_key=True))


class Company(Row, Updated, Base):
    __tablename__ = "companies"
    __table_args__ = (one_of("data_class", ("actual", "synthetic")), check("order_cost_positive", "order_cost > 0"))
    name: Mapped[Name]
    gstin: Mapped[str | None] = mapped_column(String(15), unique=True)
    phone: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(String(500))
    timezone: Mapped[str] = mapped_column(String(50), server_default="Asia/Kolkata")
    currency: Mapped[str] = mapped_column(String(3), server_default="INR")
    data_class: Mapped[str] = mapped_column(String(10), server_default="actual")   # never mixed within a company
    routing: Mapped[dict | None] = mapped_column(JSONB)                             # last used settings for planning deliveries
    replenishment: Mapped[dict | None] = mapped_column(JSONB)                       # settings of the last calculation
    order_cost: Mapped[Money | None]                       # work and paperwork of placing one purchase order
    alerts_checked_at: Mapped[datetime | None]


class Permission(Base):
    __tablename__ = "permissions"
    code: Mapped[str] = mapped_column(String(60), primary_key=True)
    description: Mapped[str] = mapped_column(String(200))


class Role(Tenant, Base):
    __tablename__ = "roles"
    __table_args__ = tenant_args(UniqueConstraint("company_id", "name"))
    name: Mapped[str] = mapped_column(String(60))
    is_system: Mapped[bool] = mapped_column(server_default=text("false"))
    permissions: Mapped[list[Permission]] = relationship(secondary=role_permissions, lazy="selectin",
                                                         order_by=Permission.code)


class User(Tenant, Updated, Base):
    __tablename__ = "users"
    __table_args__ = tenant_args(Index("uq_users_email_lower", func.lower(text("email")), unique=True),
                                 refs={"role_id": "roles", "supplier_id": "suppliers"})
    email: Mapped[str] = mapped_column(String(254))
    full_name: Mapped[Name]
    password_hash: Mapped[str] = mapped_column(String(200))
    role_id: Mapped[int]
    supplier_id: Mapped[int | None]                                    # only for the role Supplier
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    token_version: Mapped[int] = mapped_column(server_default="0")      # raising it ends every session
    failed_logins: Mapped[int] = mapped_column(server_default="0")
    locked_until: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    company: Mapped[Company] = relationship(lazy="joined", innerjoin=True, viewonly=True,
                                            primaryjoin="User.company_id == Company.id", foreign_keys="User.company_id")
    role: Mapped[Role] = relationship(lazy="joined", innerjoin=True, viewonly=True,
                                      primaryjoin="User.role_id == Role.id", foreign_keys="User.role_id")
    supplier: Mapped["Supplier | None"] = relationship("Supplier", lazy="joined", viewonly=True,
                                                       primaryjoin="User.supplier_id == Supplier.id", foreign_keys="User.supplier_id")


class RefreshToken(Row, Base):
    __tablename__ = "refresh_tokens"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    family: Mapped[str] = mapped_column(String(32), index=True)          # one login; all rotated tokens share it
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class AuditLog(Tenant, Base):
    """Append-only: a trigger blocks UPDATE and DELETE."""
    __tablename__ = "audit_logs"
    __table_args__ = tenant_args(Index("ix_audit_logs_company_time", "company_id", text("created_at DESC")),
                                 refs={"user_id": "users"})
    user_id: Mapped[int | None]
    action: Mapped[str] = mapped_column(String(60))
    entity_type: Mapped[str] = mapped_column(String(60))
    entity_id: Mapped[int | None]
    changes: Mapped[dict | None] = mapped_column(JSONB)
    request_id: Mapped[str | None] = mapped_column(String(64))
