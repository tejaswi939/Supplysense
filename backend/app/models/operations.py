"""Stock, orders, deliveries and planning results."""
from datetime import date, datetime

from sqlalchemy import ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, Code, Measure, Money, Name, Qty, Rate, Tenant, Updated, check, one_of, tenant_args

STOCK_KEYS = {"warehouse_id": "warehouses", "product_id": "products", "batch_id": "batches"}
TXN_TYPES = ("OPENING", "PURCHASE_RECEIPT", "SALE", "SALE_CANCEL", "RETURN_IN", "DAMAGE", "EXPIRY", "TRANSFER_OUT",
             "TRANSFER_IN", "ADJUSTMENT")


class Batch(Tenant, Base):
    __tablename__ = "batches"
    __table_args__ = tenant_args(UniqueConstraint("company_id", "product_id", "code"),
                                 Index("ix_batches_expiry", "company_id", "expiry_date"),
                                 check("dates", "expiry_date > manufacture_date"), refs={"product_id": "products"})
    code: Mapped[Code]
    product_id: Mapped[int]
    manufacture_date: Mapped[date | None]
    expiry_date: Mapped[date | None]


class WarehouseInventory(Tenant, Updated, Base):
    """Current balance. on_hand and damaged change only through inventory_transactions (trigger)."""
    __tablename__ = "warehouse_inventory"
    __table_args__ = tenant_args(
        UniqueConstraint("company_id", "warehouse_id", "product_id", "batch_id", postgresql_nulls_not_distinct=True),
        Index("ix_warehouse_inventory_product", "product_id"),
        check("on_hand_not_negative", "on_hand >= 0"), check("damaged_not_negative", "damaged >= 0"),
        check("reserved_within_stock", "reserved >= 0 AND reserved <= on_hand"), refs=STOCK_KEYS)
    warehouse_id: Mapped[int]
    product_id: Mapped[int]
    batch_id: Mapped[int | None]
    on_hand: Mapped[Qty] = mapped_column(server_default="0")
    reserved: Mapped[Qty] = mapped_column(server_default="0")
    damaged: Mapped[Qty] = mapped_column(server_default="0")


class InventoryTransaction(Tenant, Base):
    """Append-only stock ledger: triggers block UPDATE and DELETE and apply each row to the balance."""
    __tablename__ = "inventory_transactions"
    __table_args__ = tenant_args(
        one_of("txn_type", TXN_TYPES), check("moves_something", "quantity <> 0 OR damaged_quantity <> 0"),
        UniqueConstraint("company_id", "idempotency_key"),
        Index("ix_inventory_transactions_stock", "company_id", "warehouse_id", "product_id", "txn_date"),
        Index("ix_inventory_transactions_ref", "company_id", "reference_type", "reference_id"),
        refs=STOCK_KEYS | {"user_id": "users"})
    txn_date: Mapped[date]
    warehouse_id: Mapped[int]
    product_id: Mapped[int]
    batch_id: Mapped[int | None]
    txn_type: Mapped[str] = mapped_column(String(20))
    quantity: Mapped[Qty]                                                  # signed change of sellable stock
    damaged_quantity: Mapped[Qty] = mapped_column(server_default="0")      # signed change of damaged stock
    unit_cost: Mapped[Money | None]
    reference_type: Mapped[str | None] = mapped_column(String(30))
    reference_id: Mapped[int | None]
    idempotency_key: Mapped[str | None] = mapped_column(String(100))
    note: Mapped[str | None] = mapped_column(String(300))
    user_id: Mapped[int | None]


class StockTransfer(Tenant, Updated, Base):
    __tablename__ = "stock_transfers"
    __table_args__ = tenant_args(
        UniqueConstraint("company_id", "number"), one_of("status", ("draft", "in_transit", "received", "cancelled")),
        check("different_warehouses", "from_warehouse_id <> to_warehouse_id"),
        refs={"from_warehouse_id": "warehouses", "to_warehouse_id": "warehouses"})
    number: Mapped[Code]
    from_warehouse_id: Mapped[int]
    to_warehouse_id: Mapped[int]
    status: Mapped[str] = mapped_column(String(20), server_default="draft")
    shipped_at: Mapped[datetime | None]
    received_at: Mapped[datetime | None]


class StockTransferItem(Tenant, Base):
    __tablename__ = "stock_transfer_items"
    __table_args__ = tenant_args(Index("ix_stock_transfer_items_transfer", "transfer_id"),
                                 check("quantity_positive", "quantity > 0"),
                                 refs={"transfer_id": "stock_transfers", "product_id": "products", "batch_id": "batches"})
    transfer_id: Mapped[int]
    product_id: Mapped[int]
    batch_id: Mapped[int | None]
    quantity: Mapped[Qty]


class SalesOrder(Tenant, Updated, Base):
    __tablename__ = "sales_orders"
    __table_args__ = tenant_args(
        UniqueConstraint("company_id", "number"), Index("ix_sales_orders_date", "company_id", "order_date"),
        Index("ix_sales_orders_retailer", "retailer_id"),
        one_of("status", ("draft", "confirmed", "dispatched", "delivered", "cancelled")),
        one_of("source", ("app", "import")), UniqueConstraint("company_id", "external_ref"),
        refs={"retailer_id": "retailers", "warehouse_id": "warehouses"})
    number: Mapped[Code]
    retailer_id: Mapped[int]
    warehouse_id: Mapped[int]
    order_date: Mapped[date]
    status: Mapped[str] = mapped_column(String(20), server_default="draft")
    priority: Mapped[int] = mapped_column(server_default="0")
    source: Mapped[str] = mapped_column(String(10), server_default="app")  # imported history never moved stock here
    external_ref: Mapped[str | None] = mapped_column(String(50))           # order number in the customer's or old system


class SalesOrderItem(Tenant, Base):
    __tablename__ = "sales_order_items"
    __table_args__ = tenant_args(
        UniqueConstraint("order_id", "product_id"), Index("ix_sales_order_items_product", "product_id"),
        check("quantity", "qty_ordered > 0 AND qty_fulfilled >= 0 AND qty_fulfilled <= qty_ordered"),
        check("price", "unit_price >= 0 AND discount_rate BETWEEN 0 AND 1 AND gst_rate BETWEEN 0 AND 1"),
        refs={"order_id": "sales_orders", "product_id": "products"})
    order_id: Mapped[int]
    product_id: Mapped[int]
    qty_ordered: Mapped[Qty]
    qty_fulfilled: Mapped[Qty] = mapped_column(server_default="0")         # the gap is unmet demand
    unit_price: Mapped[Money]
    discount_rate: Mapped[Rate] = mapped_column(server_default="0")
    gst_rate: Mapped[Rate]
    unit_cost: Mapped[Money | None]


class SalesOrderAllocation(Tenant, Base):
    """Which batch each confirmed order line is served from. Reserved until dispatch, then the batch that was shipped."""
    __tablename__ = "sales_order_allocations"
    __table_args__ = tenant_args(
        UniqueConstraint("order_item_id", "batch_id", postgresql_nulls_not_distinct=True),
        check("quantity_positive", "quantity > 0"), refs={"order_item_id": "sales_order_items", "batch_id": "batches"})
    order_item_id: Mapped[int]
    batch_id: Mapped[int | None]
    quantity: Mapped[Qty]


class DocumentCounter(Base):
    """Last number used per company and document kind."""
    __tablename__ = "document_counters"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10), primary_key=True)
    value: Mapped[int]


class SalesReturn(Tenant, Base):
    __tablename__ = "sales_returns"
    __table_args__ = tenant_args(Index("ix_sales_returns_item", "order_item_id"), check("quantity_positive", "quantity > 0"),
                                 one_of("disposition", ("restock", "damaged")), refs={"order_item_id": "sales_order_items"})
    order_item_id: Mapped[int]
    return_date: Mapped[date]
    quantity: Mapped[Qty]
    reason: Mapped[str] = mapped_column(String(200))
    disposition: Mapped[str] = mapped_column(String(10))


class PurchaseOrder(Tenant, Updated, Base):
    __tablename__ = "purchase_orders"
    __table_args__ = tenant_args(
        UniqueConstraint("company_id", "number"), Index("ix_purchase_orders_status", "company_id", "status"),
        Index("ix_purchase_orders_supplier", "supplier_id"),
        one_of("status", ("draft", "placed", "partially_received", "received", "cancelled")),
        check("dates", "expected_date >= order_date AND received_date >= order_date"),
        refs={"supplier_id": "suppliers", "warehouse_id": "warehouses"})
    number: Mapped[Code]
    supplier_id: Mapped[int]
    warehouse_id: Mapped[int]
    order_date: Mapped[date]
    expected_date: Mapped[date | None]
    promised_date: Mapped[date | None]             # by the supplier; never changes expected_date, which lateness is measured by
    confirmed_at: Mapped[datetime | None]
    received_date: Mapped[date | None]
    status: Mapped[str] = mapped_column(String(20), server_default="draft")


class PurchaseOrderItem(Tenant, Base):
    __tablename__ = "purchase_order_items"
    __table_args__ = tenant_args(
        UniqueConstraint("order_id", "product_id"), Index("ix_purchase_order_items_product", "product_id"),
        check("quantity", "qty_ordered > 0 AND qty_received >= 0 AND qty_damaged >= 0 "
                          "AND qty_received + qty_damaged <= qty_ordered"),
        check("price", "unit_cost >= 0 AND gst_rate BETWEEN 0 AND 1"),
        refs={"order_id": "purchase_orders", "product_id": "products"})
    order_id: Mapped[int]
    product_id: Mapped[int]
    qty_ordered: Mapped[Qty]
    qty_received: Mapped[Qty] = mapped_column(server_default="0")
    qty_damaged: Mapped[Qty] = mapped_column(server_default="0")
    unit_cost: Mapped[Money]
    gst_rate: Mapped[Rate]


class DeliveryRoute(Tenant, Updated, Base):
    """One vehicle trip."""
    __tablename__ = "delivery_routes"
    __table_args__ = tenant_args(
        UniqueConstraint("company_id", "number"), Index("ix_delivery_routes_date", "company_id", "route_date"),
        check("plan", "speed_kmh > 0 AND service_min >= 0 AND fuel_price >= 0"),
        one_of("status", ("planned", "dispatched", "completed", "cancelled")),
        check("totals", "distance_km >= 0 AND duration_min >= 0 AND load_kg >= 0 AND load_m3 >= 0"),
        refs={"warehouse_id": "warehouses", "vehicle_id": "vehicles", "driver_id": "drivers"})
    number: Mapped[Code]
    route_date: Mapped[date]
    start_at: Mapped[datetime]
    return_at: Mapped[datetime]
    speed_kmh: Mapped[Rate]                                                # what the times and costs were planned with
    service_min: Mapped[int]
    fuel_price: Mapped[Money]
    warehouse_id: Mapped[int]
    vehicle_id: Mapped[int]
    driver_id: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(20), server_default="planned")
    distance_km: Mapped[Measure]
    distance_method: Mapped[str] = mapped_column(String(40))               # road network, or a labelled estimate
    duration_min: Mapped[Measure]
    load_kg: Mapped[Measure]
    load_m3: Mapped[Measure]
    fuel_cost: Mapped[Money | None]
    total_cost: Mapped[Money | None]


class DeliveryOrder(Tenant, Updated, Base):
    """Delivery of a sales order, or part of one, as a stop on a route."""
    __tablename__ = "delivery_orders"
    __table_args__ = tenant_args(
        UniqueConstraint("route_id", "stop_sequence"), Index("ix_delivery_orders_sales_order", "sales_order_id"),
        one_of("status", ("pending", "planned", "dispatched", "delivered", "failed", "cancelled")),
        check("load", "weight_kg >= 0 AND volume_m3 >= 0"),
        refs={"sales_order_id": "sales_orders", "route_id": "delivery_routes"})
    sales_order_id: Mapped[int]
    route_id: Mapped[int | None]
    stop_sequence: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    weight_kg: Mapped[Measure]
    volume_m3: Mapped[Measure]
    due_date: Mapped[date | None]
    planned_arrival: Mapped[datetime | None]
    delivered_at: Mapped[datetime | None]
    settled: Mapped[bool] = mapped_column(server_default=text("false"))    # the result was booked on the sales order


class DeliveryItem(Tenant, Base):
    """What to load for a stop. By product, because the lines of an order are replaced when it is edited later."""
    __tablename__ = "delivery_items"
    __table_args__ = tenant_args(UniqueConstraint("delivery_id", "product_id"), check("quantity", "quantity > 0"),
                                 refs={"delivery_id": "delivery_orders", "product_id": "products"})
    delivery_id: Mapped[int]
    product_id: Mapped[int]
    quantity: Mapped[Qty]


class ForecastRun(Tenant, Base):
    __tablename__ = "forecast_runs"
    __table_args__ = tenant_args(
        one_of("grain", ("day", "week", "month")), one_of("status", ("running", "done", "failed")),
        Index("uq_forecast_runs_one_running", "company_id", "grain", unique=True, postgresql_where=text("status = 'running'")),
        Index("ix_forecast_runs_latest", "company_id", "grain", "id"), refs={"created_by": "users"})
    model_name: Mapped[str] = mapped_column(String(60))
    grain: Mapped[str] = mapped_column(String(5))
    trained_until: Mapped[date]
    horizon: Mapped[int]
    metrics: Mapped[dict | None] = mapped_column(JSONB)                    # measured backtest scores only
    status: Mapped[str] = mapped_column(String(10), server_default="done")
    message: Mapped[str | None] = mapped_column(String(300))               # why it failed
    created_by: Mapped[int | None]
    finished_at: Mapped[datetime | None]


class ForecastResult(Tenant, Base):
    __tablename__ = "forecast_results"
    __table_args__ = tenant_args(
        UniqueConstraint("run_id", "warehouse_id", "product_id", "forecast_date"),
        Index("ix_forecast_results_lookup", "company_id", "product_id", "forecast_date"),
        check("quantile_order", "0 <= p10 AND p10 <= p50 AND p50 <= p90"), check("mean_not_negative", "mean >= 0"),
        refs={"run_id": "forecast_runs", "warehouse_id": "warehouses", "product_id": "products"})
    run_id: Mapped[int]
    warehouse_id: Mapped[int]
    product_id: Mapped[int]
    forecast_date: Mapped[date]
    p10: Mapped[Qty]
    p50: Mapped[Qty]
    p90: Mapped[Qty]
    mean: Mapped[Qty | None]


class DemandEvent(Tenant, Updated, Base):
    """A festival or promotion, for one product, one category or everything."""
    __tablename__ = "demand_events"
    __table_args__ = tenant_args(
        one_of("kind", ("festival", "promotion")), check("dates", "ends >= starts AND ends - starts <= 92"),
        check("one_scope", "category_id IS NULL OR product_id IS NULL"), check("change_range", "expected_change >= -1 AND expected_change <= 10"),
        Index("ix_demand_events_dates", "company_id", "starts"), refs={"category_id": "categories", "product_id": "products"})
    kind: Mapped[str] = mapped_column(String(10))
    name: Mapped[Name]
    starts: Mapped[date]
    ends: Mapped[date]
    category_id: Mapped[int | None]
    product_id: Mapped[int | None]
    expected_change: Mapped[Rate | None]                                   # entered by the user: 0.3 is 30% more than usual


class ReplenishmentRecommendation(Tenant, Updated, Base):
    __tablename__ = "replenishment_recommendations"
    __table_args__ = tenant_args(
        Index("ix_replenishment_status", "company_id", "status"), check("quantity_positive", "quantity > 0"),
        one_of("source", ("supplier", "transfer")), one_of("status", ("open", "postponed", "accepted", "rejected", "expired")),
        check("one_source", "(source = 'supplier' AND supplier_id IS NOT NULL AND from_warehouse_id IS NULL) OR "
                            "(source = 'transfer' AND from_warehouse_id IS NOT NULL AND supplier_id IS NULL)"),
        refs={"warehouse_id": "warehouses", "product_id": "products", "supplier_id": "suppliers",
              "from_warehouse_id": "warehouses", "forecast_run_id": "forecast_runs"})
    warehouse_id: Mapped[int]
    product_id: Mapped[int]
    source: Mapped[str] = mapped_column(String(10))
    supplier_id: Mapped[int | None]
    from_warehouse_id: Mapped[int | None]
    forecast_run_id: Mapped[int | None]
    quantity: Mapped[Qty]
    order_by: Mapped[date]
    expected_date: Mapped[date | None]
    expected_cost: Mapped[Money | None]
    explanation: Mapped[dict] = mapped_column(JSONB)                       # the inputs behind the number
    status: Mapped[str] = mapped_column(String(10), server_default="open")


class Alert(Tenant, Updated, Base):
    __tablename__ = "alerts"
    __table_args__ = tenant_args(
        Index("ix_alerts_open", "company_id", "status", "severity"),
        Index("uq_alerts_one_open", "company_id", "dedupe_key", unique=True, postgresql_where=text("status <> 'resolved'")),
        one_of("severity", ("info", "warning", "critical")), one_of("status", ("open", "acknowledged", "resolved")),
        refs={"resolved_by": "users"})
    alert_type: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(15), server_default="open")
    title: Mapped[str] = mapped_column(String(200))
    recommended_action: Mapped[str] = mapped_column(String(500))
    details: Mapped[dict | None] = mapped_column(JSONB)
    dedupe_key: Mapped[str] = mapped_column(String(150))
    resolved_by: Mapped[int | None]
    resolved_at: Mapped[datetime | None]
