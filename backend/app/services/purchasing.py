"""Purchase orders: draft -> placed -> partially received -> received, or cancelled before anything arrives.

Locks are taken in the order document, warehouse, stock rows, as everywhere else."""
from datetime import date, timedelta
from decimal import ROUND_CEILING

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..models import (InventoryTransaction, Product, PurchaseOrder, PurchaseOrderItem, Supplier, SupplierProduct, User,
                      Warehouse)
from .orders import next_number
from .stock import check_space, find_or_add_batch, lock_rows, owned, today, used_space


def get(db: Session, user: User, order_id: int, *allowed: str) -> PurchaseOrder:
    order = db.scalar(select(PurchaseOrder).where(PurchaseOrder.id == order_id, PurchaseOrder.company_id == user.company_id)
                      .with_for_update().execution_options(populate_existing=True))
    if order is None:
        raise ApiError(404, "not_found", "This purchase order does not exist.")
    if allowed and order.status not in allowed:
        raise ApiError(409, "wrong_status", f"This purchase order is {order.status.replace('_', ' ')}. "
                       "Reload the page to see its current state.")
    return order


def products_of(db: Session, company_id: int, ids: list[int]) -> dict[int, Product]:
    """The products of the lines of a document, each once and active."""
    if len(set(ids)) != len(ids):
        raise ApiError(422, "duplicate_product", "A product appears twice. Combine the lines.")
    found = {p.id: p for p in db.scalars(select(Product).where(Product.company_id == company_id, Product.id.in_(ids)))}
    bad = {f"items.{n}.product_id": "Not available" for n, i in enumerate(ids) if i not in found or not found[i].is_active}
    if bad:
        raise ApiError(422, "unknown_reference", "A product does not exist or is switched off.", fields=bad)
    return found


def save(db: Session, user: User, order: PurchaseOrder | None, *, supplier_id: int, warehouse_id: int,
         expected_date: date | None, items: list) -> PurchaseOrder:
    """Create a draft, or replace the content of one. A line without a cost gets the supplier's price."""
    company, day = user.company_id, today(user.company)
    owned(db, Supplier, company, supplier_id, "supplier_id", active=True)
    owned(db, Warehouse, company, warehouse_id, "warehouse_id", active=True)
    if expected_date and expected_date < day:
        raise ApiError(422, "past_date", "The delivery date is in the past.", fields={"expected_date": "In the past"})
    products = products_of(db, company, [i.product_id for i in items])
    prices = dict(db.execute(select(SupplierProduct.product_id, SupplierProduct.unit_cost).where(
        SupplierProduct.supplier_id == supplier_id, SupplierProduct.product_id.in_(products), SupplierProduct.is_active)).all())
    bad = {f"items.{n}.unit_cost": "Enter the cost: this supplier has no price for it" for n, i in enumerate(items)
           if i.unit_cost is None and i.product_id not in prices}
    if bad:
        raise ApiError(422, "cost_needed", "A cost is missing.", fields=bad)
    if order is None:
        order = PurchaseOrder(company_id=company, number=next_number(db, company, "PO"), order_date=day)
        db.add(order)
    else:
        db.execute(delete(PurchaseOrderItem).where(PurchaseOrderItem.order_id == order.id))
    order.supplier_id, order.warehouse_id, order.order_date, order.expected_date = supplier_id, warehouse_id, day, expected_date
    db.flush()
    db.add_all(PurchaseOrderItem(company_id=company, order_id=order.id, product_id=i.product_id, qty_ordered=i.quantity,
                                 unit_cost=prices[i.product_id] if i.unit_cost is None else i.unit_cost,
                                 gst_rate=products[i.product_id].gst_rate) for i in items)
    db.flush()
    return order


def place(db: Session, user: User, order_id: int) -> PurchaseOrder:
    """The order was sent to the supplier. Without a promised date, the longest known lead time is used."""
    order = get(db, user, order_id, "draft")
    order.order_date = today(user.company)
    if order.expected_date is None or order.expected_date < order.order_date:
        days = db.scalar(select(func.max(SupplierProduct.lead_time_mean_days))
                         .join(PurchaseOrderItem, PurchaseOrderItem.product_id == SupplierProduct.product_id)
                         .where(PurchaseOrderItem.order_id == order.id, SupplierProduct.supplier_id == order.supplier_id))
        order.expected_date = order.order_date + timedelta(days=int(days.to_integral_value(ROUND_CEILING))) if days else None
    order.status = "placed"
    db.flush()
    return order


def confirm(db: Session, user: User, order_id: int, promised: date) -> PurchaseOrder:
    """The supplier says when the goods, or the rest of them, will come. The caller checks whose order it is."""
    order = get(db, user, order_id, "placed", "partially_received")
    if promised < today(user.company):
        raise ApiError(422, "past_date", "The delivery date is in the past.", fields={"promised_date": "In the past"})
    order.promised_date, order.confirmed_at = promised, func.now()
    db.flush()
    return order


def receive(db: Session, user: User, order_id: int, lines: list, key: str) -> PurchaseOrder:
    """Book one delivery. A line may appear more than once, for several batches. Damaged units are kept apart."""
    order = get(db, user, order_id)
    company, day = order.company_id, today(user.company)
    first_key = f"po:{order.id}:{key}:0"
    if db.scalar(select(InventoryTransaction.id).where(InventoryTransaction.company_id == company,
                                                       InventoryTransaction.idempotency_key == first_key)):
        return order                                    # the same form sent twice
    order = get(db, user, order_id, "placed", "partially_received")
    warehouse = owned(db, Warehouse, company, order.warehouse_id, "warehouse_id", active=True, lock=True)
    items = {i.id: i for i in db.scalars(select(PurchaseOrderItem).where(PurchaseOrderItem.order_id == order.id))}
    bad = {f"lines.{n}.order_item_id": "Not part of this order" for n, r in enumerate(lines) if r.order_item_id not in items}
    if bad:
        raise ApiError(422, "unknown_reference", "A line is not part of this order.", fields=bad)
    products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_([i.product_id for i in items.values()])))}
    lock_rows(db, warehouse.id, products)
    used = used_space(db, warehouse.id)
    for n, r in enumerate(lines):
        item = items[r.order_item_id]
        product, amount = products[item.product_id], r.quantity + r.damaged
        left = item.qty_ordered - item.qty_received - item.qty_damaged
        if amount > left:
            raise ApiError(409, "too_many_received", f"{product.name}: only {left.normalize():f} still expected.",
                           fields={f"lines.{n}.quantity": f"At most {left.normalize():f}"})
        try:
            batch_id = find_or_add_batch(db, product, r.batch_code, r.manufacture_date, r.expiry_date, day)
            used = check_space(warehouse, used, product, amount)
        except ApiError as e:                           # say which line
            raise ApiError(e.status_code, e.code, f"{product.name}: {e.detail}",
                           fields={f"lines.{n}.{k}": v for k, v in (e.fields or {}).items()}) from None
        item.qty_received += r.quantity
        item.qty_damaged += r.damaged
        db.add(InventoryTransaction(company_id=company, user_id=user.id, txn_date=day, warehouse_id=warehouse.id,
                                    product_id=product.id, batch_id=batch_id, txn_type="PURCHASE_RECEIPT",
                                    quantity=r.quantity, damaged_quantity=r.damaged, unit_cost=item.unit_cost,
                                    reference_type="purchase_order", reference_id=order.id, idempotency_key=f"po:{order.id}:{key}:{n}"))
        db.flush()
    done = all(i.qty_received + i.qty_damaged == i.qty_ordered for i in items.values())
    order.status = "received" if done else "partially_received"
    order.received_date = day if done else None
    db.flush()
    return order


def close(db: Session, user: User, order_id: int) -> PurchaseOrder:
    """The rest will not come."""
    order = get(db, user, order_id, "partially_received")
    order.status, order.received_date = "received", today(user.company)
    db.flush()
    return order


def cancel(db: Session, user: User, order_id: int) -> PurchaseOrder:
    order = get(db, user, order_id, "draft", "placed")
    order.status = "cancelled"
    db.flush()
    return order


def open_quantity():
    return PurchaseOrderItem.qty_ordered - PurchaseOrderItem.qty_received - PurchaseOrderItem.qty_damaged
