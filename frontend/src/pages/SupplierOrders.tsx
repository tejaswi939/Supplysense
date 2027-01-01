import { useState } from "react";
import { Link, useParams } from "react-router";
import { FormDialog, Select } from "../components/forms";
import { Badge, ErrorNote, Facts, Field, Loading, PageHeader, Pager, statusName, Table, useSubmit, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { formatDate, formatMoney, formatPercent, formatQty, todayIn } from "../lib/format";
import type { SupplierOrder, SupplierOrderRow } from "../lib/types";
import { useApi } from "../lib/useApi";
import { useList } from "../lib/useList";

const STATUSES: SupplierOrderRow["status"][] = ["placed", "partially_received", "received", "cancelled"];
const isOpen = (o: SupplierOrderRow) => o.status === "placed" || o.status === "partially_received";
const Promised = ({ order: o }: { order: SupplierOrderRow }) =>
  o.promised_date ? <span className="whitespace-nowrap">{formatDate(o.promised_date)}</span> : isOpen(o) ? <strong className="whitespace-nowrap text-danger">Please confirm</strong> : <>None</>;

/** The start page of a supplier's login. */
export function SupplierOrders() {
  const me = useMe();
  const list = useList<SupplierOrderRow>("/supplier/orders", ["status"]);
  return (
    <>
      <PageHeader title="My orders" />
      <p className="mb-4 text-sm text-muted">Orders that {me.company.name} placed with {me.supplier?.name ?? "you"}.</p>
      <div className="mb-4">
        <Select hideLabel label="Status" empty="All statuses" options={STATUSES.map((value) => ({ value, label: statusName(value) }))} value={list.get("status")} onChange={(e) => list.set("status", e.target.value)} />
      </div>
      {list.error && <ErrorNote error={list.error} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading />}
      {list.data && !list.error && (
        <div className="card" aria-busy={list.loading}>
          <Table
            rows={list.data.items}
            empty="No orders here."
            columns={[
              { head: "Order", cell: (o) => <Link className="font-medium whitespace-nowrap text-brand underline underline-offset-4" to={`/my-orders/${o.id}`}>{o.number}</Link> },
              { head: "Date", cell: (o) => <span className="whitespace-nowrap">{formatDate(o.order_date)}</span> },
              { head: "Deliver to", cell: (o) => o.warehouse_name },
              { head: "Status", cell: (o) => <Badge status={o.status} /> },
              { head: "Wanted on", cell: (o) => <span className="whitespace-nowrap">{formatDate(o.expected_date)}</span> },
              { head: "You promised", cell: (o) => <Promised order={o} /> },
              { head: "Total with GST", number: true, cell: (o) => formatMoney(o.total) },
            ]}
          />
          <Pager {...list.data} onPage={(p) => list.set("page", String(p))} />
        </div>
      )}
    </>
  );
}

export function SupplierOrderPage() {
  const { id } = useParams();
  const me = useMe();
  const toast = useToast();
  const { data, error, loading, reload } = useApi<SupplierOrder>(`/supplier/orders/${id}`);
  const { busy, error: failed, fields, run } = useSubmit();
  const [date, setDate] = useState<string | null>(null); // null: the form is closed
  if (error) return <ErrorNote error={error} onRetry={reload} />;
  if (loading || !data) return <Loading />;
  const today = todayIn(me.company.timezone);
  const first = data.promised_date ?? data.expected_date ?? today;
  const save = () => run(async () => {
    await api("POST", `/supplier/orders/${data.id}/confirm`, { promised_date: date });
    toast("Delivery date confirmed");
    setDate(null);
    reload();
  });
  return (
    <>
      <PageHeader title={`Order ${data.number}`}>
        {isOpen(data) && <button type="button" className="btn-primary" onClick={() => setDate(first < today ? today : first)}>{data.promised_date ? "Change delivery date" : "Confirm delivery date"}</button>}
      </PageHeader>
      <Facts items={[["Status", <Badge status={data.status} />], ["Date", formatDate(data.order_date)], ["Deliver to", data.warehouse_name], ["Wanted on", formatDate(data.expected_date)], ["You promised", <Promised order={data} />], ["Received", data.received_date ? formatDate(data.received_date) : "Not complete"], ["Before GST", formatMoney(data.net)], ["Total with GST", <strong>{formatMoney(data.total)}</strong>]]} />
      <div className="card">
        <Table
          rows={data.items}
          empty="No lines."
          columns={[
            { head: "Product", cell: (i) => <>{i.product_name}<div className="text-xs text-muted">{i.sku}</div></> },
            { head: "Ordered", number: true, cell: (i) => formatQty(i.qty_ordered) },
            { head: "Received good", number: true, cell: (i) => formatQty(i.qty_received) },
            { head: "Received damaged", number: true, cell: (i) => formatQty(i.qty_damaged) },
            { head: "Unit price", number: true, cell: (i) => formatMoney(i.unit_cost) },
            { head: "GST", number: true, cell: (i) => formatPercent(i.gst_rate) },
          ]}
        />
      </div>
      {date !== null && (
        <FormDialog title={`Delivery date of ${data.number}`} submit="Confirm date" busy={busy} error={failed} onClose={() => setDate(null)} onSubmit={save}>
          <Field label="Goods will arrive on" type="date" required min={today} error={fields.promised_date} value={date} onChange={(e) => setDate(e.target.value)} />
          <p className="text-sm text-muted">{me.company.name} sees this date. The date they asked for stays as it is.</p>
        </FormDialog>
      )}
    </>
  );
}
