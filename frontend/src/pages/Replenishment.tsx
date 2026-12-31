import { useState } from "react";
import { Link } from "react-router";
import { Search, Select, useOptions } from "../components/forms";
import { ErrorNote, Field, Loading, PageHeader, Pager, Table, useSubmit, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { formatCount, formatDate, formatMoney, formatQty, formatTime } from "../lib/format";
import type { Recommendation, ReplenishmentStatus, SupplierRecord } from "../lib/types";
import { useApi } from "../lib/useApi";
import { useList } from "../lib/useList";

const NOTES: Record<string, string> = {
  raised_to_minimum_order: "Raised to the supplier's minimum order.",
  limited_by_max_stock: "Limited by the product's maximum stock.",
  above_max_stock: "The supplier's minimum order goes above the maximum stock.",
  lead_time_variation_unknown: "The lead time variation is not known, so late deliveries are not covered.",
  limited_by_space: "Reduced to what fits into the warehouse.",
  limited_by_budget: "Reduced to what the budget leaves.",
  shared_fairly: "The spare stock is not enough for every warehouse, so it is shared: all of them last equally long.",
  size_unknown: "The product has no volume, so the space was not checked.",
  may_expire: "At this rate part of the stock may expire before it is sold.",
};
const LEVELS = [{ value: "0.9", label: "90%" }, { value: "0.95", label: "95%" }, { value: "0.98", label: "98%" }, { value: "0.99", label: "99%" }];
const DAYS = [{ value: "3", label: "3 days" }, { value: "7", label: "7 days" }, { value: "14", label: "14 days" }, { value: "30", label: "30 days" }];
const LATE = [{ value: "0", label: "Price only" }, { value: "0.1", label: "Up to 10% dearer" }, { value: "0.25", label: "Up to 25% dearer" }, { value: "0.5", label: "Up to 50% dearer" }];
type Doc = { id: number; number: string };

export function Replenishment() {
  const me = useMe();
  const toast = useToast();
  const status = useApi<ReplenishmentStatus>("/replenishment/status");
  const list = useList<Recommendation>("/replenishment", ["q", "warehouse_id", "source", "urgent", "postponed"]);
  const warehouses = useOptions("/warehouses?size=200");
  const { busy, error, run } = useSubmit();
  const [own, setOwn] = useState<{ review?: string; service?: string; budget?: string; late?: string }>({});
  const [chosen, setChosen] = useState<Set<number>>(new Set());
  const [made, setMade] = useState<{ purchase_orders: Doc[]; transfers: Doc[] } | null>(null);
  const write = me.can("purchasing:write");
  const costs = me.can("analytics:read");
  const s = status.data;
  const review = own.review ?? String(s?.review_days ?? 7);
  const service = own.service ?? String(s?.service_level ?? 0.95);
  const budget = own.budget ?? s?.budget ?? "";
  const late = own.late ?? String(s?.late_weight ?? 0.1);
  const waiting = list.get("postponed") === "true"; // shown to explain them; they cannot be ordered
  const rows = list.data?.items ?? [];
  const ids = rows.filter((r) => chosen.has(r.id)).map((r) => r.id); // only what is on screen can be acted on
  const stale = busy || list.loading; // the rows on screen are about to change
  const refresh = () => {
    setChosen(new Set());
    status.reload();
    list.reload();
  };
  const calculate = () => run(async () => {
    const { created } = await api<{ created: number }>("POST", "/replenishment/calculate", { review_days: Number(review), service_level: Number(service), budget: budget.trim() || null, late_weight: Number(late) });
    toast(created ? created === 1 ? "1 recommendation" : `${formatCount(created)} recommendations` : "Nothing can be ordered now");
    setMade(null);
    list.set("postponed", "");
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
              {costs && <div className="w-44"><Field label="Budget before GST, ₹" inputMode="decimal" placeholder="No limit" error={error?.fields?.budget} value={budget} onChange={(e) => setOwn({ ...own, budget: e.target.value })} /></div>}
              <div className="w-48"><Select label="Always late counts as" options={LATE} value={late} onChange={(e) => setOwn({ ...own, late: e.target.value })} /></div>
              <button type="button" className="btn-primary" disabled={busy || !s.forecast_until} onClick={calculate}>{busy ? "Please wait" : "Calculate"}</button>
            </div>
          )}
          {s.cost !== null && s.open > 0 && <p className="mt-4">Open purchases: <strong className="tabular-nums">{formatMoney(s.cost)}</strong> before GST.</p>}
          {s.postponed > 0 && (
            <p className="mt-4 text-amber-950">
              {s.postponed === 1 ? "1 purchase does" : `${formatCount(s.postponed)} purchases do`} not fit into the budget or the warehouse{s.postponed_cost !== null && ` (${formatMoney(s.postponed_cost)})`}.{" "}
              <button type="button" className="text-brand underline underline-offset-4" onClick={() => list.set("postponed", waiting ? "" : "true")}>{waiting ? "Back to what can be ordered" : "Show them"}</button>
            </p>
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
      {write && !waiting && rows.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-3 text-sm">
          <button type="button" className="btn-plain" disabled={stale} onClick={() => setChosen(ids.length === rows.length ? new Set() : new Set(rows.map((r) => r.id)))}>{ids.length === rows.length ? "Select none" : "Select this page"}</button>
          <button type="button" className="btn-primary" disabled={stale || !ids.length} onClick={accept}>Create draft orders</button>
          <button type="button" className="btn-plain" disabled={stale || !ids.length} onClick={reject}>Reject</button>
          <span className="text-muted">{ids.length} selected</span>
        </div>
      )}
      {list.error && <ErrorNote error={list.error} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading />}
      {list.data && !list.error && (
        <div className="card" aria-busy={list.loading}>
          <Table
            rows={rows}
            empty={waiting ? "Nothing is postponed." : "No open recommendations."}
            columns={[
              ...(write && !waiting ? [{ head: "Select", cell: (r: Recommendation) => <input type="checkbox" className="size-4 accent-brand" aria-label={`Select ${r.product_name}, ${r.warehouse_name}`} checked={chosen.has(r.id)} onChange={() => toggle(r.id)} /> }] : []),
              { head: "Product", cell: (r) => <>{r.product_name}<div className="text-xs text-muted">{r.sku}, {r.warehouse_name}</div><Why row={r} /></> },
              { head: "Stock lasts", number: true, cell: (r) => <>{r.explanation.days_left === null ? "No demand" : `${formatQty(r.explanation.days_left)} days`}{r.explanation.urgent && <div className="font-semibold text-danger">Urgent</div>}</> },
              { head: waiting ? "Needed" : "Recommended", cell: (r) => <>{r.source === "supplier" ? "Buy" : "Transfer"} <strong className="tabular-nums">{formatQty(r.quantity)}</strong><div className="text-xs text-muted">from {r.source_name}</div>{r.explanation.postponed && <div className="text-xs font-medium text-amber-950">{r.explanation.postponed === "space" ? "No space in the warehouse" : "Not within the budget"}</div>}</> },
              { head: "Expected by", cell: (r) => <span className="whitespace-nowrap">{r.expected_date ? formatDate(r.expected_date) : "Not known"}</span> },
              ...(costs ? [{ head: "Cost before GST", number: true, cell: (r: Recommendation) => (r.expected_cost === null ? "Not known" : formatMoney(r.expected_cost)) }] : []),
            ]}
          />
          <Pager {...list.data} onPage={(p) => list.set("page", String(p))} />
        </div>
      )}
      <p className="mt-3 max-w-3xl text-sm text-muted">The most urgent products get space and budget first. Urgent: the stock is expected to run out before a new order can arrive. The target is a goal, not a promise: demand can change faster than the past shows.</p>
    </>
  );
}

const share = (x: number) => `${+(x * 100).toFixed(1)}%`;
function record(s: SupplierRecord, short = false) {
  if (s.late === null) return short ? "it takes longer." : `${s.name} has fewer than 5 finished orders, so only the price was compared.`;
  const facts = `${share(s.late)} of its ${s.orders} orders were late and ${share(s.damaged ?? 0)} of the goods damaged.`;
  return short ? facts : `${s.name}: ${facts}`;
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
        {e.supplier && <li>{record(e.supplier)}</li>}
        {e.supplier?.cheaper && <li>{e.supplier.cheaper.name} has a lower price, but {record(e.supplier.cheaper, true)}</li>}
        {!!e.moved && <li>{formatQty(e.moved)} more should come from other warehouses.</li>}
        {e.notes.map((n) => <li key={n} className="text-ink">{NOTES[n] ?? n}</li>)}
      </ul>
    </details>
  );
}
