from datetime import datetime
from decimal import Decimal
from typing import Annotated, ClassVar, Generic, TypeVar
from zoneinfo import available_timezones

from pydantic import (AfterValidator, BaseModel, ConfigDict, EmailStr, Field, SecretStr, StringConstraints,
                      field_validator, model_validator)

T = TypeVar("T")
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


def _strong(v: SecretStr) -> SecretStr:
    s = v.get_secret_value()
    if not 12 <= len(s) <= 128:
        raise ValueError("Use 12 to 128 characters")
    if len(set(s)) < 5:
        raise ValueError("Use more varied characters")
    return v


NewPassword = Annotated[SecretStr, AfterValidator(_strong)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")       # a misspelled field is an error, not silently ignored


class PartialInput(Input):
    """PATCH body. Fields named in `required` may be left out, but not set to null."""

    @model_validator(mode="after")
    def no_nulls(self):
        for f in getattr(type(self), "not_null", ()):
            if f in self.model_fields_set and getattr(self, f) is None:
                raise ValueError(f"{f} cannot be empty")
        return self


class Output(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PageOut(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    size: int


class RegisterIn(Input):
    company_name: ShortText
    full_name: ShortText
    email: EmailStr
    password: NewPassword


class LoginIn(Input):
    email: EmailStr
    password: Annotated[SecretStr, Field(max_length=128)]


class PasswordIn(Input):
    current_password: Annotated[SecretStr, Field(max_length=128)]
    new_password: NewPassword


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class CompanyOut(Output):
    id: int
    name: str
    gstin: str | None
    phone: str | None
    address: str | None
    timezone: str
    currency: str
    data_class: str
    order_cost: Decimal | None


class CompanyPatch(PartialInput):
    not_null: ClassVar = ("name", "timezone")
    name: ShortText | None = None
    gstin: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True)] | None = None
    phone: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9 -]{7,19}$")] | None = None
    address: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None
    timezone: str | None = None
    order_cost: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)] | None = None

    @field_validator("gstin")
    @classmethod
    def valid_gstin(cls, v):
        if v is None:
            return v
        import re
        if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]", v) or gstin_check_digit(v[:14]) != v[14]:
            raise ValueError("Not a valid GSTIN")
        return v

    @field_validator("timezone")
    @classmethod
    def known_zone(cls, v):
        if v is not None and v not in available_timezones():
            raise ValueError("Unknown time zone")
        return v


def gstin_check_digit(first14: str) -> str:
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    total = 0
    for i, c in enumerate(first14):
        product = chars.index(c) * (1 + i % 2)
        total += product // 36 + product % 36
    return chars[(36 - total % 36) % 36]


class RoleOut(Output):
    id: int
    name: str


class UserOut(Output):
    id: int
    email: str
    full_name: str
    role: RoleOut
    supplier: RoleOut | None                 # id and name; only for the role Supplier
    is_active: bool
    last_login_at: datetime | None


class MeOut(UserOut):
    company: CompanyOut
    permissions: list[str]


class UserIn(Input):
    full_name: ShortText
    email: EmailStr
    password: NewPassword
    role_id: int
    supplier_id: int | None = None


class UserPatch(PartialInput):
    not_null: ClassVar = ("full_name", "role_id", "is_active")
    full_name: ShortText | None = None
    role_id: int | None = None
    supplier_id: int | None = None
    is_active: bool | None = None


class AuditOut(BaseModel):
    id: int
    created_at: datetime
    user_name: str | None
    action: str
    entity_type: str
    entity_id: int | None
    changes: dict | None
