import { type FormEvent, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { Cell, FormDialog, Picker, Search, Select, useOptions } from "../components/forms";
import { Badge, ErrorNote, Facts, Field, Loading, PageHeader, Pager, statusName, Table, useSubmit, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { formatDate, formatMoney, formatPercent, formatQty, todayIn } from "../lib/format";
import type { Named, Product, Purchase, PurchaseItem, PurchaseRow } from "../lib/types";
import { useApi } from "../lib/useApi";
import { useList } from "../lib/useList";

const STATUSES: PurchaseRow["status"][] = ["draft", "placed", "partially_received", "received", "cancelled"];
const Due = ({ order }: { order: PurchaseRow }) => <span className="whitespace-nowrap">{order.expected_date ? formatDate(order.expected_date) : "Not known"}{order.is_late && <strong className="ml-2 text-danger">Late</strong>}</span>;
const Promise_ = ({ order: o }: { order: PurchaseRow }) => <>{o.promised_date ? formatDate(o.promised_date) : "Not confirmed"}{o.promised_date && o.expected_date && o.promised_date > o.expected_date && <strong className="ml-2 text-danger">Later than expected</strong>}</>;
const left = (i: PurchaseItem) => Number(i.qty_ordered) - Number(i.qty_received) - Number(i.qty_damaged);

export function Purchases() {
  const me = useMe();
  const list = useList<PurchaseRow>("/purchase-orders", ["q", "status", "warehouse_id"]);
  const warehouses = useOptions("/warehouses?size=200");
  return (
    <>
      <PageHeader title="Purchase orders">{me.can("purchasing:write") && <Link className="btn-primary" to="/purchase-orders/new">New purchase order</Link>}</PageHeader>
      <div className="mb-4 flex flex-wrap gap-3">
        <Search label="Search purchase orders" value={list.get("q")} onChange={(v) => list.set("q", v)} />
        <Select hideLabel label="Status" empty="All statuses" options={STATUSES.map((value) => ({ value, label: statusName(value) }))} value={list.get("status")} onChange={(e) => list.set("status", e.target.value)} />
        <Select hideLabel label="Warehouse" empty="All warehouses" options={warehouses} value={list.get("warehouse_id")} onChange={(e) => list.set("warehouse_id", e.target.value)} />
      </div>
      {list.error && <ErrorNote error={list.error} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading />}
      {list.data && !list.error && (
        <div className="card" aria-busy={list.loading}>
          <Table
            rows={list.data.items}
            empty="No purchase orders match."
            columns={[
              { head: "Order", cell: (o) => <Link className="font-medium whitespace-nowrap text-brand underline underline-offset-4" to={`/purchase-orders/${o.id}`}>{o.number}</Link> },
              { head: "Date", cell: (o) => <span className="whitespace-nowrap">{formatDate(o.order_date)}</span> },
              { head: "Supplier", cell: (o) => o.supplier_name },
              { head: "Warehouse", cell: (o) => o.warehouse_name },
              { head: "Status", cell: (o) => <Badge status={o.status} /> },
              { head: "Expected", cell: (o) => <Due order={o} /> },
              { head: "Lines", number: true, cell: (o) => o.lines },
              ...(me.can("analytics:read") ? [{ head: "Total with GST", number: true, cell: (o: PurchaseRow) => formatMoney(o.total) }] : []),
            ]}
          />
          <Pager {...list.data} onPage={(p) => list.set("page", String(p))} />
        </div>
      )}
    </>
  );
}

const ASK = {
  cancel: { title: "Cancel", submit: "Cancel order", text: "Nothing has arrived yet, so no stock is affected. This cannot be undone.", done: "Purchase order cancelled" },
  close: { title: "Close", submit: "Close order", text: "The units that have not arrived are no longer expected. This cannot be undone.", done: "Purchase order closed" },
};

export function PurchasePage() {
  const { id } = useParams();
  const me = useMe();
  const toast = useToast();
  const { data, error, loading, reload } = useApi<Purchase>(`/purchase-orders/${id}`);
  const { busy, error: failed, run } = useSubmit();
  const [asking, setAsking] = useState<keyof typeof ASK | null>(null);
  const [receiving, setReceiving] = useState(false);
  if (error) return <ErrorNote error={error} onRetry={reload} />;
  if (loading || !data) return <Loading />;
  const step = (name: string, done: string) => run(async () => {
    await api("POST", `/purchase-orders/${data.id}/${name}`);
    toast(done);
    setAsking(null);
    reload();
  });
  const buy = me.can("purchasing:write");
  const costs = me.can("analytics:read");
  const s = data.status;
  const open = s === "placed" || s === "partially_received";
  return (
    <>
      <PageHeader title={`Purchase order ${data.number}`}>
        <div className="flex flex-wrap gap-2">
          {s === "draft" && buy && <Link className="btn-plain" to={`/purchase-orders/${data.id}/edit`}>Edit</Link>}
          {s === "draft" && buy && <button type="button" className="btn-primary" disabled={busy} onClick={() => step("place", "Marked as ordered")}>Mark as ordered</button>}
          {open && me.can("inventory:write") && <button type="button" className="btn-primary" onClick={() => setReceiving(true)}>Receive goods</button>}
          {s === "partially_received" && buy && <button type="button" className="btn-plain" onClick={() => setAsking("close")}>Close order</button>}
          {(s === "draft" || s === "placed") && buy && <button type="button" className="btn-plain text-danger" onClick={() => setAsking("cancel")}>Cancel order</button>}
        </div>
      </PageHeader>
      {failed && !asking && <div className="mb-4"><ErrorNote error={failed} onRetry={reload} /></div>}
      <Facts items={[["Status", <Badge status={s} />], ["Date", formatDate(data.order_date)], ["Supplier", data.supplier_name], ["Warehouse", data.warehouse_name], ["Expected", <Due order={data} />], ["Supplier promised", <Promise_ order={data} />], ["Received", data.received_date ? formatDate(data.received_date) : "Not complete"], ...(costs ? ([["Before GST", formatMoney(data.net)], ["Total with GST", <strong>{formatMoney(data.total)}</strong>]] as [string, React.ReactNode][]) : [])]} />
      {s === "draft" && <p className="mb-4 text-sm text-muted">SupplySense does not send the order. Send it to the supplier yourself, then mark it as ordered.</p>}
      <div className="card">
        <Table
          rows={data.items}
          empty="No lines."
          columns={[
            { head: "Product", cell: (i) => <>{i.product_name}<div className="text-xs text-muted">{i.sku}</div></> },
            { head: "Ordered", number: true, cell: (i) => formatQty(i.qty_ordered) },
            { head: "Received good", number: true, cell: (i) => formatQty(i.qty_received) },
            { head: "Received damaged", number: true, cell: (i) => formatQty(i.qty_damaged) },
            ...(costs ? [{ head: "Unit cost", number: true, cell: (i: PurchaseItem) => formatMoney(i.unit_cost) }] : []),
            { head: "GST", number: true, cell: (i) => formatPercent(i.gst_rate) },
          ]}
        />
      </div>
      {asking && (
        <FormDialog title={`${ASK[asking].title} purchase order ${data.number}?`} submit={ASK[asking].submit} danger busy={busy} error={failed} onClose={() => setAsking(null)} onSubmit={() => step(asking, ASK[asking].done)}>
          <p className="text-sm">{ASK[asking].text}</p>
        </FormDialog>
      )}
      {receiving && <Receive order={data} onClose={(saved) => { setReceiving(false); if (saved) reload(); }} />}
    </>
  );
}

function Receive({ order, onClose }: { order: Purchase; onClose: (saved: boolean) => void }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const [key] = useState(() => crypto.randomUUID()); // sending the same form twice books it once
  const [lines, setLines] = useState(() => order.items.filter((i) => left(i) > 0).map((item) => ({ item, quantity: String(left(item)), damaged: "", batch_code: "", expiry_date: "" })));
  const change = (n: number, part: object) => setLines((all) => all.map((l, i) => (i === n ? { ...l, ...part } : l)));
  const sent = lines.filter((l) => Number(l.quantity) || Number(l.damaged));
  const problem = (l: (typeof lines)[number], name: string) => fields[`lines.${sent.indexOf(l)}.${name}`];
  const save = () => run(async () => {
    await api("POST", `/purchase-orders/${order.id}/receive`, {
      idempotency_key: key,
      lines: sent.map((l) => ({ order_item_id: l.item.id, quantity: l.quantity || "0", damaged: l.damaged || "0", batch_code: l.batch_code.trim() || null, expiry_date: l.expiry_date || null })),
    });
    toast("Goods received");
    onClose(true);
  });
  return (
    <FormDialog title={`Receive ${order.number}`} submit="Book goods" {...{ busy, error }} onClose={() => onClose(false)} onSubmit={save}>
      <p className="text-sm text-muted">Enter what arrived today. Clear a quantity if the product did not arrive.</p>
      <div className="max-h-[50vh] space-y-5 overflow-y-auto pr-1">
        {lines.map((l, n) => (
          <fieldset key={`${l.item.id}-${n}`} className="border-t border-line pt-3">
            <legend className="float-left mb-2 w-full text-sm font-semibold">{l.item.product_name} <span className="font-normal text-muted">({formatQty(left(l.item))} expected)</span></legend>
            <div className="clear-both grid grid-cols-2 gap-3">
              <Field label="Good units" inputMode="decimal" error={problem(l, "quantity")} value={l.quantity} onChange={(e) => change(n, { quantity: e.target.value })} />
              <Field label="Damaged units" inputMode="decimal" error={problem(l, "damaged")} value={l.damaged} onChange={(e) => change(n, { damaged: e.target.value })} />
              <Field label={`Batch code${l.item.shelf_life_days ? "" : " (optional)"}`} error={problem(l, "batch_code")} value={l.batch_code} onChange={(e) => change(n, { batch_code: e.target.value })} />
              <Field label={`Expiry date${l.item.shelf_life_days ? "" : " (optional)"}`} type="date" error={problem(l, "expiry_date")} value={l.expiry_date} onChange={(e) => change(n, { expiry_date: e.target.value })} />
            </div>
            <button type="button" className="mt-2 text-sm text-brand underline underline-offset-4" onClick={() => setLines((all) => [...all.slice(0, n + 1), { ...l, quantity: "", damaged: "", batch_code: "", expiry_date: "" }, ...all.slice(n + 1)])}>Add another batch</button>
          </fieldset>
        ))}
      </div>
    </FormDialog>
  );
}

interface Line {
  key: number;
  product: Pick<Product, "id" | "name" | "sku"> | null;
  quantity: string;
  unit_cost: string;
}
interface Offer {
  product_id: number;
  unit_cost: string | null;
  min_order_qty: string;
}
let lineKey = 0;
const blank = (): Line => ({ key: ++lineKey, product: null, quantity: "", unit_cost: "" });

export function PurchaseForm() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const { data, error, reload } = useApi<Purchase>(id ? `/purchase-orders/${id}` : null);
  const product = params.get("product");
  if (!id && product) return <Prefilled key={params.toString()} product={product} warehouse={params.get("warehouse") ?? ""} />;
  if (error) return <ErrorNote error={error} onRetry={reload} />;
  if (id && !data) return <Loading />;
  if (data && data.status !== "draft") return <ErrorNote error={{ message: "Only a draft can be edited." }} />;
  return <Editor order={data} />;
}

interface Start {
  supplier: Named | null;
  warehouse_id: string;
  line: Line;
  note: string;
}
/** A new order for the product and warehouse that a link names. Only what is certain is filled in; the person checks and saves it. */
function Prefilled({ product: name, warehouse }: { product: string; warehouse: string }) {
  const products = useApi<{ items: Product[] }>(`/products?${new URLSearchParams({ q: name.slice(0, 100), is_active: "true", size: "200" })}`);
  const places = useApi<{ items: Named[] }>("/warehouses?size=200&is_active=true");
  const only = <T extends { name: string }>(items: T[] | undefined, wanted: string) => {
    const same = items?.filter((i) => i.name === wanted) ?? [];
    return same.length === 1 ? same[0]! : null;
  };
  const product = only(products.data?.items, name);
  const offers = useApi<{ items: (Offer & { supplier_id: number; supplier_name: string })[] }>(product ? `/supplier-products?product_id=${product.id}&is_active=true&size=200` : null);
  const error = products.error ?? places.error ?? offers.error;
  if (error) return <ErrorNote error={error} onRetry={() => { products.reload(); places.reload(); offers.reload(); }} />;
  if (!products.data || !places.data || (product && !offers.data)) return <Loading />;
  const sole = offers.data?.items.length === 1 ? offers.data.items[0]! : null;
  const note = !product ? `"${name}" could not be found as one product. Choose it below.`
    : !sole ? (offers.data!.items.length ? "Several suppliers sell this product. Choose one, and enter the quantity." : "No supplier has a price for this product yet. Choose one, and enter the quantity and the cost.")
    : "Filled in for the product you chose. The quantity is the supplier's minimum order: raise it if you need more. Nothing is saved until you create the draft.";
  return <Editor start={{ supplier: sole && { id: sole.supplier_id, name: sole.supplier_name }, warehouse_id: String(only(places.data.items, warehouse)?.id ?? ""), note,
    line: { ...blank(), product, quantity: sole ? String(Number(sole.min_order_qty)) : "" } }} />;
}

function Editor({ order, start }: { order?: Purchase; start?: Start }) {
  const me = useMe();
  const go = useNavigate();
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const warehouses = useOptions("/warehouses?size=200&is_active=true");
  const [supplier, setSupplier] = useState<Named | null>(order ? { id: order.supplier_id, name: order.supplier_name } : start?.supplier ?? null);
  const offers = useApi<{ items: Offer[] }>(supplier ? `/supplier-products?supplier_id=${supplier.id}&is_active=true&size=200` : null);
  const [head, setHead] = useState({ warehouse_id: order ? String(order.warehouse_id) : start?.warehouse_id ?? "", expected_date: order?.expected_date ?? "" });
  const [lines, setLines] = useState<Line[]>(() => order?.items.map((i) => ({ key: ++lineKey, product: { id: i.product_id, name: i.product_name, sku: i.sku }, quantity: String(Number(i.qty_ordered)), unit_cost: i.unit_cost === null ? "" : String(Number(i.unit_cost)) })) ?? [start?.line ?? blank()]);
  const change = (key: number, part: Partial<Line>) => setLines((all) => all.map((l) => (l.key === key ? { ...l, ...part } : l)));
  const used = lines.filter((l) => l.product);
  const offer = (l: Line) => (offers.loading ? undefined : offers.data?.items.find((o) => o.product_id === l.product?.id));
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const saved = await api<Purchase>(order ? "PUT" : "POST", order ? `/purchase-orders/${order.id}` : "/purchase-orders", {
        supplier_id: supplier?.id ?? 0, warehouse_id: Number(head.warehouse_id), expected_date: head.expected_date || null,
        items: used.map((l) => ({ product_id: l.product!.id, quantity: l.quantity, unit_cost: l.unit_cost || null })),
      });
      toast(order ? "Purchase order saved" : "Draft created");
      go(`/purchase-orders/${saved.id}`);
    });
  };
  const problem = (l: Line, name: string) => fields[`items.${used.indexOf(l)}.${name}`];
  return (
    <form onSubmit={submit}>
      <PageHeader title={order ? `Edit purchase order ${order.number}` : "New purchase order"} />
      {start && <p className="mb-4 rounded-md bg-brand-soft px-4 py-3 text-sm text-brand-dark">{start.note}</p>}
      {error && <div className="mb-4"><ErrorNote error={error} /></div>}
      <div className="card mb-6 grid gap-4 p-5 md:grid-cols-3">
        <Picker<Named> label="Supplier" path="/suppliers?is_active=true" value={supplier} error={fields.supplier_id} describe={(r) => r.name} onPick={setSupplier} />
        <Select label="Deliver to" empty="Choose" required options={warehouses} error={fields.warehouse_id} value={head.warehouse_id} onChange={(e) => setHead({ ...head, warehouse_id: e.target.value })} />
        <Field label="Expected on (optional)" type="date" min={todayIn(me.company.timezone)} hint="Empty: from the lead time" error={fields.expected_date} value={head.expected_date} onChange={(e) => setHead({ ...head, expected_date: e.target.value })} />
      </div>
      <fieldset className="card p-5">
        <legend className="sr-only">Products</legend>
        <div className="space-y-4">
          {lines.map((l, n) => {
            const o = offer(l);
            const low = o && Number(l.quantity) > 0 && Number(l.quantity) < Number(o.min_order_qty);
            return (
              <div key={l.key} className="grid grid-cols-2 items-start gap-3 md:grid-cols-[1fr_8rem_9rem_5rem]">
                <div className="col-span-2 md:col-span-1">
                  <Picker<Product> hideLabel={n > 0} label="Product" path="/products?is_active=true" value={l.product as Product | null} error={problem(l, "product_id")} describe={(p) => `${p.sku}  ${p.name}`} onPick={(p) => change(l.key, { product: p, unit_cost: "" })} />
                  {l.product && supplier && !offers.loading && <p className={`mt-1 text-xs ${low ? "text-danger" : "text-muted"}`}>{o ? `Minimum order ${formatQty(o.min_order_qty)}${o.unit_cost ? `, price ${formatMoney(o.unit_cost)}` : ""}` : "This supplier has no price for this product"}</p>}
                </div>
                <Cell first={n === 0} label="Quantity" required={!!l.product} value={l.quantity} error={problem(l, "quantity")} onChange={(v) => change(l.key, { quantity: v })} />
                <Cell first={n === 0} label="Unit cost" value={l.unit_cost} error={problem(l, "unit_cost")} onChange={(v) => change(l.key, { unit_cost: v })} />
                <button type="button" className={`text-sm text-danger underline underline-offset-4 ${n === 0 ? "md:mt-8" : "md:mt-2"}`} aria-label={`Remove line ${n + 1}`} onClick={() => setLines((all) => (all.length > 1 ? all.filter((x) => x.key !== l.key) : [blank()]))}>Remove</button>
              </div>
            );
          })}
        </div>
        <button type="button" className="btn-plain mt-4" onClick={() => setLines((all) => [...all, blank()])}>Add product</button>
        <p className="mt-3 text-sm text-muted">Without a unit cost, the supplier's price is used.</p>
      </fieldset>
      <div className="mt-6 flex flex-wrap items-center gap-4">
        <button type="submit" className="btn-primary" disabled={busy || !supplier || !used.length}>{busy ? "Saving" : order ? "Save order" : "Create draft"}</button>
        <Link className="btn-plain" to={order ? `/purchase-orders/${order.id}` : "/purchase-orders"}>Back</Link>
      </div>
    </form>
  );
}
