"""Stock movements. Every change is one ledger row; a database trigger applies it to the balance."""
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..models import Batch, InventoryTransaction, Product, User, Warehouse, WarehouseInventory

KINDS = {"opening": "OPENING", "receipt": "PURCHASE_RECEIPT", "adjustment": "ADJUSTMENT", "damage": "DAMAGE",
         "expiry": "EXPIRY", "dispose": "ADJUSTMENT"}


def today(company) -> date:
    return datetime.now(ZoneInfo(company.timezone)).date()


def owned(db: Session, model, company_id: int, row_id: int, field: str, active: bool = False, lock: bool = False):
    stmt = select(model).where(model.id == row_id, model.company_id == company_id)
    row = db.scalar(stmt.with_for_update() if lock else stmt)
    problem = "This record does not exist" if row is None else "This record is switched off" if active and not row.is_active else None
    if problem:
        raise ApiError(422, "unknown_reference", f"{field.removesuffix('_id').capitalize()}: {problem.lower()}.",
                       fields={field: problem})
    return row


def check_batch(product: Product, known: tuple | None, code: str | None, made: date | None, expiry: date | None,
                day: date) -> None:
    """Rules for incoming stock. `known`: (manufacture, expiry) if this batch is already recorded."""
    if code is None:
        if expiry or made:
            raise ApiError(422, "batch_needed", "Dates need a batch code.", fields={"batch_code": "Enter the batch code"})
        if product.shelf_life_days:
            raise ApiError(422, "batch_needed", "This product expires, so its batch and expiry date are needed.",
                           fields={"batch_code": "Needed for products with a shelf life"})
        return
    if known:
        if (expiry and expiry != known[1]) or (made and made != known[0]):
            raise ApiError(409, "batch_differs", "This batch is already recorded with other dates.",
                           fields={"expiry_date": f"Recorded as {known[1]}"})
        expiry = known[1]
    elif product.shelf_life_days and expiry is None:
        raise ApiError(422, "expiry_needed", "This product needs an expiry date.",
                       fields={"expiry_date": "Needed for products with a shelf life"})
    elif made and expiry and expiry <= made:
        raise ApiError(422, "batch_dates", "Expiry must be after manufacture.", fields={"expiry_date": "Before manufacture"})
    if expiry and expiry <= day:
        raise ApiError(422, "already_expired", "Expired stock cannot be received.", fields={"expiry_date": "Already expired"})


def find_or_add_batch(db: Session, product: Product, code: str | None, made: date | None, expiry: date | None,
                      day: date) -> int | None:
    batch = db.scalar(select(Batch).where(Batch.company_id == product.company_id, Batch.product_id == product.id,
                                          Batch.code == code)) if code else None
    check_batch(product, batch and (batch.manufacture_date, batch.expiry_date), code, made, expiry, day)
    if code and batch is None:
        batch = Batch(company_id=product.company_id, product_id=product.id, code=code, manufacture_date=made,
                      expiry_date=expiry)
        db.add(batch)
        db.flush()
    return batch.id if batch else None


def used_space(db: Session, warehouse_id: int) -> Decimal:
    return db.scalar(select(func.coalesce(func.sum((WarehouseInventory.on_hand + WarehouseInventory.damaged)
                                                   * Product.volume_m3), 0))
                     .select_from(WarehouseInventory).join(Product, Product.id == WarehouseInventory.product_id)
                     .where(WarehouseInventory.warehouse_id == warehouse_id))


def check_space(warehouse: Warehouse, used: Decimal, product: Product, quantity: Decimal) -> Decimal:
    """Returns the space used afterwards. The caller holds a lock on the warehouse row, so two receipts cannot both take
    the last space. A product of unknown size cannot be checked, and is not guessed."""
    if product.volume_m3 is None:
        return used
    after = used + quantity * product.volume_m3
    if after > warehouse.capacity_m3:
        free = max(warehouse.capacity_m3 - used, Decimal(0))
        raise ApiError(409, "warehouse_full", f"Not enough space: {free:.2f} m³ free, "
                       f"{quantity * product.volume_m3:.2f} m³ needed.", fields={"quantity": "More than the warehouse can hold"})
    return after


def lock_rows(db: Session, warehouse_id: int, product_ids) -> list:
    """(balance, expiry) of these products in a warehouse, locked in id order so that parallel users cannot deadlock."""
    return db.execute(select(WarehouseInventory, Batch.expiry_date)
                      .outerjoin(Batch, Batch.id == WarehouseInventory.batch_id)
                      .where(WarehouseInventory.warehouse_id == warehouse_id,
                             WarehouseInventory.product_id.in_(set(product_ids)))
                      .order_by(WarehouseInventory.id).with_for_update(of=WarehouseInventory)
                      .execution_options(populate_existing=True)).all()


def free_batches(db: Session, warehouse_id: int, product_ids, day: date) -> dict[int, list[tuple]]:
    """product -> (balance, batch, free quantity), locked, earliest expiry first. Reserved and expired stock is not free."""
    free = defaultdict(list)
    for row, expiry in lock_rows(db, warehouse_id, product_ids):
        if row.on_hand > row.reserved and (expiry is None or expiry > day):
            free[row.product_id].append((expiry or date.max, row.id, row.batch_id, row.on_hand - row.reserved))
    return defaultdict(list, {p: [r[1:] for r in sorted(rows, key=lambda r: r[:2])] for p, rows in free.items()})


def opening_key(warehouse_id: int, product_id: int, batch_id: int | None) -> str:
    return f"opening:{warehouse_id}:{product_id}:{batch_id or 0}"


def move(db: Session, user: User, kind: str, warehouse_id: int, product_id: int, quantity: Decimal, *,
         batch_id: int | None = None, batch_code: str | None = None, manufacture_date: date | None = None,
         expiry_date: date | None = None, unit_cost: Decimal | None = None, note: str | None = None,
         key: str | None = None) -> InventoryTransaction:
    company, day = user.company_id, today(user.company)
    if key:
        same = db.scalar(select(InventoryTransaction).where(InventoryTransaction.company_id == company,
                                                            InventoryTransaction.idempotency_key == key))
        if same:                        # the same form sent twice, for example after a lost connection
            if (same.warehouse_id, same.product_id, same.txn_type) == (warehouse_id, product_id, KINDS[kind]):
                return same
            raise ApiError(409, "duplicate", "This request was already used for another movement.")
    adds = kind in ("opening", "receipt") or (kind == "adjustment" and quantity > 0)
    warehouse = owned(db, Warehouse, company, warehouse_id, "warehouse_id", active=adds, lock=adds)
    product = owned(db, Product, company, product_id, "product_id", active=kind in ("opening", "receipt"))
    if kind in ("opening", "receipt"):
        batch_id = find_or_add_batch(db, product, batch_code, manufacture_date, expiry_date, day)
    elif batch_code or manufacture_date or expiry_date:
        raise ApiError(422, "unexpected_batch", "Choose an existing batch for this movement.")
    batch = db.scalar(select(Batch).where(Batch.id == batch_id, Batch.company_id == company,
                                          Batch.product_id == product_id)) if batch_id else None
    if batch_id and batch is None:
        raise ApiError(422, "unknown_reference", "This batch does not exist.", fields={"batch_id": "Unknown batch"})
    if adds:
        check_space(warehouse, used_space(db, warehouse.id), product, quantity)
    if kind == "opening":
        key = opening_key(warehouse_id, product_id, batch_id)
        if db.scalar(select(InventoryTransaction.id).where(InventoryTransaction.company_id == company,
                                                           InventoryTransaction.idempotency_key == key)):
            raise ApiError(409, "opening_exists", "The opening stock of this product was already recorded. Use an adjustment.")
    if not adds:
        row = db.scalar(select(WarehouseInventory).where(
            WarehouseInventory.company_id == company, WarehouseInventory.warehouse_id == warehouse_id,
            WarehouseInventory.product_id == product_id, WarehouseInventory.batch_id.is_not_distinct_from(batch_id))
            .with_for_update().execution_options(populate_existing=True))
        free = Decimal(0) if row is None else row.damaged if kind == "dispose" else row.on_hand - row.reserved
        if abs(quantity) > free:
            what = "damaged" if kind == "dispose" else "unreserved"
            raise ApiError(409, "insufficient_stock", f"Only {free.normalize():f} {what} in stock.",
                           fields={"quantity": f"At most {free.normalize():f}"})
        if kind == "expiry" and (batch is None or batch.expiry_date is None or batch.expiry_date > day):
            raise ApiError(422, "not_expired", "This batch has not expired.", fields={"batch_id": "Not expired"})
    n = abs(quantity)
    sellable, damaged = {"damage": (-n, n), "expiry": (-n, 0), "dispose": (0, -n)}.get(kind, (quantity, 0))
    txn = InventoryTransaction(company_id=company, user_id=user.id, txn_date=day, warehouse_id=warehouse_id,
                               product_id=product_id, batch_id=batch_id, txn_type=KINDS[kind], quantity=sellable,
                               damaged_quantity=damaged, unit_cost=unit_cost, note=note, idempotency_key=key)
    db.add(txn)
    db.flush()
    return txn
