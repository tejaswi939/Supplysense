"""One error shape for the whole API: {"error": {"code", "message", "fields"?, "request_id"}}."""
import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError, TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException as StarletteHTTPException

from .db import sqlstate

log = logging.getLogger("supplysense.api")


# What each database rule means to the person filling in the form: constraint -> (field, message)
RULES = {
    "ck_products_stock_limits": ("max_stock", "The maximum cannot be below the minimum"),
    "ck_retailers_window_order": ("window_close", "Closing time must be after opening time"),
    "ck_batches_dates": ("expiry_date", "Expiry must be after manufacture"),
    "uq_categories_company_id_name": ("name", "This category already exists"),
    "uq_products_company_id_sku": ("sku", "This SKU is already in use"),
    "uq_warehouses_company_id_code": ("code", "This code is already in use"),
    "uq_suppliers_company_id_code": ("code", "This code is already in use"),
    "uq_retailers_company_id_code": ("code", "This code is already in use"),
    "uq_supplier_products_company_id_supplier_id_product_id": ("product_id", "This supplier already has this product"),
    "uq_sales_orders_company_id_external_ref": ("external_ref", "An order with this reference already exists"),
}


def broken_rule(exc: IntegrityError) -> dict[str, str] | None:
    args = getattr(exc.orig, "args", ())
    rule = RULES.get(args[0].get("n")) if args and isinstance(args[0], dict) else None
    return dict([rule]) if rule else None


class ApiError(HTTPException):
    def __init__(self, status: int, code: str, message: str, headers: dict | None = None,
                 fields: dict[str, str] | None = None):
        super().__init__(status, message, headers)
        self.code, self.fields = code, fields


def _body(request: Request, status: int, code: str, message: str, fields=None, headers=None) -> JSONResponse:
    error = {"code": code, "message": message, "request_id": getattr(request.state, "request_id", None)}
    if fields:
        error["fields"] = fields
    return JSONResponse({"error": error}, status, headers)


def install(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http(request: Request, exc: StarletteHTTPException):
        return _body(request, exc.status_code, getattr(exc, "code", "http_error"), str(exc.detail),
                     getattr(exc, "fields", None), headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        # the rejected value is left out: it may be a password
        fields = {".".join(str(p) for p in e["loc"][1:]) or "body": e["msg"].removeprefix("Value error, ")
                  for e in exc.errors()}
        return _body(request, 422, "validation_error", "Some fields are not valid.", fields)

    @app.exception_handler(IntegrityError)
    async def integrity(request: Request, exc: IntegrityError):
        state = sqlstate(exc.orig)
        log.warning("integrity error sqlstate=%s", state)
        code, message = {"23505": ("duplicate", "A record with these values already exists."),
                         "23503": ("invalid_reference", "This refers to a record that does not exist or is in use."),
                         }.get(state, ("constraint_violation", "The change breaks a data rule."))
        return _body(request, 409, code, message, broken_rule(exc))

    async def unavailable(request: Request, exc: Exception):
        log.error("database unavailable: %s", type(exc).__name__)
        return _body(request, 503, "database_unavailable", "The database is not reachable. Try again shortly.")

    app.add_exception_handler(OperationalError, unavailable)
    app.add_exception_handler(PoolTimeout, unavailable)

    @app.exception_handler(DBAPIError)
    async def dbapi(request: Request, exc: DBAPIError):
        if exc.connection_invalidated or sqlstate(exc.orig) is None:      # pg8000 reports a lost server as InterfaceError
            return await unavailable(request, exc)
        if sqlstate(exc.orig) == "57014":
            return _body(request, 503, "too_slow", "This took too long. Choose a shorter period or a smaller file.")
        log.error("database error sqlstate=%s", sqlstate(exc.orig))
        return _body(request, 500, "internal_error", "Something went wrong on our side.")
