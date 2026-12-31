import { type FormEvent, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { Cell, FormDialog, Picker, Search, Select, useOptions } from "../components/forms";
import { Badge, ErrorNote, Field, Loading, PageHeader, Pager, Table, statusName, useSubmit, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { formatDate, formatMoney, formatPercent, formatQty, formatTime, todayIn } from "../lib/format";
import type { Order, OrderItem, OrderRow, OrderStatus, Product, Retailer } from "../lib/types";
import { useApi } from "../lib/useApi";
import { useList } from "../lib/useList";

const STATUSES: OrderStatus[] = ["draft", "confirmed", "dispatched", "delivered", "cancelled"];

export function Orders() {
  const me = useMe();
  const list = useList<OrderRow>("/sales/orders", ["q", "status", "warehouse_id", "date_from", "date_to"]);
  const warehouses = useOptions("/warehouses?size=200");
  return (
    <>
      <PageHeader title="Sales orders">
        {me.can("sales:write") && <Link className="btn-primary" to="/orders/new">New order</Link>}
      </PageHeader>
      <div className="mb-4 flex flex-wrap gap-3">
        <Search label="Search orders" value={list.get("q")} onChange={(v) => list.set("q", v)} />
        <Select hideLabel label="Status" empty="All statuses" options={STATUSES.map((value) => ({ value, label: statusName(value) }))} value={list.get("status")} onChange={(e) => list.set("status", e.target.value)} />
        <Select hideLabel label="Warehouse" empty="All warehouses" options={warehouses} value={list.get("warehouse_id")} onChange={(e) => list.set("warehouse_id", e.target.value)} />
        <input type="date" aria-label="From date" className="input w-auto" value={list.get("date_from")} onChange={(e) => list.set("date_from", e.target.value)} />
        <input type="date" aria-label="To date" className="input w-auto" value={list.get("date_to")} onChange={(e) => list.set("date_to", e.target.value)} />
      </div>
      {list.error && <ErrorNote error={list.error} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading />}
      {list.data && !list.error && (
        <div className="card" aria-busy={list.loading}>
          <Table
            rows={list.data.items}
            empty="No orders match."
            columns={[
              { head: "Order", cell: (o) => <Link className="font-medium whitespace-nowrap text-brand underline underline-offset-4" to={`/orders/${o.id}`}>{o.number}</Link> },
              { head: "Date", cell: (o) => <span className="whitespace-nowrap">{formatDate(o.order_date)}</span> },
              { head: "Retailer", cell: (o) => o.retailer_name },
              { head: "Warehouse", cell: (o) => o.warehouse_name },
              { head: "Status", cell: (o) => <Badge status={o.status} /> },
              { head: "Lines", number: true, cell: (o) => o.lines },
              { head: "Total with GST", number: true, cell: (o) => formatMoney(o.total) },
            ]}
          />
          <Pager {...list.data} onPage={(p) => list.set("page", String(p))} />
        </div>
      )}
    </>
  );
}

export function OrderPage() {
  const { id } = useParams();
  const me = useMe();
  const toast = useToast();
  const { data, error, loading, reload } = useApi<Order>(`/sales/orders/${id}`);
  const { busy, error: failed, run } = useSubmit();
  const [asking, setAsking] = useState(false);
  const [returning, setReturning] = useState<OrderItem | null>(null);
  if (error) return <ErrorNote error={error} onRetry={reload} />;
  if (loading || !data) return <Loading />;

  const step = (name: string, done: string, body?: object) =>
    run(async () => {
      await api("POST", `/sales/orders/${data.id}/${name}`, body);
      toast(done);
      setAsking(false);
      reload();
    });
  const sell = me.can("sales:write");
  const ship = me.can("inventory:write");
  const s = data.status;
  const onRoute = data.deliveries.some((d) => d.status === "planned" || d.status === "dispatched"); // then its route decides
  const supplied = s !== "draft" && s !== "cancelled";
  return (
    <>
      <PageHeader title={`Order ${data.number}`}>
        <div className="flex flex-wrap gap-2">
          {s === "draft" && sell && <Link className="btn-plain" to={`/orders/${data.id}/edit`}>Edit</Link>}
          {s === "draft" && sell && <button type="button" className="btn-primary" disabled={busy} onClick={() => step("confirm", "Order confirmed, stock reserved", { allow_partial: false })}>Confirm</button>}
          {s === "confirmed" && sell && !onRoute && <button type="button" className="btn-plain" disabled={busy} onClick={() => step("reopen", "Order reopened, stock released")}>Reopen</button>}
          {s === "confirmed" && ship && !onRoute && <button type="button" className="btn-primary" disabled={busy} onClick={() => step("dispatch", "Order dispatched")}>Dispatch</button>}
          {s === "dispatched" && ship && !onRoute && <button type="button" className="btn-primary" disabled={busy} onClick={() => step("deliver", "Order delivered")}>Mark delivered</button>}
          {(s === "draft" || s === "confirmed" || s === "dispatched") && sell && !onRoute && <button type="button" className="btn-plain text-danger" disabled={busy} onClick={() => setAsking(true)}>Cancel order</button>}
        </div>
      </PageHeader>
      {failed && !asking && (
        <div className="mb-4 space-y-3">
          <ErrorNote error={failed} onRetry={failed.code === "wrong_status" ? reload : undefined} />
          {failed.code === "insufficient_stock" && <button type="button" className="btn-plain" disabled={busy} onClick={() => step("confirm", "Order confirmed with the stock available", { allow_partial: true })}>Confirm with the stock available</button>}
        </div>
      )}
      <dl className="card mb-6 grid grid-cols-2 gap-4 p-5 text-sm md:grid-cols-4">
        {[["Status", <Badge key="s" status={s} />], ["Date", formatDate(data.order_date)], ["Retailer", data.retailer_name], ["Warehouse", data.warehouse_name], ["Before GST", formatMoney(data.net)], ["GST", formatMoney(data.gst)], ["Total", <strong key="t">{formatMoney(data.total)}</strong>], ["Reference", data.external_ref ?? "None"]].map(([k, v]) => (
          <div key={k as string}>
            <dt className="text-muted">{k}</dt>
            <dd className="mt-1">{v}</dd>
          </div>
        ))}
      </dl>
      {data.deliveries.length > 0 && (
        <section className="card mb-6">
          <h2 className="px-4 pt-4 font-semibold">Deliveries</h2>
          <Table rows={data.deliveries.map((d, id) => ({ ...d, id }))} empty="" columns={[
            { head: "Route", cell: (d) => (me.can("logistics:read") ? <Link className="text-brand underline underline-offset-4" to={`/routes/${d.route_id}`}>{d.route_number}</Link> : d.route_number) },
            { head: "Status", cell: (d) => <Badge status={d.status} /> },
            { head: "Planned arrival", cell: (d) => (d.planned_arrival ? formatTime(d.planned_arrival, me.company.timezone) : "Not known") },
          ]} />
        </section>
      )}
      {data.source === "import" && <p className="mb-4 text-sm text-muted">Imported from past records. This order did not change current stock.</p>}
      <div className="card">
        <Table
          rows={data.items}
          empty="No lines."
          columns={[
            { head: "Product", cell: (i) => <>{i.product_name}<div className="text-xs text-muted">{i.sku}{i.batches.length > 0 && `, batch ${i.batches.join(", ")}`}</div></> },
            { head: "Ordered", number: true, cell: (i) => formatQty(i.qty_ordered) },
            ...(supplied ? [{ head: "Supplied", number: true, cell: (i: OrderItem) => <span className={Number(i.qty_fulfilled) < Number(i.qty_ordered) ? "font-semibold text-danger" : ""}>{formatQty(i.qty_fulfilled)}</span> }] : []),
            { head: "Price", number: true, cell: (i) => formatMoney(i.unit_price) },
            { head: "Discount", number: true, cell: (i) => formatPercent(i.discount_rate) },
            { head: "GST", number: true, cell: (i) => formatPercent(i.gst_rate) },
            { head: "Amount before GST", number: true, cell: (i) => formatMoney(i.net) },
            ...(s === "delivered" ? [{ head: "Returned", number: true, cell: (i: OrderItem) => <>{formatQty(i.qty_returned)}{sell && Number(i.qty_returned) < Number(i.qty_fulfilled) && <button type="button" className="ml-3 text-brand underline underline-offset-4" aria-label={`Return ${i.product_name}`} onClick={() => setReturning(i)}>Return</button>}</> }] : []),
          ]}
        />
      </div>
      {data.returns.length > 0 && (
        <section className="card mt-6">
          <h2 className="px-4 pt-4 font-semibold">Returns</h2>
          <Table rows={data.returns} empty="" columns={[{ head: "Date", cell: (r) => formatDate(r.return_date) }, { head: "Product", cell: (r) => r.product_name }, { head: "Quantity", number: true, cell: (r) => formatQty(r.quantity) }, { head: "Reason", cell: (r) => r.reason.replace(/_/g, " ") }, { head: "Condition", cell: (r) => (r.disposition === "restock" ? "Good, back in stock" : "Damaged") }]} />
        </section>
      )}
      {asking && (
        <FormDialog title={`Cancel order ${data.number}?`} submit="Cancel order" danger busy={busy} error={failed} onClose={() => setAsking(false)} onSubmit={() => step("cancel", "Order cancelled")}>
          <p className="text-sm">{s === "dispatched" ? "The goods will be booked back into the warehouse." : s === "confirmed" ? "The reserved stock will be released." : "No stock is affected."} This cannot be undone.</p>
        </FormDialog>
      )}
      {returning && <ReturnForm order={data} item={returning} onClose={(saved) => { setReturning(null); if (saved) reload(); }} />}
    </>
  );
}

function ReturnForm({ order, item, onClose }: { order: Order; item: OrderItem; onClose: (saved: boolean) => void }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const [form, setForm] = useState({ quantity: "", reason: "", disposition: "restock" });
  const left = Number(item.qty_fulfilled) - Number(item.qty_returned);
  const save = () =>
    run(async () => {
      await api("POST", `/sales/orders/${order.id}/returns`, { ...form, order_item_id: item.id });
      toast("Return recorded");
      onClose(true);
    });
  return (
    <FormDialog title={`Return ${item.product_name}`} submit="Record return" {...{ busy, error }} shown={["quantity", "reason"]} onClose={() => onClose(false)} onSubmit={save}>
      <Field label="Quantity" required inputMode="decimal" hint={`At most ${formatQty(left)}`} error={fields.quantity} value={form.quantity} onChange={(e) => setForm({ ...form, quantity: e.target.value })} />
      <Field label="Reason" required maxLength={200} error={fields.reason} value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} />
      <Select label="Condition" options={[{ value: "restock", label: "Good, back into stock" }, { value: "damaged", label: "Damaged" }]} value={form.disposition} onChange={(e) => setForm({ ...form, disposition: e.target.value })} />
    </FormDialog>
  );
}

interface Line {
  key: number;
  product: Pick<Product, "id" | "name" | "sku" | "gst_rate"> | null;
  quantity: string;
  unit_price: string;
  discount: string;
}
let lineKey = 0;
const blank = (): Line => ({ key: ++lineKey, product: null, quantity: "", unit_price: "", discount: "" });

export function OrderForm() {
  const { id } = useParams();
  const { data, error, reload } = useApi<Order>(id ? `/sales/orders/${id}` : null);
  if (error) return <ErrorNote error={error} onRetry={reload} />;
  if (id && !data) return <Loading />;
  if (data && data.status !== "draft") return <ErrorNote error={{ message: "Only a draft order can be edited. Reopen it first." }} />;
  return <OrderEditor order={data} />;
}

function OrderEditor({ order }: { order?: Order }) {
  const me = useMe();
  const go = useNavigate();
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const warehouses = useOptions("/warehouses?size=200&is_active=true");
  const [retailer, setRetailer] = useState<Pick<Retailer, "id" | "name" | "warehouse_id"> | null>(order ? { id: order.retailer_id, name: order.retailer_name, warehouse_id: order.warehouse_id } : null);
  const [head, setHead] = useState({ warehouse_id: order ? String(order.warehouse_id) : "", order_date: order?.order_date ?? todayIn(me.company.timezone), external_ref: order?.external_ref ?? "" });
  const [lines, setLines] = useState<Line[]>(() => order?.items.map((i) => ({ key: ++lineKey, product: { id: i.product_id, name: i.product_name, sku: i.sku, gst_rate: i.gst_rate }, quantity: String(Number(i.qty_ordered)), unit_price: String(Number(i.unit_price)), discount: String(+(Number(i.discount_rate) * 100).toFixed(2)) })) ?? [blank()]);
  const change = (key: number, part: Partial<Line>) => setLines((all) => all.map((l) => (l.key === key ? { ...l, ...part } : l)));
  const used = lines.filter((l) => l.product);
  const total = used.reduce((sum, l) => sum + (Number(l.quantity) || 0) * (Number(l.unit_price) || 0) * (1 - (Number(l.discount) || 0) / 100) * (1 + Number(l.product!.gst_rate)), 0);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const saved = await api<Order>(order ? "PUT" : "POST", order ? `/sales/orders/${order.id}` : "/sales/orders", {
        retailer_id: retailer?.id ?? 0,
        warehouse_id: head.warehouse_id ? Number(head.warehouse_id) : null,
        order_date: head.order_date || null,
        external_ref: head.external_ref.trim() || null,
        priority: order?.priority ?? 0,
        items: used.map((l) => ({ product_id: l.product!.id, quantity: l.quantity, unit_price: l.unit_price || null, discount_rate: l.discount ? (Number(l.discount) / 100).toFixed(4) : 0 })),
      });
      toast(order ? "Order saved" : "Draft order created");
      go(`/orders/${saved.id}`);
    });
  };
  const lineError = (l: Line) => {
    const n = used.indexOf(l);
    return n < 0 ? undefined : Object.entries(fields).find(([k]) => k.startsWith(`items.${n}.`))?.[1];
  };
  return (
    <form onSubmit={submit}>
      <PageHeader title={order ? `Edit order ${order.number}` : "New order"} />
      {error && <div className="mb-4"><ErrorNote error={error} /></div>}
      <div className="card mb-6 grid gap-4 p-5 md:grid-cols-2">
        <Picker<Pick<Retailer, "id" | "name" | "warehouse_id">> label="Retailer" path="/retailers?is_active=true" value={retailer} error={fields.retailer_id && "Choose a retailer"} describe={(r) => r.name} onPick={(r) => { setRetailer(r); setHead((h) => ({ ...h, warehouse_id: r?.warehouse_id ? String(r.warehouse_id) : h.warehouse_id })); }} />
        <Select label="Warehouse" empty="The retailer's warehouse" options={warehouses} error={fields.warehouse_id} value={head.warehouse_id} onChange={(e) => setHead({ ...head, warehouse_id: e.target.value })} />
        <Field label="Order date" type="date" required max={todayIn(me.company.timezone)} error={fields.order_date} value={head.order_date} onChange={(e) => setHead({ ...head, order_date: e.target.value })} />
        <Field label="Customer reference (optional)" maxLength={50} error={fields.external_ref} value={head.external_ref} onChange={(e) => setHead({ ...head, external_ref: e.target.value })} />
      </div>
      <fieldset className="card p-5">
        <legend className="sr-only">Products</legend>
        <div className="space-y-4">
          {lines.map((l, n) => (
            <div key={l.key} className="grid grid-cols-2 items-start gap-3 md:grid-cols-[1fr_7rem_8rem_7rem_5rem]">
              <div className="col-span-2 md:col-span-1">
                <Picker<Product> hideLabel={n > 0} label="Product" path="/products?is_active=true" value={l.product as Product | null} error={lineError(l)} describe={(p) => `${p.sku}  ${p.name}`} onPick={(p) => change(l.key, { product: p, unit_price: p ? String(Number(p.selling_price)) : "" })} />
              </div>
              <Cell first={n === 0} label="Quantity" required={!!l.product} value={l.quantity} onChange={(v) => change(l.key, { quantity: v })} />
              <Cell first={n === 0} label="Price" value={l.unit_price} onChange={(v) => change(l.key, { unit_price: v })} />
              <Cell first={n === 0} label="Discount %" value={l.discount} onChange={(v) => change(l.key, { discount: v })} />
              <button type="button" className={`text-sm text-danger underline underline-offset-4 ${n === 0 ? "md:mt-8" : "md:mt-2"}`} aria-label={`Remove line ${n + 1}`} onClick={() => setLines((all) => (all.length > 1 ? all.filter((x) => x.key !== l.key) : [blank()]))}>Remove</button>
            </div>
          ))}
        </div>
        <button type="button" className="btn-plain mt-4" onClick={() => setLines((all) => [...all, blank()])}>Add product</button>
      </fieldset>
      <div className="mt-6 flex flex-wrap items-center gap-4">
        <button type="submit" className="btn-primary" disabled={busy || !retailer || !used.length}>{busy ? "Saving" : order ? "Save order" : "Create draft"}</button>
        <Link className="btn-plain" to={order ? `/orders/${order.id}` : "/orders"}>Back</Link>
        <span className="text-sm">Estimated total with GST: <strong className="tabular-nums">{formatMoney(total)}</strong></span>
      </div>
    </form>
  );
}
