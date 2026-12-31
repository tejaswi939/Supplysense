"""Shared column helpers.

Every business table has company_id and UNIQUE (company_id, id). Foreign keys between business tables include
company_id, so PostgreSQL itself refuses a row that points at another company's data.
"""
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from sqlalchemy import (BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Identity, MetaData,
                        Numeric, String, UniqueConstraint, func)
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

Money = Annotated[Decimal, mapped_column(Numeric(14, 2))]
Qty = Annotated[Decimal, mapped_column(Numeric(14, 3))]
Rate = Annotated[Decimal, mapped_column(Numeric(7, 4))]
Measure = Annotated[Decimal, mapped_column(Numeric(14, 6))]
Coord = Annotated[Decimal, mapped_column(Numeric(9, 6))]
Code = Annotated[str, mapped_column(String(50))]
Name = Annotated[str, mapped_column(String(200))]


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s", "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s", "fk": "fk_%(table_name)s_%(column_0_N_name)s",
        "pk": "pk_%(table_name)s"})
    type_annotation_map = {datetime: DateTime(timezone=True), int: BigInteger}


class Row:
    id: Mapped[int] = mapped_column(Identity(always=False), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Updated:
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Tenant(Row):
    @declared_attr
    def company_id(cls) -> Mapped[int]:
        return mapped_column(ForeignKey("companies.id"), index=True)


def tenant_args(*extra, refs: dict[str, str] | None = None) -> tuple:
    """Table args: UNIQUE (company_id, id) plus company-safe foreign keys {column: table}."""
    fks = [ForeignKeyConstraint(["company_id", col], [f"{table}.company_id", f"{table}.id"])
           for col, table in (refs or {}).items()]
    return (UniqueConstraint("company_id", "id"), *fks, *extra)


def check(name: str, sql: str) -> CheckConstraint:
    return CheckConstraint(sql, name=name)


def one_of(column: str, values: tuple[str, ...]) -> CheckConstraint:
    return CheckConstraint(f"{column} IN ({', '.join(repr(v) for v in values)})", name=f"{column}_allowed")
