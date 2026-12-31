import { useState } from "react";
import { Link } from "react-router";
import { Search, Select, useOptions } from "../components/forms";
import { ErrorNote, Loading, PageHeader, Pager, Table, useSubmit, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { formatCount, formatDate, formatMoney, formatQty, formatTime } from "../lib/format";
import type { Recommendation, ReplenishmentStatus } from "../lib/types";
import { useApi } from "../lib/useApi";
import { useList } from "../lib/useList";

const NOTES: Record<string, string> = {
  raised_to_minimum_order: "Raised to the supplier's minimum order.",
  limited_by_max_stock: "Limited by the product's maximum stock.",
  above_max_stock: "The supplier's minimum order goes above the maximum stock.",
  lead_time_variation_unknown: "The lead time variation is not known, so late deliveries are not covered.",
  may_expire: "At this rate part of the stock may expire before it is sold.",
};
const LEVELS = [{ value: "0.9", label: "90%" }, { value: "0.95", label: "95%" }, { value: "0.98", label: "98%" }, { value: "0.99", label: "99%" }];
const DAYS = [{ value: "3", label: "3 days" }, { value: "7", label: "7 days" }, { value: "14", label: "14 days" }, { value: "30", label: "30 days" }];
type Doc = { id: number; number: string };

export function Replenishment() {
  const me = useMe();
  const toast = useToast();
  const status = useApi<ReplenishmentStatus>("/replenishment/status");
  const list = useList<Recommendation>("/replenishment", ["q", "warehouse_id", "source", "urgent"]);
  const warehouses = useOptions("/warehouses?size=200");
  const { busy, error, run } = useSubmit();
  const [own, setOwn] = useState<{ review?: string; service?: string }>({});
  const [chosen, setChosen] = useState<Set<number>>(new Set());
  const [made, setMade] = useState<{ purchase_orders: Doc[]; transfers: Doc[] } | null>(null);
  const write = me.can("purchasing:write");
  const costs = me.can("analytics:read");
  const s = status.data;
  const review = own.review ?? String(s?.review_days ?? 7);
  const service = own.service ?? String(s?.service_level ?? 0.95);
  const rows = list.data?.items ?? [];
  const ids = rows.filter((r) => chosen.has(r.id)).map((r) => r.id); // only what is on screen can be acted on
  const refresh = () => {
    setChosen(new Set());
    status.reload();
    list.reload();
  };
  const calculate = () => run(async () => {
    const { created } = await api<{ created: number }>("POST", "/replenishment/calculate", { review_days: Number(review), service_level: Number(service) });
    toast(created ? created === 1 ? "1 recommendation" : `${formatCount(created)} recommendations` : "Nothing needs to be ordered now");
    setMade(null);
    list.set("page", "1");
    refresh();
  });
  const accept = () => run(async () => {
    setMade(await api("POST", "/replenishment/accept", { ids }));
    refresh();
  });
  const reject = () => run(async () => {
    await api("POST", "/replenishment/reject", { ids });
    toast("Recommendations rejected");
    refresh();
  });
  const toggle = (id: number) => setChosen((old) => {
    const next = new Set(old);
    if (!next.delete(id)) next.add(id);
    return next;
  });
  return (
    <>
      <PageHeader title="Replenishment" />
      {status.error && <ErrorNote error={status.error} onRetry={status.reload} />}
      {s && (
        <section aria-label="Calculation" className="card mb-6 p-5 text-sm">
          <p>
            {s.forecast_until ? <>Based on the <Link className="text-brand underline underline-offset-4" to="/forecast">daily forecast</Link> with orders until {formatDate(s.forecast_until)}.</> : <>A <Link className="text-brand underline underline-offset-4" to="/forecast">daily forecast</Link> is needed first.</>}
            {s.calculated_at && ` Last recommendations: ${formatTime(s.calculated_at, me.company.timezone)}.`}
          </p>
          {write && (
            <div className="mt-4 flex flex-wrap items-end gap-3">
              <div className="w-44"><Select label="You order every" options={DAYS} value={review} onChange={(e) => setOwn({ ...own, review: e.target.value })} /></div>
              <div className="w-44"><Select label="Target: demand covered" options={LEVELS} value={service} onChange={(e) => setOwn({ ...own, service: e.target.value })} /></div>
              <button type="button" className="btn-primary" disabled={busy || !s.forecast_until} onClick={calculate}>{busy ? "Please wait" : "Calculate"}</button>
            </div>
          )}
          {s.no_supplier > 0 && <p className="mt-4 text-amber-950">{s.no_supplier === 1 ? "1 forecast product has" : `${formatCount(s.no_supplier)} forecast products have`} no supplier with a known lead time, so nothing is recommended there.</p>}
        </section>
      )}
      {error && <div className="mb-4"><ErrorNote error={error} onRetry={error.code === "changed" ? refresh : undefined} /></div>}
      {made && (
        <div role="status" className="mb-4 rounded-md bg-brand-soft px-4 py-3 text-sm">
          Drafts created. Check them and place them:{" "}
          {[...made.purchase_orders.map((d) => ["/purchase-orders", d] as const), ...made.transfers.map((d) => ["/transfers", d] as const)].map(([path, d]) => (
            <Link key={path + d.id} className="mr-3 font-medium text-brand underline underline-offset-4" to={`${path}/${d.id}`}>{d.number}</Link>
          ))}
        </div>
      )}
      <div className="mb-4 flex flex-wrap gap-3">
        <Search label="Search recommendations" value={list.get("q")} onChange={(v) => list.set("q", v)} />
        <Select hideLabel label="Warehouse" empty="All warehouses" options={warehouses} value={list.get("warehouse_id")} onChange={(e) => list.set("warehouse_id", e.target.value)} />
        <Select hideLabel label="Source" empty="Buy or transfer" options={[{ value: "supplier", label: "Buy" }, { value: "transfer", label: "Transfer" }]} value={list.get("source")} onChange={(e) => list.set("source", e.target.value)} />
        <Select hideLabel label="Urgency" empty="All" options={[{ value: "true", label: "Urgent only" }]} value={list.get("urgent")} onChange={(e) => list.set("urgent", e.target.value)} />
      </div>
      {write && rows.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-3 text-sm">
          <button type="button" className="btn-plain" onClick={() => setChosen(ids.length === rows.length ? new Set() : new Set(rows.map((r) => r.id)))}>{ids.length === rows.length ? "Select none" : "Select this page"}</button>
          <button type="button" className="btn-primary" disabled={busy || !ids.length} onClick={accept}>Create draft orders</button>
          <button type="button" className="btn-plain" disabled={busy || !ids.length} onClick={reject}>Reject</button>
          <span className="text-muted">{ids.length} selected</span>
        </div>
      )}
      {list.error && <ErrorNote error={list.error} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading />}
      {list.data && !list.error && (
        <div className="card" aria-busy={list.loading}>
          <Table
            rows={rows}
            empty="No open recommendations."
            columns={[
              ...(write ? [{ head: "Select", cell: (r: Recommendation) => <input type="checkbox" className="size-4 accent-brand" aria-label={`Select ${r.product_name}, ${r.warehouse_name}`} checked={chosen.has(r.id)} onChange={() => toggle(r.id)} /> }] : []),
              { head: "Product", cell: (r) => <>{r.product_name}<div className="text-xs text-muted">{r.sku}, {r.warehouse_name}</div><Why row={r} /></> },
              { head: "Stock lasts", number: true, cell: (r) => <>{r.explanation.days_left === null ? "No demand" : `${formatQty(r.explanation.days_left)} days`}{r.explanation.urgent && <div className="font-semibold text-danger">Urgent</div>}</> },
              { head: "Recommended", cell: (r) => <>{r.source === "supplier" ? "Buy" : "Transfer"} <strong className="tabular-nums">{formatQty(r.quantity)}</strong><div className="text-xs text-muted">from {r.source_name}</div></> },
              { head: "Expected by", cell: (r) => <span className="whitespace-nowrap">{r.expected_date ? formatDate(r.expected_date) : "Not known"}</span> },
              ...(costs ? [{ head: "Cost before GST", number: true, cell: (r: Recommendation) => (r.expected_cost === null ? "Not known" : formatMoney(r.expected_cost)) }] : []),
            ]}
          />
          <Pager {...list.data} onPage={(p) => list.set("page", String(p))} />
        </div>
      )}
      <p className="mt-3 max-w-3xl text-sm text-muted">Urgent: the stock is expected to run out before a new order can arrive. The target is a goal, not a promise: demand can change faster than the past shows.</p>
    </>
  );
}

function Why({ row }: { row: Recommendation }) {
  const e = row.explanation;
  return (
    <details className="mt-1 text-xs">
      <summary className="cursor-pointer text-brand">Why this quantity?</summary>
      <ul className="mt-1 max-w-md list-disc space-y-0.5 pl-4 text-muted">
        <li>Available now {formatQty(e.available)}, on the way or in drafts {formatQty(e.incoming)}{e.leaving > 0 && `, leaving in draft transfers ${formatQty(e.leaving)}`}.</li>
        <li>Expected demand is {formatQty(e.per_day)} a day, so {formatQty(e.expected_demand)} in {e.days} days: {formatQty(e.lead_time_days)} days of lead time, plus {e.review_days} until you order again.</li>
        <li>Safety stock of {formatQty(e.safety_stock)} for the {+(e.service_level * 100).toFixed(1)}% target.</li>
        <li>Order below {formatQty(e.order_level)}, fill up to {formatQty(e.order_up_to)}.</li>
        {e.notes.map((n) => <li key={n} className="text-ink">{NOTES[n] ?? n}</li>)}
      </ul>
    </details>
  );
}
