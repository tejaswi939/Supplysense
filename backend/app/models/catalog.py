from datetime import time
from decimal import Decimal

from sqlalchemy import Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, Code, Coord, Measure, Money, Name, Qty, Rate, Tenant, Updated, check, tenant_args

LOCATION = (check("latitude_range", "latitude BETWEEN -90 AND 90"),
            check("longitude_range", "longitude BETWEEN -180 AND 180"))


class Active(Updated):
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))


class Place:
    city: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[str | None] = mapped_column(String(10))
    latitude: Mapped[Coord | None]
    longitude: Mapped[Coord | None]


class Warehouse(Tenant, Active, Place, Base):
    __tablename__ = "warehouses"
    __table_args__ = tenant_args(UniqueConstraint("company_id", "code"), check("capacity_positive", "capacity_m3 > 0"),
                                 *LOCATION)
    code: Mapped[Code]
    name: Mapped[Name]
    capacity_m3: Mapped[Measure]
    holding_rate_annual: Mapped[Rate | None]


class Category(Tenant, Base):
    __tablename__ = "categories"
    __table_args__ = tenant_args(UniqueConstraint("company_id", "name"))
    name: Mapped[str] = mapped_column(String(100))


class Product(Tenant, Active, Base):
    __tablename__ = "products"
    __table_args__ = tenant_args(
        UniqueConstraint("company_id", "sku"), check("gst_range", "gst_rate BETWEEN 0 AND 1"),
        check("prices_not_negative", "purchase_cost >= 0 AND selling_price >= 0"),
        check("size_positive", "weight_kg > 0 AND volume_m3 > 0"), check("shelf_life_positive", "shelf_life_days > 0"),
        check("stock_limits", "min_stock >= 0 AND max_stock >= min_stock"),
        Index("ix_products_name", "company_id", text("lower(name)")), refs={"category_id": "categories"})
    sku: Mapped[Code]
    name: Mapped[Name]
    category_id: Mapped[int] = mapped_column(index=True)
    unit: Mapped[str] = mapped_column(String(20), server_default="unit")
    gst_rate: Mapped[Rate]
    purchase_cost: Mapped[Money]
    selling_price: Mapped[Money]
    weight_kg: Mapped[Measure | None]
    volume_m3: Mapped[Measure | None]
    shelf_life_days: Mapped[int | None]
    min_stock: Mapped[Qty | None]
    max_stock: Mapped[Qty | None]


class Supplier(Tenant, Active, Base):
    __tablename__ = "suppliers"
    __table_args__ = tenant_args(UniqueConstraint("company_id", "code"))
    code: Mapped[Code]
    name: Mapped[Name]
    city: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[str | None] = mapped_column(String(10))
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(254))


class SupplierProduct(Tenant, Active, Base):
    __tablename__ = "supplier_products"
    __table_args__ = tenant_args(
        UniqueConstraint("company_id", "supplier_id", "product_id"), Index("ix_supplier_products_product", "product_id"),
        check("cost_not_negative", "unit_cost >= 0"), check("moq_positive", "min_order_qty > 0"),
        check("lead_time", "lead_time_mean_days > 0 AND lead_time_std_days >= 0"),
        refs={"supplier_id": "suppliers", "product_id": "products"})
    supplier_id: Mapped[int]
    product_id: Mapped[int]
    unit_cost: Mapped[Money]
    min_order_qty: Mapped[Qty]
    lead_time_mean_days: Mapped[Rate | None]      # missing until known; never guessed
    lead_time_std_days: Mapped[Rate | None]


class Retailer(Tenant, Active, Place, Base):
    __tablename__ = "retailers"
    __table_args__ = tenant_args(UniqueConstraint("company_id", "code"), Index("ix_retailers_warehouse", "warehouse_id"),
                                 check("window_order", "window_close > window_open"), *LOCATION,
                                 refs={"warehouse_id": "warehouses"})
    code: Mapped[Code]
    name: Mapped[Name]
    segment: Mapped[str | None] = mapped_column(String(50))
    warehouse_id: Mapped[int | None]
    phone: Mapped[str | None] = mapped_column(String(20))
    window_open: Mapped[time | None]
    window_close: Mapped[time | None]


class Vehicle(Tenant, Active, Base):
    __tablename__ = "vehicles"
    __table_args__ = tenant_args(
        UniqueConstraint("company_id", "code"), Index("ix_vehicles_warehouse", "warehouse_id"),
        check("capacity_positive", "capacity_kg > 0 AND capacity_m3 > 0"), check("mileage_positive", "km_per_litre > 0"),
        check("cost_not_negative", "fixed_cost_per_trip >= 0"), refs={"warehouse_id": "warehouses"})
    code: Mapped[Code]
    warehouse_id: Mapped[int]
    vehicle_type: Mapped[str] = mapped_column(String(50))
    capacity_kg: Mapped[Measure]
    capacity_m3: Mapped[Measure]
    km_per_litre: Mapped[Rate]
    fuel_type: Mapped[str] = mapped_column(String(20))
    fixed_cost_per_trip: Mapped[Money] = mapped_column(server_default="0")


class Driver(Tenant, Active, Base):
    __tablename__ = "drivers"
    __table_args__ = tenant_args(UniqueConstraint("company_id", "code"), Index("ix_drivers_warehouse", "warehouse_id"),
                                 check("cost_not_negative", "cost_per_trip >= 0"), refs={"warehouse_id": "warehouses"})
    code: Mapped[Code]
    name: Mapped[Name]
    warehouse_id: Mapped[int]
    phone: Mapped[str | None] = mapped_column(String(20))
    cost_per_trip: Mapped[Money] = mapped_column(server_default="0")
