import { Link, NavLink, useParams } from "react-router";
import { type FieldDef, ResourcePage, type Row } from "../components/Resource";
import { ErrorNote, Loading } from "../components/ui";
import { useMe } from "../lib/auth";
import { formatMoney, formatPercent, formatQty } from "../lib/format";
import { useApi } from "../lib/useApi";

const PLACE: FieldDef[] = [
  { name: "city", label: "City" },
  { name: "state", label: "State code", hint: "For example TS or KA" },
  { name: "latitude", label: "Latitude", type: "number" },
  { name: "longitude", label: "Longitude", type: "number" },
];
const place = (r: Row) => [r.city, r.state].filter(Boolean).join(", ") || "Not set";

function ProductTabs() {
  return (
    <nav aria-label="Products" className="mb-4 flex gap-4 text-sm">
      {[["/products", "All products"], ["/products/categories", "Categories"]].map(([to, label]) => (
        <NavLink key={to} to={to!} end className={({ isActive }) => (isActive ? "font-semibold" : "text-brand underline underline-offset-4")}>
          {label}
        </NavLink>
      ))}
    </nav>
  );
}

export function Products() {
  const costs = useMe().can("analytics:read");
  return (
    <ResourcePage
      title="Products"
      singular="product"
      path="/products"
      filter={{ name: "category_id", label: "Categories", options: "/categories?size=200" }}
      columns={[
        { head: "SKU", cell: (r) => <span className="whitespace-nowrap">{r.sku}</span> },
        { head: "Name", cell: (r) => r.name },
        { head: "Category", cell: (r) => r.category_name },
        ...(costs ? [{ head: "Cost", number: true, cell: (r: Row) => formatMoney(r.purchase_cost) }] : []),
        { head: "Price before GST", number: true, cell: (r) => formatMoney(r.selling_price) },
        { head: "GST", number: true, cell: (r) => formatPercent(r.gst_rate) },
        { head: "Minimum stock", number: true, cell: (r) => formatQty(r.min_stock) },
      ]}
      fields={[
        { name: "sku", label: "SKU", required: true },
        { name: "name", label: "Name", required: true },
        { name: "category_id", label: "Category", type: "select", required: true, options: "/categories?size=200" },
        { name: "unit", label: "Unit", required: true, start: "unit", hint: "For example case, kg or piece" },
        { name: "purchase_cost", label: "Purchase cost", type: "number", required: true },
        { name: "selling_price", label: "Selling price", type: "number", required: true, hint: "Before GST" },
        { name: "gst_rate", label: "GST %", type: "percent", required: true },
        { name: "shelf_life_days", label: "Shelf life in days", type: "number", hint: "If set, batches and expiry are tracked" },
        { name: "weight_kg", label: "Weight per unit, kg", type: "number" },
        { name: "volume_m3", label: "Volume per unit, m³", type: "number", hint: "Needed to check warehouse space" },
        { name: "min_stock", label: "Minimum stock", type: "number", hint: "Per warehouse" },
        { name: "max_stock", label: "Maximum stock", type: "number" },
      ]}
    >
      <ProductTabs />
    </ResourcePage>
  );
}

export function Categories() {
  return (
    <ResourcePage title="Categories" singular="category" path="/categories" hasActive={false} canDelete columns={[{ head: "Name", cell: (r) => r.name }]} fields={[{ name: "name", label: "Name", required: true }]}>
      <ProductTabs />
    </ResourcePage>
  );
}

export function Warehouses() {
  return (
    <ResourcePage
      title="Warehouses"
      singular="warehouse"
      path="/warehouses"
      columns={[
        { head: "Code", cell: (r) => r.code },
        { head: "Name", cell: (r) => r.name },
        { head: "Place", cell: place },
        { head: "Capacity", number: true, cell: (r) => `${formatQty(r.capacity_m3)} m³` },
        { head: "Used", number: true, cell: (r) => `${formatQty(Number(r.used_m3).toFixed(1))} m³ (${Math.round((r.used_m3 / r.capacity_m3) * 100)}%)` },
      ]}
      fields={[
        { name: "code", label: "Code", required: true },
        { name: "name", label: "Name", required: true },
        { name: "capacity_m3", label: "Capacity, m³", type: "number", required: true },
        { name: "holding_rate_annual", label: "Yearly holding cost %", type: "percent", hint: "Share of the stock value" },
        ...PLACE,
      ]}
    />
  );
}

export function Retailers() {
  return (
    <ResourcePage
      title="Retailers"
      singular="retailer"
      path="/retailers"
      filter={{ name: "warehouse_id", label: "Warehouses", options: "/warehouses?size=200" }}
      columns={[
        { head: "Code", cell: (r) => r.code },
        { head: "Name", cell: (r) => r.name },
        { head: "Segment", cell: (r) => (r.segment ?? "Not set").replace(/_/g, " ") },
        { head: "Warehouse", cell: (r) => r.warehouse_name ?? "Not set" },
        { head: "Place", cell: place },
        { head: "Delivery window", cell: (r) => (r.window_open && r.window_close ? `${r.window_open.slice(0, 5)} to ${r.window_close.slice(0, 5)}` : "Any time") },
      ]}
      fields={[
        { name: "code", label: "Code", required: true },
        { name: "name", label: "Name", required: true },
        { name: "warehouse_id", label: "Supplied from", type: "select", options: "/warehouses?size=200&is_active=true" },
        { name: "segment", label: "Segment" },
        { name: "phone", label: "Phone" },
        ...PLACE,
        { name: "window_open", label: "Deliveries from", type: "time" },
        { name: "window_close", label: "Deliveries until", type: "time" },
      ]}
    />
  );
}

export function Suppliers() {
  return (
    <ResourcePage
      title="Suppliers"
      singular="supplier"
      path="/suppliers"
      columns={[
        { head: "Code", cell: (r) => r.code },
        { head: "Name", cell: (r) => <Link className="font-medium text-brand underline underline-offset-4" to={`/suppliers/${r.id}`}>{r.name}</Link> },
        { head: "Place", cell: place },
        { head: "Phone", cell: (r) => r.phone ?? "Not set" },
        { head: "Email", cell: (r) => r.email ?? "Not set" },
      ]}
      fields={[
        { name: "code", label: "Code", required: true },
        { name: "name", label: "Name", required: true },
        { name: "city", label: "City" },
        { name: "state", label: "State code" },
        { name: "phone", label: "Phone" },
        { name: "email", label: "Email", type: "email" },
      ]}
    />
  );
}

export function Supplier() {
  const id = Number(useParams().id);
  const costs = useMe().can("analytics:read");
  const { data, error, loading, reload } = useApi<Row>(`/suppliers/${id}`);
  if (error) return <ErrorNote error={error} onRetry={reload} />;
  if (loading || !data) return <Loading />;
  return (
    <ResourcePage
      title={`Products from ${data.name}`}
      singular="supplied product"
      path="/supplier-products"
      extra={{ supplier_id: id }}
      columns={[
        { head: "SKU", cell: (r) => r.product_sku },
        { head: "Product", cell: (r) => r.product_name },
        ...(costs ? [{ head: "Unit cost", number: true, cell: (r: Row) => formatMoney(r.unit_cost) }] : []),
        { head: "Minimum order", number: true, cell: (r) => formatQty(r.min_order_qty) },
        { head: "Lead time", number: true, cell: (r) => (r.lead_time_mean_days ? `${formatQty(r.lead_time_mean_days)} days` : "Not known") },
        { head: "Varies by", number: true, cell: (r) => (r.lead_time_std_days ? `± ${formatQty(r.lead_time_std_days)} days` : "Not known") },
      ]}
      fields={[
        { name: "product_id", label: "Product", type: "picker", required: true, fixed: true, options: "/products?is_active=true", describe: (r) => `${r.sku}  ${r.name}`, current: (r) => `${r.product_sku}  ${r.product_name}` },
        { name: "unit_cost", label: "Unit cost", type: "number", required: true },
        { name: "min_order_qty", label: "Minimum order quantity", type: "number", required: true },
        { name: "lead_time_mean_days", label: "Average lead time, days", type: "number", hint: "Leave empty if not known" },
        { name: "lead_time_std_days", label: "Lead time variation, days", type: "number", hint: "Standard deviation" },
      ]}
    >
      <Link className="mb-4 inline-block text-sm text-brand underline underline-offset-4" to="/suppliers">All suppliers</Link>
    </ResourcePage>
  );
}
