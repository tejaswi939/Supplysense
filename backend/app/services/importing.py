"""File imports. A file is saved completely or not at all; a preview runs the same code and then undoes it."""
from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import Field, ValidationError, model_validator
from sqlalchemy import insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..api.catalog import (Category, Product, ProductIn, Retailer, RetailerIn, Supplier, SupplierIn, Warehouse, patch_of)
from ..api.fields import Code, Limit, Money, Quantity, Rate
from ..api.schemas import Input
from ..core.errors import ApiError, broken_rule
from ..models import Batch, InventoryTransaction, SalesOrder, SalesOrderItem, User
from . import stock
from .orders import next_number
from .tabular import day, number, rate, read

C = lambda name, required=False, help="": {"name": name, "required": required, "help": help}  # noqa: E731
RATE = "0.05 or 5%"
DATE = "DD-MM-YYYY or YYYY-MM-DD"
PLACE = [C("city"), C("state"), C("latitude"), C("longitude")]
KINDS = {
    "products": {"permission": "catalog:write", "label": "Products", "about": "A known SKU is updated, a new one is added. "
                 "Empty cells leave the current value as it is.", "columns": [
        C("sku", True), C("name", True), C("category", True, "Added if it is new"), C("gst_rate", True, RATE),
        C("purchase_cost", True), C("selling_price", True, "Before GST"), C("unit"), C("weight_kg"), C("volume_m3"),
        C("shelf_life_days"), C("min_stock"), C("max_stock")]},
    "retailers": {"permission": "catalog:write", "label": "Retailers", "about": "A known code is updated, a new one is added.",
                  "columns": [C("code", True), C("name", True), C("segment"), C("warehouse_code"), C("phone"), *PLACE,
                              C("window_open", help="24-hour time, 09:30"), C("window_close", help="24-hour time, 18:00")]},
    "suppliers": {"permission": "catalog:write", "label": "Suppliers", "about": "A known code is updated, a new one is added.",
                  "columns": [C("code", True), C("name", True), C("city"), C("state"), C("phone"), C("email")]},
    "stock": {"permission": "inventory:write", "label": "Opening stock", "about": "Records the stock you start with. Each "
              "product, warehouse and batch can be opened once, so importing a file twice changes nothing.", "columns": [
        C("warehouse_code", True), C("sku", True), C("quantity", True), C("batch_code", help="Needed if the product expires"),
        C("expiry_date", help=DATE), C("manufacture_date", help=DATE), C("unit_cost")]},
    "sales": {"permission": "sales:write", "label": "Sales history", "about": "Past sales, one row per product and order. They "
              "feed the analysis and forecasts and do not change current stock. Orders already imported are skipped.",
              "columns": [C("order_number", True), C("order_date", True, DATE), C("retailer_code", True),
                          C("warehouse_code", help="Empty: the retailer's warehouse"), C("sku", True),
                          C("quantity", True, "Quantity supplied"), C("quantity_ordered", help="If more was asked for"),
                          C("unit_price", True, "Before GST"), C("discount_rate", help=RATE),
                          C("gst_rate", help=RATE + ". Empty: the product's rate"),
                          C("unit_cost", help="What one unit cost you. Needed for profit")]},
}
CONVERT = {**dict.fromkeys(("order_date", "expiry_date", "manufacture_date"), day),
           **dict.fromkeys(("gst_rate", "discount_rate"), rate),
           **dict.fromkeys(("purchase_cost", "selling_price", "weight_kg", "volume_m3", "shelf_life_days", "min_stock",
                            "max_stock", "quantity", "quantity_ordered", "unit_cost", "unit_price", "latitude", "longitude"),
                           number)}


class StockRow(Input):
    warehouse_code: Code
    sku: Code
    quantity: Quantity
    batch_code: Code | None = None
    expiry_date: date | None = None
    manufacture_date: date | None = None
    unit_cost: Money | None = None


class SalesRow(Input):
    order_number: Code
    order_date: date
    retailer_code: Code
    warehouse_code: Code | None = None
    sku: Code
    quantity: Limit
    quantity_ordered: Annotated[Decimal, Field(gt=0, max_digits=11, decimal_places=3)] | None = None
    unit_price: Money
    discount_rate: Rate = Decimal(0)
    gst_rate: Rate | None = None
    unit_cost: Money | None = None

    @model_validator(mode="after")
    def supplied_within_ordered(self):
        if self.quantity > (self.quantity_ordered or self.quantity) or not (self.quantity or self.quantity_ordered):
            raise ValueError("The quantity must be above zero and not above the quantity ordered")
        return self


class Result:
    def __init__(self, rows: int):
        self.rows, self.created, self.updated, self.skipped, self.errors, self.notes = rows, 0, 0, 0, [], []

    def error(self, line: int, message: str, column: str | None = None):
        self.errors.append({"row": line, "column": column, "message": message})


def _parse(model, line: int, cells: dict, out: Result):
    ok = True
    for name, convert in CONVERT.items():
        if name in cells:
            try:
                cells[name] = convert(cells[name])
            except ValueError as e:
                out.error(line, str(e), name)
                ok = False
    if not ok:
        return None
    try:
        return model.model_validate(cells)
    except ValidationError as e:
        for p in e.errors():
            out.error(line, p["msg"].removeprefix("Value error, "), str(p["loc"][0]) if p["loc"] else None)
        return None


def _codes(db: Session, model, company: int, column: str = "code") -> dict:
    return {getattr(r, column): r for r in db.scalars(select(model).where(model.company_id == company))}


GROUP = 500


def _write(db: Session, model, group: list, out: Result) -> None:
    """Save (line, id or None, values) together. If the database refuses, save one by one to find the wrong rows."""
    try:
        with db.begin_nested():
            if new := [v for _, row_id, v in group if row_id is None]:
                db.execute(insert(model).returning(model.id), new).all()
            for _, row_id, values in group:
                if row_id is not None:
                    db.execute(update(model).where(model.id == row_id).values(**values)
                               .execution_options(synchronize_session=False))
    except IntegrityError as e:
        if len(group) > 1:
            for row in group:
                _write(db, model, [row], out)
            return
        for column, message in (broken_rule(e) or {None: "Breaks a data rule"}).items():
            out.error(group[0][0], message, column)
        return
    out.created += sum(row_id is None for _, row_id, _ in group)
    out.updated += sum(row_id is not None for _, row_id, _ in group)


def _records(db: Session, user: User, rows, out: Result, model, form, key: str, refs: dict, categories=False) -> None:
    """Add or update products, retailers or suppliers. `refs`: file column -> (field, {code: row})."""
    company, known = user.company_id, _codes(db, model, user.company_id, key)
    patch, seen, new_categories, ready = patch_of(form), {}, [], []
    groups = {c.name: c for c in db.scalars(select(Category).where(Category.company_id == company))} if categories else {}
    lower = {n.lower(): c for n, c in groups.items()}
    for line, cells in rows:
        code = cells.get(key)
        if code in seen:
            out.error(line, f"Repeats row {seen[code]}", key)
            continue
        seen[code] = line
        cells, failed = dict(cells), False
        for column, (field, options) in refs.items():
            if column in cells:
                found = options.get(cells.pop(column))
                if found is None:
                    out.error(line, "Not found", column)
                    failed = True
                else:
                    cells[field] = found.id
        group = cells.pop("category", None) if categories else None
        if group:
            if len(group) > 100:
                out.error(line, "At most 100 characters", "category")
                continue
            if group.lower() not in lower:
                lower[group.lower()] = category = Category(company_id=company, name=group)
                db.add(category)
                db.flush()
                new_categories.append(group)
            cells["category_id"] = lower[group.lower()].id
        elif categories and code not in known:
            out.error(line, "Needed for a new product", "category")
            continue
        if failed:
            continue
        old = known.get(code)
        body = _parse(patch if old else form, line, cells, out)
        if body is None:
            continue
        if old:
            values = {k: v for k, v in body.model_dump(exclude_unset=True).items() if getattr(old, k) != v}
            if values:
                ready.append((line, old.id, values))
            else:
                out.skipped += 1
        else:
            ready.append((line, None, {"company_id": company, **body.model_dump()}))
    for start in range(0, len(ready), GROUP):
        _write(db, model, ready[start:start + GROUP], out)
    if new_categories:
        out.notes.append("New categories: " + ", ".join(new_categories[:20]) + ("…" if len(new_categories) > 20 else ""))


def _stock(db: Session, user: User, rows, out: Result) -> None:
    """Same rules as recording opening stock by hand, checked in memory and written together."""
    company, day = user.company_id, stock.today(user.company)
    warehouses = {w.code: w for w in db.scalars(select(Warehouse).where(Warehouse.company_id == company)
                                                .order_by(Warehouse.id).with_for_update())}
    products = _codes(db, Product, company, "sku")
    batches = {(b.product_id, b.code): b for b in db.scalars(select(Batch).where(Batch.company_id == company))}
    T = InventoryTransaction
    opened = set(db.execute(select(T.warehouse_id, T.product_id, T.batch_id).where(T.company_id == company,
                                                                                  T.txn_type == "OPENING")).tuples())
    new, moves, used, unsized = {}, [], {}, set()
    for line, cells in rows:
        r = _parse(StockRow, line, dict(cells), out)
        if r is None:
            continue
        w, p = warehouses.get(r.warehouse_code), products.get(r.sku)
        if w is None or p is None or not (w.is_active and p.is_active):
            wrong = w is None or not w.is_active
            out.error(line, "Not found" if (w if wrong else p) is None else "Switched off", "warehouse_code" if wrong else "sku")
            continue
        key = (p.id, r.batch_code)
        old = batches.get(key)
        known = (old.manufacture_date, old.expiry_date) if old else new.get(key)
        try:
            place = (w.id, p.id, old.id if old else None if r.batch_code is None else r.batch_code)
            if place in opened:
                if old or r.batch_code is None:
                    out.skipped += 1
                else:
                    out.error(line, "This product and batch is already in the file", "sku")
                continue
            stock.check_batch(p, known, r.batch_code, r.manufacture_date, r.expiry_date, day)
            if w.id not in used:
                used[w.id] = stock.used_space(db, w.id)
            used[w.id] = stock.check_space(w, used[w.id], p, r.quantity)
        except ApiError as e:
            out.error(line, str(e.detail), next(iter(e.fields or {}), None))
            continue
        opened.add(place)
        if r.batch_code and known is None:
            new[key] = (r.manufacture_date, r.expiry_date)
        if p.volume_m3 is None:
            unsized.add(p.sku)
        moves.append((w.id, p.id, r))
    out.created = len(moves)
    if unsized:
        out.notes.append(f"{len(unsized)} products have no volume, so warehouse space was not checked for them")
    if out.errors or not moves:
        return
    ids = {k: b.id for k, b in batches.items()}
    if new:
        ids |= {(p, c): i for i, p, c in db.execute(insert(Batch).returning(Batch.id, Batch.product_id, Batch.code), [
            dict(company_id=company, product_id=p, code=c, manufacture_date=m, expiry_date=e) for (p, c), (m, e) in new.items()])}
    db.execute(insert(T).returning(T.id), [
        dict(company_id=company, user_id=user.id, txn_date=day, warehouse_id=w, product_id=p, batch_id=(b := ids.get((p, r.batch_code))),
             txn_type="OPENING", quantity=r.quantity, unit_cost=r.unit_cost, note="Imported opening stock",
             idempotency_key=stock.opening_key(w, p, b)) for w, p, r in moves]).all()


def _sales(db: Session, user: User, rows, out: Result) -> None:
    company, last = user.company_id, stock.today(user.company)
    warehouses, products = _codes(db, Warehouse, company), _codes(db, Product, company, "sku")
    retailers = _codes(db, Retailer, company)
    known = set(db.scalars(select(SalesOrder.external_ref).where(SalesOrder.company_id == company,
                                                                 SalesOrder.external_ref.is_not(None))))
    heads, items, skipped = {}, {}, set()
    for line, cells in rows:
        r = _parse(SalesRow, line, dict(cells), out)
        if r is None:
            continue
        shop, product = retailers.get(r.retailer_code), products.get(r.sku)
        if shop is None or product is None:
            out.error(line, "Not found", "retailer_code" if shop is None else "sku")
            continue
        if r.warehouse_code and r.warehouse_code not in warehouses:
            out.error(line, "Not found", "warehouse_code")
            continue
        warehouse = warehouses[r.warehouse_code].id if r.warehouse_code else shop.warehouse_id
        if warehouse is None:
            out.error(line, "This retailer has no warehouse, so name one", "warehouse_code")
            continue
        if r.order_date > last:
            out.error(line, "In the future", "order_date")
            continue
        if r.order_number in known:
            skipped.add(r.order_number)
            continue
        head = (r.order_date, shop.id, warehouse)
        if heads.setdefault(r.order_number, head) != head:
            out.error(line, "Date, retailer or warehouse differs from the other rows of this order", "order_number")
            continue
        if (r.order_number, product.id) in items:
            out.error(line, "This product is already in this order", "sku")
            continue
        items[r.order_number, product.id] = dict(
            company_id=company, product_id=product.id, qty_ordered=r.quantity_ordered or r.quantity, qty_fulfilled=r.quantity,
            unit_price=r.unit_price, discount_rate=r.discount_rate, gst_rate=product.gst_rate if r.gst_rate is None else r.gst_rate,
            unit_cost=r.unit_cost)
    out.skipped, out.created = len(skipped), len(heads)
    if out.errors or not heads:
        return
    ids = dict(db.execute(insert(SalesOrder).returning(SalesOrder.external_ref, SalesOrder.id), [
        dict(company_id=company, number=next_number(db, company, "IM"), external_ref=ref, order_date=d, retailer_id=shop,
             warehouse_id=w, status="delivered", source="import") for ref, (d, shop, w) in heads.items()]).all())
    # returning() makes SQLAlchemy send many rows per statement; without it this driver sends one at a time
    db.execute(insert(SalesOrderItem).returning(SalesOrderItem.id), [v | {"order_id": ids[ref]} for (ref, _), v in items.items()]).all()
    refresh_statistics(db)


def refresh_statistics(db: Session) -> None:
    """After a large load PostgreSQL still plans for the old, small tables; one report took 46 s instead of 1 s."""
    db.execute(text("ANALYZE sales_orders, sales_order_items, sales_returns"))


def run(db: Session, user: User, kind: str, filename: str, data: bytes, dry_run: bool) -> dict:
    columns = KINDS[kind]["columns"]
    head, rows = read(filename, data)
    names = {c["name"] for c in columns}
    if missing := [c["name"] for c in columns if c["required"] and c["name"] not in head]:
        raise ApiError(422, "missing_columns", "Missing columns: " + ", ".join(missing) + ".")
    out = Result(len(rows))
    if extra := [h for h in head if h not in names]:
        out.notes.append("Ignored columns: " + ", ".join(extra[:20]))
    rows = [(n, {k: v for k, v in cells.items() if k in names}) for n, cells in rows]
    point = db.begin_nested()
    if kind == "products":
        _records(db, user, rows, out, Product, ProductIn, "sku", {}, categories=True)
    elif kind == "retailers":
        _records(db, user, rows, out, Retailer, RetailerIn, "code",
                 {"warehouse_code": ("warehouse_id", _codes(db, Warehouse, user.company_id))})
    elif kind == "suppliers":
        _records(db, user, rows, out, Supplier, SupplierIn, "code", {})
    else:
        {"stock": _stock, "sales": _sales}[kind](db, user, rows, out)
    saved = not dry_run and not out.errors
    point.commit() if saved else point.rollback()
    return {"kind": kind, "saved": saved, "rows": out.rows, "created": out.created, "updated": out.updated,
            "skipped": out.skipped, "error_count": len(out.errors), "errors": sorted(out.errors, key=lambda e: e["row"])[:200], "notes": out.notes}
