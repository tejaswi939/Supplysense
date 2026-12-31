"""Canonical business schema: the single definition used by the generator, ingestion, database and docs.

The application reads only these tables, so company data replaces demo data without logic changes.
Column spec: "type[?][ check]"; '?' means nullable. Checks: >=0, >0, 0..1, or a|b|c for allowed values.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

LOC = {"city": "str", "state": "str", "latitude": "float?", "longitude": "float?"}

TABLES: dict[str, dict] = {
    "companies": dict(pk="company_id", fk={}, cols={"company_id": "str", "name": "str"}),
    "warehouses": dict(pk="warehouse_id", fk={"company_id": "companies"}, cols={
        "warehouse_id": "str", "company_id": "str", "name": "str", **LOC, "capacity_m3": "float >0"}),
    "retailers": dict(pk="retailer_id", fk={"company_id": "companies", "warehouse_id": "warehouses"}, cols={
        "retailer_id": "str", "company_id": "str", "warehouse_id": "str", "name": "str", "segment": "str?", **LOC,
        "window_open": "str?", "window_close": "str?"}),
    "products": dict(pk="product_id", fk={"company_id": "companies"}, cols={
        "product_id": "str", "company_id": "str", "name": "str", "category": "str", "gst_rate": "float 0..1",
        "purchase_cost": "float >=0", "selling_price": "float >=0", "weight_kg": "float? >0",
        "length_cm": "float? >0", "width_cm": "float? >0", "height_cm": "float? >0", "volume_m3": "float? >0",
        "shelf_life_days": "int? >0"}),
    "suppliers": dict(pk="supplier_id", fk={"company_id": "companies"}, cols={
        "supplier_id": "str", "company_id": "str", "name": "str", "city": "str?", "state": "str?"}),
    "supplier_contracts": dict(pk="contract_id", fk={"supplier_id": "suppliers", "product_id": "products"}, cols={
        "contract_id": "str", "supplier_id": "str", "product_id": "str", "unit_cost": "float >=0",
        "min_order_qty": "int >0", "lead_time_mean_days": "float >0", "lead_time_std_days": "float >=0",
        "start_date": "date", "end_date": "date"}),
    "vehicles": dict(pk="vehicle_id", fk={"warehouse_id": "warehouses"}, cols={
        "vehicle_id": "str", "warehouse_id": "str", "vehicle_type": "str", "capacity_kg": "float >0",
        "capacity_m3": "float >0", "km_per_litre": "float >0", "fuel_type": "str", "fixed_cost_per_trip": "float >=0"}),
    "drivers": dict(pk="driver_id", fk={"warehouse_id": "warehouses"}, cols={
        "driver_id": "str", "warehouse_id": "str", "name": "str", "cost_per_trip": "float >=0"}),
    "fuel_prices": dict(pk="fuel_price_id", fk={}, cols={
        "fuel_price_id": "str", "price_date": "date", "fuel_type": "str", "price_per_litre": "float >0"}),
    "holding_costs": dict(pk="holding_cost_id", fk={"warehouse_id": "warehouses", "product_id": "products"}, cols={
        "holding_cost_id": "str", "warehouse_id": "str", "product_id": "str", "annual_rate": "float >=0",
        "cost_per_unit_day": "float >=0"}),
    "purchase_orders": dict(pk="po_id", fk={"supplier_id": "suppliers", "warehouse_id": "warehouses"}, cols={
        "po_id": "str", "supplier_id": "str", "warehouse_id": "str", "order_date": "date", "expected_date": "date?",
        "received_date": "date?", "status": "str open|received|cancelled"}),
    "purchase_order_lines": dict(pk="po_line_id", fk={"po_id": "purchase_orders", "product_id": "products"}, cols={
        "po_line_id": "str", "po_id": "str", "product_id": "str", "qty_ordered": "int >0", "qty_received": "int >=0",
        "qty_damaged": "int >=0", "unit_cost": "float >=0", "gst_rate": "float 0..1"}),
    "batches": dict(pk="batch_id", fk={"product_id": "products", "warehouse_id": "warehouses"}, cols={
        "batch_id": "str", "product_id": "str", "warehouse_id": "str", "po_line_id": "str?",
        "manufacture_date": "date?", "expiry_date": "date?", "received_date": "date", "qty_received": "int >0"}),
    "sales_orders": dict(pk="so_id", fk={"retailer_id": "retailers", "warehouse_id": "warehouses"}, cols={
        "so_id": "str", "retailer_id": "str", "warehouse_id": "str", "order_date": "date",
        "status": "str unfulfilled|pending_dispatch|delivered|cancelled"}),
    "sales_order_lines": dict(pk="so_line_id", fk={"so_id": "sales_orders", "product_id": "products"}, cols={
        "so_line_id": "str", "so_id": "str", "product_id": "str", "qty_ordered": "int >0",
        "qty_fulfilled": "int >=0", "unit_price": "float >=0", "discount_pct": "float 0..1", "gst_rate": "float 0..1"}),
    "delivery_orders": dict(pk="delivery_id", fk={"vehicle_id": "vehicles", "driver_id": "drivers",
                                                  "warehouse_id": "warehouses"}, cols={
        "delivery_id": "str", "warehouse_id": "str", "vehicle_id": "str", "driver_id": "str", "dispatch_date": "date",
        "stops": "int >0", "weight_kg": "float >=0", "volume_m3": "float >=0", "distance_km": "float >=0",
        "distance_method": "str", "fuel_cost": "float >=0", "transport_cost": "float >=0"}),
    "delivery_stops": dict(pk="stop_id", fk={"delivery_id": "delivery_orders", "so_id": "sales_orders"}, cols={
        "stop_id": "str", "delivery_id": "str", "so_id": "str", "stop_sequence": "int >0", "weight_kg": "float >=0",
        "volume_m3": "float >=0"}),
    "stock_transfers": dict(pk="transfer_id", fk={"from_warehouse_id": "warehouses", "to_warehouse_id": "warehouses",
                                                  "product_id": "products", "batch_id": "batches"}, cols={
        "transfer_id": "str", "from_warehouse_id": "str", "to_warehouse_id": "str", "product_id": "str",
        "batch_id": "str", "qty": "int >0", "ship_date": "date", "receive_date": "date?"}),
    "stock_returns": dict(pk="return_id", fk={"so_line_id": "sales_order_lines", "product_id": "products"}, cols={
        "return_id": "str", "so_line_id": "str", "product_id": "str", "return_date": "date", "qty": "int >0",
        "reason": "str", "disposition": "str restock|scrap"}),
    "damaged_goods": dict(pk="damage_id", fk={"warehouse_id": "warehouses", "product_id": "products"}, cols={
        "damage_id": "str", "damage_date": "date", "warehouse_id": "str", "product_id": "str", "batch_id": "str?",
        "qty": "int >0", "cause": "str", "cost": "float >=0"}),
    "inventory_transactions": dict(pk="txn_id", fk={"warehouse_id": "warehouses", "product_id": "products"}, cols={
        "txn_id": "str", "txn_date": "date", "warehouse_id": "str", "product_id": "str", "batch_id": "str?",
        "txn_type": "str OPENING|PURCHASE_RECEIPT|SALE|DAMAGE|EXPIRY|TRANSFER_OUT|TRANSFER_IN|RETURN_IN|ADJUSTMENT",
        "qty": "int", "ref_id": "str?"}),
}

SQL_TYPES = {"str": "VARCHAR", "int": "BIGINT", "float": "DOUBLE", "date": "DATE"}


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    nullable: bool
    check: str | None

    def violation_sql(self) -> str | None:
        """SQL that is TRUE for a bad value."""
        c = f'"{self.name}"'
        if not self.check:
            return f"NOT isfinite({c})" if self.type == "float" else None
        if self.check in (">=0", ">0"):
            bad = f"NOT ({c} {self.check[:-1]} 0)"
        elif m := re.fullmatch(r"([\d.]+)\.\.([\d.]+)", self.check):
            bad = f"NOT ({c} BETWEEN {m[1]} AND {m[2]})"
        else:
            allowed = ",".join(f"'{v}'" for v in self.check.split("|"))
            return f"{c} NOT IN ({allowed})"
        return f"({bad} OR NOT isfinite({c}))" if self.type == "float" else bad


def columns(table: str) -> list[Column]:
    out = []
    for name, spec in TABLES[table]["cols"].items():
        kind, _, check = spec.partition(" ")
        out.append(Column(name, kind.rstrip("?"), kind.endswith("?"), check or None))
    return out

# Rules spanning several columns of a row: (SQL that is TRUE for a bad row, message)
ROW_RULES = {
    "sales_order_lines": [("qty_fulfilled > qty_ordered", "fulfilled more than ordered")],
    "purchase_order_lines": [("qty_received + qty_damaged > qty_ordered", "received more than ordered")],
    "purchase_orders": [("received_date < order_date", "received before it was ordered")],
    "batches": [("expiry_date <= manufacture_date", "expires before it was made")],
    "supplier_contracts": [("end_date < start_date", "ends before it starts")],
    "stock_transfers": [("from_warehouse_id = to_warehouse_id", "transfer to the same warehouse")],
}
