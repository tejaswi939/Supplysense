"""Stock transfers between warehouses: draft -> in transit (stock leaves) -> received (stock arrives), or cancelled."""
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..models import InventoryTransaction, Product, StockTransfer, StockTransferItem, User, Warehouse
from .orders import next_number
from .purchasing import products_of
from .stock import check_space, free_batches, lock_rows, owned, today, used_space


def get(db: Session, user: User, transfer_id: int, *allowed: str) -> StockTransfer:
    row = db.scalar(select(StockTransfer).where(StockTransfer.id == transfer_id, StockTransfer.company_id == user.company_id)
                    .with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise ApiError(404, "not_found", "This transfer does not exist.")
    if allowed and row.status not in allowed:
        raise ApiError(409, "wrong_status", f"This transfer is {row.status.replace('_', ' ')}. "
                       "Reload the page to see its current state.")
    return row


def items_of(db: Session, transfer: StockTransfer) -> list[StockTransferItem]:
    return list(db.scalars(select(StockTransferItem).where(StockTransferItem.transfer_id == transfer.id)
                           .order_by(StockTransferItem.id)))


def save(db: Session, user: User, transfer: StockTransfer | None, *, from_warehouse_id: int, to_warehouse_id: int,
         items: list) -> StockTransfer:
    company = user.company_id
    if from_warehouse_id == to_warehouse_id:
        raise ApiError(422, "same_warehouse", "Choose two different warehouses.", fields={"to_warehouse_id": "Choose another warehouse"})
    # a warehouse that was switched off holds no stock, so both must be active
    owned(db, Warehouse, company, from_warehouse_id, "from_warehouse_id", active=True)
    owned(db, Warehouse, company, to_warehouse_id, "to_warehouse_id", active=True)
    products_of(db, company, [i.product_id for i in items])
    if transfer is None:
        transfer = StockTransfer(company_id=company, number=next_number(db, company, "TR"))
        db.add(transfer)
    else:
        db.execute(delete(StockTransferItem).where(StockTransferItem.transfer_id == transfer.id))
    transfer.from_warehouse_id, transfer.to_warehouse_id = from_warehouse_id, to_warehouse_id
    db.flush()
    db.add_all(StockTransferItem(company_id=company, transfer_id=transfer.id, product_id=i.product_id, quantity=i.quantity)
               for i in items)
    db.flush()
    return transfer


def _book(user: User, transfer: StockTransfer, item: StockTransferItem, warehouse_id: int, kind: str, quantity, note=None):
    return InventoryTransaction(company_id=transfer.company_id, user_id=user.id, txn_date=today(user.company),
                                warehouse_id=warehouse_id, product_id=item.product_id, batch_id=item.batch_id, txn_type=kind,
                                quantity=quantity, reference_type="stock_transfer", reference_id=transfer.id, note=note)


def ship(db: Session, user: User, transfer_id: int) -> StockTransfer:
    """Stock leaves, earliest expiry first. Each line becomes one line per batch."""
    transfer = get(db, user, transfer_id, "draft")
    items = items_of(db, transfer)
    free = free_batches(db, transfer.from_warehouse_id, [i.product_id for i in items], today(user.company))
    parts, short = [], []
    for item in items:
        need = item.quantity
        for _, batch_id, have in free[item.product_id]:
            if take := min(need, have):
                parts.append(StockTransferItem(company_id=transfer.company_id, transfer_id=transfer.id,
                                               product_id=item.product_id, batch_id=batch_id, quantity=take))
                need -= take
        if need:
            short.append((item.product_id, item.quantity, item.quantity - need))
    if short:
        names = dict(db.execute(select(Product.id, Product.name).where(Product.id.in_([s[0] for s in short]))).all())
        raise ApiError(409, "insufficient_stock", "Not enough stock. " + "; ".join(
            f"{names[p]}: {want.normalize():f} wanted, {have.normalize():f} available" for p, want, have in short[:5])
            + (f"; and {len(short) - 5} more" if len(short) > 5 else "") + ".")
    db.execute(delete(StockTransferItem).where(StockTransferItem.transfer_id == transfer.id))
    db.add_all(parts)
    db.add_all(_book(user, transfer, p, transfer.from_warehouse_id, "TRANSFER_OUT", -p.quantity) for p in parts)
    transfer.status, transfer.shipped_at = "in_transit", datetime.now(timezone.utc)
    db.flush()
    return transfer


def receive(db: Session, user: User, transfer_id: int) -> StockTransfer:
    """Everything that was shipped arrives. Losses on the way are recorded afterwards as damage or a correction."""
    transfer = get(db, user, transfer_id, "in_transit")
    items = items_of(db, transfer)
    warehouse = owned(db, Warehouse, user.company_id, transfer.to_warehouse_id, "to_warehouse_id", active=True, lock=True)
    products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_({i.product_id for i in items})))}
    lock_rows(db, warehouse.id, products)
    used = used_space(db, warehouse.id)
    for item in items:
        used = check_space(warehouse, used, products[item.product_id], item.quantity)
    db.add_all(_book(user, transfer, i, warehouse.id, "TRANSFER_IN", i.quantity) for i in items)
    transfer.status, transfer.received_at = "received", datetime.now(timezone.utc)
    db.flush()
    return transfer


def cancel(db: Session, user: User, transfer_id: int) -> StockTransfer:
    """Goods already on the road are booked back in."""
    transfer = get(db, user, transfer_id, "draft", "in_transit")
    if transfer.status == "in_transit":
        items = items_of(db, transfer)
        lock_rows(db, transfer.from_warehouse_id, [i.product_id for i in items])
        db.add_all(_book(user, transfer, i, transfer.from_warehouse_id, "TRANSFER_IN", i.quantity, "Transfer cancelled") for i in items)
    transfer.status = "cancelled"
    db.flush()
    return transfer
