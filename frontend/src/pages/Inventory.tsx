import { useState } from "react";
import { Link, NavLink, Route, Routes } from "react-router";
import { FormDialog, Picker, Search, Select, useOptions } from "../components/forms";
import { ErrorNote, Field, Loading, PageHeader, Pager, Table, useSubmit, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { formatDate, formatQty, formatTime } from "../lib/format";
import type { BatchRow, Movement, Product, StockRow } from "../lib/types";
import { useApi } from "../lib/useApi";
import { useList } from "../lib/useList";

const TYPES: Record<string, string> = {
  OPENING: "Opening stock", PURCHASE_RECEIPT: "Received", SALE: "Sold", SALE_CANCEL: "Sale cancelled", RETURN_IN: "Returned",
  DAMAGE: "Damaged", EXPIRY: "Expired", TRANSFER_OUT: "Transfer out", TRANSFER_IN: "Transfer in", ADJUSTMENT: "Adjusted",
};
const DOCUMENTS: Record<string, { path: string; label: string }> = {
  sales_order: { path: "/orders", label: "Sales order" }, purchase_order: { path: "/purchase-orders", label: "Purchase order" }, stock_transfer: { path: "/transfers", label: "Transfer" },
};

export function Inventory() {
  const me = useMe();
  const [recording, setRecording] = useState(false);
  const [version, setVersion] = useState(0);
  return (
    <>
      <PageHeader title="Inventory">
        {me.can("inventory:write") && (
          <button type="button" className="btn-primary" onClick={() => setRecording(true)}>
            Record movement
          </button>
        )}
      </PageHeader>
      <nav aria-label="Inventory" className="mb-4 flex gap-4 text-sm">
        {[["/inventory", "Current stock"], ["/inventory/movements", "Movements"]].map(([to, label]) => (
          <NavLink key={to} to={to!} end className={({ isActive }) => (isActive ? "font-semibold" : "text-brand underline underline-offset-4")}>
            {label}
          </NavLink>
        ))}
      </nav>
      <Routes>
        <Route index element={<Stock key={version} />} />
        <Route path="movements" element={<Movements key={version} />} />
      </Routes>
      {recording && (
        <MovementForm
          onClose={(saved) => {
            setRecording(false);
            if (saved) setVersion((v) => v + 1);
          }}
        />
      )}
    </>
  );
}

function Stock() {
  const list = useList<StockRow>("/inventory", ["q", "warehouse_id", "show"]);
  const warehouses = useOptions("/warehouses?size=200");
  const [open, setOpen] = useState<StockRow | null>(null);
  return (
    <>
      <div className="mb-4 flex flex-wrap gap-3">
        <Search label="Search stock" value={list.get("q")} onChange={(v) => list.set("q", v)} />
        <Select hideLabel label="Warehouse" empty="All warehouses" options={warehouses} value={list.get("warehouse_id")} onChange={(e) => list.set("warehouse_id", e.target.value)} />
        <Select hideLabel label="Show" options={[{ value: "all", label: "All stock" }, { value: "low", label: "Below minimum" }, { value: "expired", label: "With expired batches" }, { value: "damaged", label: "With damaged units" }]} value={list.get("show") || "all"} onChange={(e) => list.set("show", e.target.value)} />
      </div>
      {list.error && <ErrorNote error={list.error} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading />}
      {list.data && !list.error && (
        <div className="card" aria-busy={list.loading}>
          <Table
            rows={list.data.items.map((r) => ({ ...r, id: `${r.warehouse_id}-${r.product_id}` }))}
            empty={list.get("show") === "low" ? "Nothing is below its minimum. Products without a minimum are not checked." : "No stock matches."}
            columns={[
              { head: "SKU", cell: (r) => <span className="whitespace-nowrap">{r.sku}</span> },
              { head: "Product", cell: (r) => r.product_name },
              { head: "Warehouse", cell: (r) => r.warehouse_name },
              { head: "On hand", number: true, cell: (r) => formatQty(r.on_hand) },
              { head: "Reserved", number: true, cell: (r) => formatQty(r.reserved) },
              { head: "Expired", number: true, cell: (r) => formatQty(r.expired) },
              { head: "Available", number: true, cell: (r) => <strong className={r.min_stock && Number(r.available) < Number(r.min_stock) ? "text-danger" : ""}>{formatQty(r.available)}</strong> },
              { head: "Damaged", number: true, cell: (r) => formatQty(r.damaged) },
              { head: "Next expiry", cell: (r) => <span className="whitespace-nowrap">{formatDate(r.next_expiry)}</span> },
              { head: "Batches", cell: (r) => <button type="button" className="font-medium text-brand underline underline-offset-4" aria-label={`Batches of ${r.product_name}`} onClick={() => setOpen(r)}>View</button> },
            ]}
          />
          <Pager {...list.data} onPage={(p) => list.set("page", String(p))} />
        </div>
      )}
      {open && <Batches row={open} onClose={() => setOpen(null)} />}
    </>
  );
}

function Batches({ row, onClose }: { row: StockRow; onClose: () => void }) {
  const { data, error, reload } = useApi<BatchRow[]>(`/inventory/batches?warehouse_id=${row.warehouse_id}&product_id=${row.product_id}`);
  return (
    <section aria-label="Batches" className="card mt-6">
      <div className="flex items-center justify-between px-4 py-3">
        <h2 className="font-semibold">
          {row.product_name}, {row.warehouse_name}
        </h2>
        <button type="button" className="btn-plain" onClick={onClose}>
          Close
        </button>
      </div>
      {error && <ErrorNote error={error} onRetry={reload} />}
      {!data && !error && <Loading />}
      {data && (
        <Table
          rows={data.map((b) => ({ ...b, id: b.batch_id ?? 0 }))}
          empty="No stock left."
          columns={[
            { head: "Batch", cell: (b) => b.batch_code ?? "No batch" },
            { head: "Expiry", cell: (b) => <>{formatDate(b.expiry_date)}{b.is_expired && <strong className="ml-2 text-danger">Expired</strong>}</> },
            { head: "On hand", number: true, cell: (b) => formatQty(b.on_hand) },
            { head: "Reserved", number: true, cell: (b) => formatQty(b.reserved) },
            { head: "Damaged", number: true, cell: (b) => formatQty(b.damaged) },
          ]}
        />
      )}
    </section>
  );
}

function Movements() {
  const me = useMe();
  const list = useList<Movement>("/inventory/movements", ["q", "warehouse_id", "txn_type", "date_from", "date_to"]);
  const warehouses = useOptions("/warehouses?size=200");
  return (
    <>
      <div className="mb-4 flex flex-wrap gap-3">
        <Search label="Search movements" value={list.get("q")} onChange={(v) => list.set("q", v)} />
        <Select hideLabel label="Warehouse" empty="All warehouses" options={warehouses} value={list.get("warehouse_id")} onChange={(e) => list.set("warehouse_id", e.target.value)} />
        <Select hideLabel label="Type" empty="All types" options={Object.entries(TYPES).map(([value, label]) => ({ value, label }))} value={list.get("txn_type")} onChange={(e) => list.set("txn_type", e.target.value)} />
        <input type="date" aria-label="From date" className="input w-auto" value={list.get("date_from")} onChange={(e) => list.set("date_from", e.target.value)} />
        <input type="date" aria-label="To date" className="input w-auto" value={list.get("date_to")} onChange={(e) => list.set("date_to", e.target.value)} />
      </div>
      {list.error && <ErrorNote error={list.error} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading />}
      {list.data && !list.error && (
        <div className="card" aria-busy={list.loading}>
          <Table
            rows={list.data.items}
            empty="No movements match."
            columns={[
              { head: "Time", cell: (m) => <span className="whitespace-nowrap">{formatTime(m.created_at, me.company.timezone)}</span> },
              { head: "Type", cell: (m) => TYPES[m.txn_type] ?? m.txn_type },
              { head: "Product", cell: (m) => `${m.sku}  ${m.product_name}` },
              { head: "Warehouse", cell: (m) => m.warehouse_name },
              { head: "Batch", cell: (m) => m.batch_code ?? "None" },
              { head: "Good units", number: true, cell: (m) => signed(m.quantity) },
              { head: "Damaged units", number: true, cell: (m) => signed(m.damaged_quantity) },
              { head: "By", cell: (m) => m.user_name ?? "Data load" },
              { head: "Reason", cell: (m) => { const from = DOCUMENTS[m.reference_type ?? ""]; return from ? <Link className="text-brand underline underline-offset-4" to={`${from.path}/${m.reference_id}`}>{m.note ?? from.label}</Link> : (m.note ?? ""); } },
            ]}
          />
          <Pager {...list.data} onPage={(p) => list.set("page", String(p))} />
        </div>
      )}
    </>
  );
}
const signed = (v: string) => (Number(v) > 0 ? `+${formatQty(v)}` : formatQty(v));

const KINDS = [
  { value: "receipt", label: "Goods received" },
  { value: "opening", label: "Opening stock" },
  { value: "damage", label: "Good units became damaged" },
  { value: "dispose", label: "Damaged units thrown away" },
  { value: "expiry", label: "Expired batch written off" },
  { value: "adjustment", label: "Correction after counting" },
];
const START = { kind: "receipt", warehouse_id: "", quantity: "", batch_id: "", batch_code: "", expiry_date: "", unit_cost: "", note: "" };

function MovementForm({ onClose }: { onClose: (saved: boolean) => void }) {
  const toast = useToast();
  const costs = useMe().can("analytics:read");
  const { busy, error, fields, run } = useSubmit();
  const warehouses = useOptions("/warehouses?size=200&is_active=true");
  const [form, setForm] = useState(START);
  const [product, setProduct] = useState<Product | null>(null);
  const [key] = useState(() => crypto.randomUUID()); // sending the same form twice books it once
  const incoming = form.kind === "receipt" || form.kind === "opening";
  const batches = useApi<BatchRow[]>(!incoming && product && form.warehouse_id ? `/inventory/batches?warehouse_id=${form.warehouse_id}&product_id=${product.id}` : null);
  const bind = (name: keyof typeof START) => ({ value: form[name], error: fields[name], onChange: (e: { target: { value: string } }) => setForm((f) => ({ ...f, [name]: e.target.value })) });
  const save = () =>
    run(async () => {
      const wanted = ["quantity", "note", ...(incoming ? ["batch_code", "expiry_date", "unit_cost"] : [])] as (keyof typeof START)[];
      const values = Object.fromEntries(wanted.filter((k) => form[k].trim()).map((k) => [k, form[k].trim()]));
      await api("POST", "/inventory/movements", {
        ...values, kind: form.kind, warehouse_id: Number(form.warehouse_id), product_id: product?.id ?? 0,
        batch_id: !incoming && form.batch_id ? Number(form.batch_id) : null, idempotency_key: key,
      });
      toast("Movement recorded");
      onClose(true);
    });
  return (
    <FormDialog title="Record movement" submit="Record" {...{ busy, error }} shown={[...Object.keys(START), "product_id"]} onClose={() => onClose(false)} onSubmit={save}>
      <Select label="What happened" options={KINDS} {...bind("kind")} />
      <Select label="Warehouse" empty="Choose" required options={warehouses} {...bind("warehouse_id")} />
      <Picker<Product> label="Product" path="/products" value={product} error={fields.product_id} describe={(p) => `${p.sku}  ${p.name}`} onPick={(p) => { setProduct(p); setForm((f) => ({ ...f, batch_id: "" })); }} />
      {!incoming && (
        <Select label="Batch" empty="No batch" options={(batches.data ?? []).filter((b) => b.batch_id).map((b) => ({ value: b.batch_id!, label: `${b.batch_code}, ${formatQty(b.on_hand)} on hand, ${b.is_expired ? "expired" : "expires"} ${formatDate(b.expiry_date)}` }))} {...bind("batch_id")} />
      )}
      <Field label={form.kind === "adjustment" ? "Change in quantity" : "Quantity"} hint={form.kind === "adjustment" ? "Use a minus sign to remove units" : undefined} required inputMode="decimal" {...bind("quantity")} />
      {incoming && (
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={`Batch code${product?.shelf_life_days ? "" : " (optional)"}`} required={!!product?.shelf_life_days} {...bind("batch_code")} />
          <Field label={`Expiry date${product?.shelf_life_days ? "" : " (optional)"}`} type="date" {...bind("expiry_date")} />
          {costs && <Field label="Unit cost (optional)" inputMode="decimal" {...bind("unit_cost")} />}
        </div>
      )}
      <Field label={form.kind === "adjustment" ? "Reason" : "Note (optional)"} required={form.kind === "adjustment"} maxLength={300} {...bind("note")} />
    </FormDialog>
  );
}
