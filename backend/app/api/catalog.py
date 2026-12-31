"""Products, categories, warehouses, suppliers and retailers. All follow one pattern, defined by `resource`."""
from datetime import time
from decimal import Decimal
from typing import Annotated, ClassVar, Literal

from fastapi import APIRouter, Query, Request
from pydantic import EmailStr, Field, create_model
from sqlalchemy import exists, func, or_, select

from ..core.errors import ApiError
from ..models import (Category, DeliveryRoute, Driver, Product, Retailer, Supplier, SupplierProduct, User, Vehicle, Warehouse, WarehouseInventory)
from ..services.audit import apply_changes, record
from .deps import Db, PathId, permissions_of, require
from .fields import Code, Days, Id, Latitude, Limit, Longitude, Money, Phone, Quantity, Rate, Size, Text
from .schemas import Input, Output, PageOut, PartialInput

router = APIRouter(tags=["catalog"])


class CategoryIn(Input):
    name: Text(100)


class CategoryOut(Output):
    id: int
    name: str


class ProductIn(Input):
    sku: Code
    name: Text(200)
    category_id: Id
    unit: Text(20) = "unit"
    gst_rate: Rate
    purchase_cost: Money
    selling_price: Money
    weight_kg: Size | None = None
    volume_m3: Size | None = None
    shelf_life_days: Annotated[int, Field(ge=1, le=36500)] | None = None
    min_stock: Limit | None = None
    max_stock: Limit | None = None


class ProductOut(Output):
    id: int
    sku: str
    name: str
    category_id: int
    category_name: str
    unit: str
    gst_rate: Decimal
    purchase_cost: Decimal | None
    selling_price: Decimal
    weight_kg: Decimal | None
    volume_m3: Decimal | None
    shelf_life_days: int | None
    min_stock: Decimal | None
    max_stock: Decimal | None
    is_active: bool


class PlaceIn(Input):
    city: Text(100) | None = None
    state: Text(10) | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None


class WarehouseIn(PlaceIn):
    code: Code
    name: Text(200)
    capacity_m3: Size
    holding_rate_annual: Rate | None = None


class WarehouseOut(Output):
    id: int
    code: str
    name: str
    city: str | None
    state: str | None
    latitude: Decimal | None
    longitude: Decimal | None
    capacity_m3: Decimal
    used_m3: Decimal
    holding_rate_annual: Decimal | None
    is_active: bool


class SupplierIn(Input):
    code: Code
    name: Text(200)
    city: Text(100) | None = None
    state: Text(10) | None = None
    phone: Phone | None = None
    email: EmailStr | None = None


class SupplierOut(Output):
    id: int
    code: str
    name: str
    city: str | None
    state: str | None
    phone: str | None
    email: str | None
    is_active: bool


class SupplierProductIn(Input):
    supplier_id: Id
    product_id: Id
    unit_cost: Money
    min_order_qty: Quantity
    lead_time_mean_days: Annotated[Days, Field(gt=0)] | None = None
    lead_time_std_days: Days | None = None


class SupplierProductOut(Output):
    id: int
    supplier_id: int
    supplier_name: str
    product_id: int
    product_sku: str
    product_name: str
    unit_cost: Decimal | None
    min_order_qty: Decimal
    lead_time_mean_days: Decimal | None
    lead_time_std_days: Decimal | None
    is_active: bool


class RetailerIn(PlaceIn):
    code: Code
    name: Text(200)
    segment: Text(50) | None = None
    warehouse_id: Id | None = None
    phone: Phone | None = None
    window_open: time | None = None
    window_close: time | None = None


class RetailerOut(Output):
    id: int
    code: str
    name: str
    segment: str | None
    warehouse_id: int | None
    warehouse_name: str | None
    city: str | None
    state: str | None
    latitude: Decimal | None
    longitude: Decimal | None
    phone: str | None
    window_open: time | None
    window_close: time | None
    is_active: bool


class VehicleIn(Input):
    code: Code
    warehouse_id: Id
    vehicle_type: Text(50)
    capacity_kg: Size
    capacity_m3: Size
    fuel_type: Literal["diesel", "petrol", "cng", "electric"]
    km_per_litre: Annotated[Decimal, Field(gt=0, max_digits=7, decimal_places=4)]      # per kg for cng, per kWh for electric
    fixed_cost_per_trip: Money = Decimal(0)


class VehicleOut(Output):
    id: int
    code: str
    warehouse_id: int
    warehouse_name: str
    vehicle_type: str
    capacity_kg: Decimal
    capacity_m3: Decimal
    fuel_type: str
    km_per_litre: Decimal
    fixed_cost_per_trip: Decimal | None
    is_active: bool


class DriverIn(Input):
    code: Code
    name: Text(200)
    warehouse_id: Id
    phone: Phone | None = None
    cost_per_trip: Money = Decimal(0)


class DriverOut(Output):
    id: int
    code: str
    name: str
    warehouse_id: int
    warehouse_name: str
    phone: str | None
    cost_per_trip: Decimal | None
    is_active: bool


def patch_of(model: type[Input], active: bool = True) -> type[PartialInput]:
    """Same rules as the create form, but every field may be left out."""
    fields = {n: (f.annotation if not f.metadata else Annotated[f.annotation, *f.metadata], f)
              for n, f in model.model_fields.items()}
    optional = {n: (t | None, None) for n, (t, _) in fields.items()}
    must = tuple(n for n, f in model.model_fields.items() if f.is_required() or f.default is not None)
    if active:
        optional["is_active"], must = (bool | None, None), (*must, "is_active")
    base = type("Base" + model.__name__, (PartialInput,), {"not_null": must, "__annotations__": {"not_null": ClassVar}})
    return create_model(model.__name__.removesuffix("In") + "Patch", __base__=base, **optional)


def check_refs(db, company_id: int, refs: dict, values: dict) -> None:
    """The database also refuses these; this names the field."""
    for field, model in refs.items():
        if values.get(field) is not None:
            ok = select(model.id).where(model.id == values[field], model.company_id == company_id)
            if db.scalar(ok) is None:
                raise ApiError(422, "unknown_reference", "A selected record does not exist.",
                               fields={field: "This record does not exist"})


COSTS = ("purchase_cost", "unit_cost", "expected_cost", "net", "gst", "total")
TRIP_COSTS = ("fixed_cost_per_trip", "cost_per_trip", "fuel_cost", "total_cost")


def hide_costs(row: dict, user: User) -> dict:
    """Purchase costs are only for roles that may see costs and profit."""
    may = permissions_of(user)
    if "analytics:read" not in may:
        for c in COSTS if "logistics:write" in may else COSTS + TRIP_COSTS:      # planners of trips enter their costs
            if c in row:
                row[c] = None
    return row


def resource(path: str, label: str, model, body_in, out, *, search=(), order, filters: dict | None = None,
             refs: dict | None = None, extra: dict | None = None, joins=(), guard=None,
             area="catalog"):
    filters, refs, extra = filters or {}, refs or {}, extra or {}
    active = hasattr(model, "is_active")
    patch_in = patch_of(body_in, active)
    extra_fields = {f: (Id | None, None) for f in filters}
    if active:
        extra_fields["is_active"] = (bool | None, None)
    query_in = create_model(label.title().replace(" ", "") + "Query", __base__=Input, q=(Annotated[str, Field(max_length=100)], ""),
                            page=(Annotated[int, Field(ge=1, le=100_000)], 1),
                            size=(Annotated[int, Field(ge=1, le=200)], 25), **extra_fields)
    entity = label.replace(" ", "_")

    def rows(db, user, *where):
        stmt = select(model, *[e.label(n) for n, e in extra.items()])
        for target, on in joins:
            stmt = stmt.outerjoin(target, on)
        return stmt.where(model.company_id == user.company_id, *where)

    def view(row, user):
        data = {c.key: getattr(row[0], c.key) for c in model.__table__.columns} | {n: getattr(row, n) for n in extra}
        return out.model_validate(hide_costs(data, user))

    def one(db, user, row_id):
        row = db.execute(rows(db, user, model.id == row_id).execution_options(populate_existing=True)).first()
        if row is None:
            raise ApiError(404, "not_found", f"This {label} does not exist.")
        return row

    @router.get(path, name=f"list {label}")
    def index(db: Db, query: Annotated[query_in, Query()], user: User = require(f"{area}:read")) -> PageOut[out]:
        where = [getattr(model, f) == v for f in extra_fields if (v := getattr(query, f)) is not None]
        if query.q.strip():
            where.append(or_(*[c.icontains(query.q.strip(), autoescape=True) for c in search]))
        stmt = rows(db, user, *where)
        total = db.scalar(select(func.count()).select_from(stmt.with_only_columns(model.id).order_by(None).subquery()))
        found = db.execute(stmt.order_by(*order).offset((query.page - 1) * query.size).limit(query.size)).all()
        return PageOut(items=[view(r, user) for r in found], total=total, page=query.page, size=query.size)

    @router.get(path + "/{row_id}", name=f"get {label}")
    def get(row_id: PathId, db: Db, user: User = require(f"{area}:read")) -> out:
        return view(one(db, user, row_id), user)

    @router.post(path, status_code=201, name=f"add {label}")
    def add(body: body_in, request: Request, db: Db, user: User = require(f"{area}:write")) -> out:
        values = body.model_dump()
        check_refs(db, user.company_id, refs, values)
        row = model(company_id=user.company_id, **values)
        db.add(row)
        db.flush()
        record(db, request, user, f"{entity}.created", entity, row.id)
        db.flush()
        return view(one(db, user, row.id), user)

    @router.patch(path + "/{row_id}", name=f"change {label}")
    def change(row_id: PathId, body: patch_in, request: Request, db: Db, user: User = require(f"{area}:write")) -> out:
        row = one(db, user, row_id)[0]
        values = body.model_dump(exclude_unset=True)
        check_refs(db, user.company_id, refs, values)
        if guard:
            guard(db, row, values)
        changes = apply_changes(row, values)
        if changes:
            record(db, request, user, f"{entity}.updated", entity, row.id, changes)
            db.flush()
        return view(one(db, user, row_id), user)


def used_m3(warehouse_id):
    """Space taken by stock whose product volume is known."""
    return (select(func.coalesce(func.sum((WarehouseInventory.on_hand + WarehouseInventory.damaged) * Product.volume_m3), 0))
            .select_from(WarehouseInventory).join(Product, Product.id == WarehouseInventory.product_id)
            .where(WarehouseInventory.warehouse_id == warehouse_id).correlate(Warehouse).scalar_subquery())


def keep_warehouse_with_stock(db, row, values):
    if values.get("is_active") is False and row.is_active:
        stock = select(WarehouseInventory.id).where(WarehouseInventory.warehouse_id == row.id,
                                                    WarehouseInventory.on_hand + WarehouseInventory.damaged > 0)
        if db.scalar(select(exists(stock))):
            raise ApiError(409, "warehouse_has_stock", "This warehouse still holds stock. Move or write it off first.")


def keep_supplier_and_product(db, row, values):
    for f in ("supplier_id", "product_id"):
        if f in values and values[f] != getattr(row, f):
            raise ApiError(422, "fixed_field", "The supplier and product of a price cannot be changed.")


def keep_while_on_route(column):
    def guard(db, row, values):
        leaves = values.get("is_active") is False or values.get("warehouse_id", row.warehouse_id) != row.warehouse_id
        if leaves and (n := db.scalar(select(DeliveryRoute.number).where(column == row.id, DeliveryRoute.status.in_(("planned", "dispatched"))).limit(1))):
            raise ApiError(409, "on_route", f"Still planned for route {n}. Finish or cancel the route first.")
    return guard


resource("/categories", "category", Category, CategoryIn, CategoryOut, search=[Category.name], order=[Category.name])
resource("/products", "product", Product, ProductIn, ProductOut, search=[Product.sku, Product.name],
         order=[Product.name, Product.id], filters={"category_id": 1}, refs={"category_id": Category},
         extra={"category_name": Category.name}, joins=[(Category, Category.id == Product.category_id)])
resource("/warehouses", "warehouse", Warehouse, WarehouseIn, WarehouseOut, search=[Warehouse.code, Warehouse.name, Warehouse.city],
         order=[Warehouse.code], extra={"used_m3": used_m3(Warehouse.id)}, guard=keep_warehouse_with_stock)
resource("/suppliers", "supplier", Supplier, SupplierIn, SupplierOut, search=[Supplier.code, Supplier.name, Supplier.city],
         order=[Supplier.name, Supplier.id])
resource("/supplier-products", "supplier product", SupplierProduct, SupplierProductIn, SupplierProductOut,
         search=[Product.sku, Product.name], order=[Product.name, SupplierProduct.id],
         filters={"supplier_id": 1, "product_id": 1}, refs={"supplier_id": Supplier, "product_id": Product},
         extra={"supplier_name": Supplier.name, "product_sku": Product.sku, "product_name": Product.name},
         joins=[(Supplier, Supplier.id == SupplierProduct.supplier_id), (Product, Product.id == SupplierProduct.product_id)],
         guard=keep_supplier_and_product)
resource("/retailers", "retailer", Retailer, RetailerIn, RetailerOut, search=[Retailer.code, Retailer.name, Retailer.city],
         order=[Retailer.name, Retailer.id], filters={"warehouse_id": 1}, refs={"warehouse_id": Warehouse},
         extra={"warehouse_name": Warehouse.name}, joins=[(Warehouse, Warehouse.id == Retailer.warehouse_id)])

for path, label, model, body, out, search in (
        ("/vehicles", "vehicle", Vehicle, VehicleIn, VehicleOut, [Vehicle.code, Vehicle.vehicle_type]),
        ("/drivers", "driver", Driver, DriverIn, DriverOut, [Driver.code, Driver.name])):
    resource(path, label, model, body, out, search=search, order=[model.code], filters={"warehouse_id": 1}, area="logistics",
             refs={"warehouse_id": Warehouse}, extra={"warehouse_name": Warehouse.name},
             joins=[(Warehouse, Warehouse.id == model.warehouse_id)], guard=keep_while_on_route(getattr(DeliveryRoute, f"{label}_id")))


@router.delete("/categories/{row_id}", status_code=204)
def delete_category(row_id: PathId, request: Request, db: Db, user: User = require("catalog:write")) -> None:
    """Only an unused category can be deleted. Everything else is switched off instead, to keep history readable."""
    row = db.scalar(select(Category).where(Category.id == row_id, Category.company_id == user.company_id))
    if row is None:
        raise ApiError(404, "not_found", "This category does not exist.")
    if db.scalar(select(exists(select(Product.id).where(Product.category_id == row_id)))):
        raise ApiError(409, "category_in_use", "Products still use this category.")
    record(db, request, user, "category.deleted", "category", row.id, {"name": [row.name, None]})
    db.delete(row)
    db.flush()
