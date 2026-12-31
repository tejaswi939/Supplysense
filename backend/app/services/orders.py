"""Sales orders: draft -> confirmed (stock reserved) -> dispatched (stock leaves) -> delivered, or cancelled.

Each step locks the order row first and stock rows in id order, so simultaneous steps queue and cannot deadlock.
"""
from datetime import date
from decimal import Decimal

from sqlalchemy import case, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..models import (DocumentCounter, InventoryTransaction, Product, Retailer, SalesOrder, SalesOrderAllocation,
                      SalesOrderItem, SalesReturn, User, Warehouse, WarehouseInventory)
from .stock import free_batches, lock_rows, owned, today

# Quantity that is billed: what was supplied once stock is assigned, what was asked for before that
BILLED = case((SalesOrder.status.in_(("draft", "cancelled")), SalesOrderItem.qty_ordered), else_=SalesOrderItem.qty_fulfilled)
NET = func.round(BILLED * SalesOrderItem.unit_price * (1 - SalesOrderItem.discount_rate), 2)
GST = func.round(NET * SalesOrderItem.gst_rate, 2)


def next_number(db: Session, company_id: int, kind: str) -> str:
    stmt = pg_insert(DocumentCounter).values(company_id=company_id, kind=kind, value=1)
    stmt = stmt.on_conflict_do_update(index_elements=["company_id", "kind"], set_={"value": DocumentCounter.value + 1})
    return f"{kind}-{db.scalar(stmt.returning(DocumentCounter.value)):06d}"


def get(db: Session, user: User, order_id: int, *allowed: str) -> SalesOrder:
    """Lock an order; with `allowed`, also check that its status permits the step."""
    order = db.scalar(select(SalesOrder).where(SalesOrder.id == order_id, SalesOrder.company_id == user.company_id)
                      .with_for_update().execution_options(populate_existing=True))
    if order is None:
        raise ApiError(404, "not_found", "This order does not exist.")
    if allowed and order.status not in allowed:
        raise ApiError(409, "wrong_status", f"This order is {order.status}. Reload the page to see its current state.")
    return order


def items_of(db: Session, order: SalesOrder) -> list[SalesOrderItem]:
    return list(db.scalars(select(SalesOrderItem).where(SalesOrderItem.order_id == order.id).order_by(SalesOrderItem.id)))


def save(db: Session, user: User, order: SalesOrder | None, *, retailer_id: int, warehouse_id: int | None,
         order_date: date | None, priority: int, external_ref: str | None, items: list) -> SalesOrder:
    """Create a draft, or replace the content of one."""
    company = user.company_id
    retailer = owned(db, Retailer, company, retailer_id, "retailer_id", active=True)
    warehouse_id = warehouse_id or retailer.warehouse_id
    if warehouse_id is None:
        raise ApiError(422, "warehouse_needed", "Choose a warehouse.", fields={"warehouse_id": "This retailer has no default warehouse"})
    owned(db, Warehouse, company, warehouse_id, "warehouse_id", active=True)
    day = today(user.company)
    order_date = order_date or day
    if order_date > day:
        raise ApiError(422, "future_date", "The order date is in the future.", fields={"order_date": "In the future"})
    ids = [i.product_id for i in items]
    if len(set(ids)) != len(ids):
        raise ApiError(422, "duplicate_product", "A product appears twice. Combine the lines.")
    products = {p.id: p for p in db.scalars(select(Product).where(Product.company_id == company, Product.id.in_(ids)))}
    bad = {f"items.{n}.product_id": "Not available" for n, i in enumerate(ids) if i not in products or not products[i].is_active}
    if bad:
        raise ApiError(422, "unknown_reference", "A product does not exist or is switched off.", fields=bad)
    values = dict(retailer_id=retailer_id, warehouse_id=warehouse_id, order_date=order_date, priority=priority,
                  external_ref=external_ref)
    if order is None:
        order = SalesOrder(company_id=company, number=next_number(db, company, "SO"), **values)
        db.add(order)
    else:
        for k, v in values.items():
            setattr(order, k, v)
        db.execute(delete(SalesOrderItem).where(SalesOrderItem.order_id == order.id))
    db.flush()
    db.add_all(SalesOrderItem(company_id=company, order_id=order.id, product_id=i.product_id, qty_ordered=i.quantity,
                              unit_price=products[i.product_id].selling_price if i.unit_price is None else i.unit_price,
                              discount_rate=i.discount_rate, gst_rate=products[i.product_id].gst_rate) for i in items)
    db.flush()
    return order


def _lock_stock(db: Session, order: SalesOrder, product_ids) -> list:
    return lock_rows(db, order.warehouse_id, product_ids)


def _reserve(db: Session, balance_id: int, change: Decimal) -> None:
    db.execute(update(WarehouseInventory).where(WarehouseInventory.id == balance_id)
               .values(reserved=WarehouseInventory.reserved + change).execution_options(synchronize_session=False))


def confirm(db: Session, user: User, order_id: int, allow_partial: bool) -> SalesOrder:
    """Reserve stock, earliest expiry first. Expired batches are never used."""
    order = get(db, user, order_id, "draft")
    items, day = items_of(db, order), today(user.company)
    stock = free_batches(db, order.warehouse_id, [i.product_id for i in items], day)
    plan, short = [], []
    for item in items:
        need = item.qty_ordered
        for balance_id, batch_id, free in stock[item.product_id]:
            take = min(need, free)
            if take:
                plan.append((item, balance_id, batch_id, take))
                need -= take
        item.qty_fulfilled = item.qty_ordered - need
        if need:
            short.append((item, item.qty_fulfilled))
    if short and not (allow_partial and plan):
        names = dict(db.execute(select(Product.id, Product.name).where(Product.id.in_([i.product_id for i, _ in short]))).all())
        lines = "; ".join(f"{names[i.product_id]}: {i.qty_ordered.normalize():f} ordered, {have.normalize():f} available"
                          for i, have in short[:5]) + (f"; and {len(short) - 5} more" if len(short) > 5 else "")
        raise ApiError(409, "insufficient_stock" if plan else "nothing_available", f"Not enough stock. {lines}.")
    for item, balance_id, batch_id, take in plan:
        _reserve(db, balance_id, take)
        db.add(SalesOrderAllocation(company_id=order.company_id, order_item_id=item.id, batch_id=batch_id, quantity=take))
    order.status = "confirmed"
    db.flush()
    return order


def _allocations(db: Session, order: SalesOrder) -> list:
    return db.execute(select(SalesOrderAllocation, SalesOrderItem).join(SalesOrderItem, SalesOrderItem.id == SalesOrderAllocation.order_item_id)
                      .where(SalesOrderItem.order_id == order.id).order_by(SalesOrderAllocation.id)).all()


def _ledger(order: SalesOrder, user: User, item: SalesOrderItem, batch_id, kind: str, quantity, damaged=0, note=None):
    return InventoryTransaction(company_id=order.company_id, user_id=user.id, txn_date=today(user.company),
                                warehouse_id=order.warehouse_id, product_id=item.product_id, batch_id=batch_id,
                                txn_type=kind, quantity=quantity, damaged_quantity=damaged, unit_cost=item.unit_cost,
                                reference_type="sales_order", reference_id=order.id, note=note)


def _release(db: Session, order: SalesOrder, allocations: list) -> dict:
    balances = {(b.product_id, b.batch_id): (b.id, expiry)
                for b, expiry in _lock_stock(db, order, [i.product_id for _, i in allocations])}
    for a, item in allocations:
        _reserve(db, balances[item.product_id, a.batch_id][0], -a.quantity)
    return balances


def _forget(db: Session, order: SalesOrder) -> None:
    lines = select(SalesOrderItem.id).where(SalesOrderItem.order_id == order.id)
    db.execute(delete(SalesOrderAllocation).where(SalesOrderAllocation.order_item_id.in_(lines))
               .execution_options(synchronize_session=False))
    db.execute(update(SalesOrderItem).where(SalesOrderItem.order_id == order.id).values(qty_fulfilled=0, unit_cost=None)
               .execution_options(synchronize_session=False))
    db.expire_all()


def reopen(db: Session, user: User, order_id: int) -> SalesOrder:
    order = get(db, user, order_id, "confirmed")
    _release(db, order, _allocations(db, order))
    _forget(db, order)
    order.status = "draft"
    db.flush()
    return order


def dispatch(db: Session, user: User, order_id: int) -> SalesOrder:
    order = get(db, user, order_id, "confirmed")
    allocations, day = _allocations(db, order), today(user.company)
    balances = _release(db, order, allocations)
    if any((e := balances[i.product_id, a.batch_id][1]) and e <= day for a, i in allocations):
        raise ApiError(409, "batch_expired", f"A reserved batch of order {order.number} has expired. Reopen the order and confirm it again.")
    costs = dict(db.execute(select(Product.id, Product.purchase_cost).where(
        Product.id.in_({i.product_id for _, i in allocations}))).all())
    for a, item in allocations:
        item.unit_cost = costs[item.product_id]        # cost of goods at the moment they left
        db.add(_ledger(order, user, item, a.batch_id, "SALE", -a.quantity))
    order.status = "dispatched"
    db.flush()
    return order


def undo_dispatch(db: Session, user: User, order_id: int) -> SalesOrder:
    """The goods came back undelivered: into the same batches, and still reserved for this order."""
    order = get(db, user, order_id, "dispatched")
    allocations = _allocations(db, order)
    balances = {(b.product_id, b.batch_id): b.id for b, _ in _lock_stock(db, order, [i.product_id for _, i in allocations])}
    db.add_all([_ledger(order, user, i, a.batch_id, "SALE_CANCEL", a.quantity, note="Not delivered") for a, i in allocations])
    db.flush()                                         # on hand first, a reservation can never exceed it
    for a, item in allocations:
        _reserve(db, balances[item.product_id, a.batch_id], a.quantity)
        item.unit_cost = None
    order.status = "confirmed"
    db.flush()
    return order


def deliver(db: Session, user: User, order_id: int) -> SalesOrder:
    order = get(db, user, order_id, "dispatched")
    order.status = "delivered"
    db.flush()
    return order


def cancel(db: Session, user: User, order_id: int) -> SalesOrder:
    """Reserved stock is released; goods already on the road are booked back in."""
    order = get(db, user, order_id, "draft", "confirmed", "dispatched")
    allocations = _allocations(db, order)
    if order.status == "confirmed":
        _release(db, order, allocations)
    elif order.status == "dispatched":
        _lock_stock(db, order, [i.product_id for _, i in allocations])
        db.add_all([_ledger(order, user, i, a.batch_id, "SALE_CANCEL", a.quantity) for a, i in allocations])
        db.flush()
    _forget(db, order)
    order.status = "cancelled"
    db.flush()
    return order


def add_return(db: Session, user: User, order_id: int, item_id: int, quantity: Decimal, reason: str,
               disposition: str) -> SalesReturn:
    order = get(db, user, order_id, "delivered")
    item = db.scalar(select(SalesOrderItem).where(SalesOrderItem.id == item_id, SalesOrderItem.order_id == order.id))
    if item is None:
        raise ApiError(422, "unknown_reference", "This line is not part of the order.", fields={"order_item_id": "Unknown line"})
    before = db.scalar(select(func.coalesce(func.sum(SalesReturn.quantity), 0)).where(SalesReturn.order_item_id == item.id))
    left = item.qty_fulfilled - before
    if quantity > left:
        raise ApiError(409, "too_many_returned", f"Only {left.normalize():f} can still be returned.",
                       fields={"quantity": f"At most {left.normalize():f}"})
    row = SalesReturn(company_id=order.company_id, order_item_id=item.id, return_date=today(user.company),
                      quantity=quantity, reason=reason, disposition=disposition)
    db.add(row)
    if order.source == "app":                          # imported history never left this stock, so it cannot return to it
        skip, need = before, quantity
        allocations = [a for a, i in _allocations(db, order) if i.id == item.id]
        _lock_stock(db, order, [item.product_id])
        for a in allocations:                          # give back to the batches it came from
            passed = min(skip, a.quantity)
            skip -= passed
            take = min(need, a.quantity - passed)
            need -= take
            if take:
                good, damaged = (take, 0) if disposition == "restock" else (0, take)
                db.add(_ledger(order, user, item, a.batch_id, "RETURN_IN", good, damaged, reason))
    db.flush()
    return row
