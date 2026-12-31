import { Link, NavLink, Navigate, Route, Routes } from "react-router";
import { useState } from "react";
import { Select, useOptions } from "../components/forms";
import { ErrorNote, Field, Loading, PageHeader, Table } from "../components/ui";
import { useMe } from "../lib/auth";
import { formatCount, formatDate, formatMoney, formatQty } from "../lib/format";
import type { PolicyReport, PolicyResult, StockReport, SupplierPerformance, WarehousePerformance } from "../lib/types";
import { useApi } from "../lib/useApi";

const share = (v: number | null) => (v === null ? "Not known" : `${(v * 100).toFixed(1)}%`);
const amount = (v: number | null, digits = 1) => (v === null ? "Not known" : v.toLocaleString("en-IN", { maximumFractionDigits: digits }));

export function Reports() {
  const me = useMe();
  const tabs = [
    { path: "stock", label: "Stock", show: me.can("inventory:read"), page: <Stock /> },
    { path: "suppliers", label: "Suppliers", show: me.can("purchasing:read"), page: <Suppliers /> },
    { path: "warehouses", label: "Warehouses", show: me.can("inventory:read"), page: <Warehouses /> },
    { path: "ordering", label: "Compare ordering rules", show: me.can("analytics:read"), page: <Policy /> },
  ].filter((t) => t.show);
  return (
    <>
      <PageHeader title="Reports" />
      <nav aria-label="Reports" className="mb-6 flex gap-1 overflow-x-auto overflow-y-hidden border-b border-line">
        {tabs.map((t) => (
          <NavLink key={t.path} to={`/reports/${t.path}`} className={({ isActive }) => `border-b-2 px-3 py-2 text-sm whitespace-nowrap ${isActive ? "border-brand font-medium" : "border-transparent text-muted hover:text-ink"}`}>{t.label}</NavLink>
        ))}
      </nav>
      <Routes>
        {tabs.map((t) => <Route key={t.path} path={t.path} element={t.page} />)}
        {tabs[0] && <Route path="*" element={<Navigate to={`/reports/${tabs[0].path}`} replace />} />}
      </Routes>
    </>
  );
}

function Stock() {
  const [f, setF] = useState({ show: "all", warehouse_id: "", category_id: "" });
  const warehouses = useOptions("/warehouses?size=200");
  const categories = useOptions("/categories?size=200");
  const query = new URLSearchParams(Object.entries(f).filter(([, v]) => v));
  const { data, error, loading, reload } = useApi<StockReport>(`/performance/stock?${query}`);
  const money = data?.value !== null;
  const units = data?.ageing.reduce((a, b) => a + b.units, 0) ?? 0;
  return (
    <>
      <div className="mb-6 flex flex-wrap gap-3">
        <Select hideLabel label="Show" options={[{ value: "all", label: "All stock" }, { value: "low", label: "Lasts under 14 days" }, { value: "excess", label: "More than 90 days of sales" }, { value: "dead", label: "Not selling" }]} value={f.show} onChange={(e) => setF({ ...f, show: e.target.value })} />
        <Select hideLabel label="Warehouse" empty="All warehouses" options={warehouses} value={f.warehouse_id} onChange={(e) => setF({ ...f, warehouse_id: e.target.value })} />
        <Select hideLabel label="Category" empty="All categories" options={categories} value={f.category_id} onChange={(e) => setF({ ...f, category_id: e.target.value })} />
      </div>
      {error && <ErrorNote error={error} onRetry={reload} />}
      {loading && !data && <Loading />}
      {data && !error && (
        <div aria-busy={loading} className={loading ? "opacity-60" : ""}>
          <div className="mb-6 grid items-start gap-6 lg:grid-cols-2">
            <dl className="card grid grid-cols-2 gap-4 p-5 text-sm">
              {money && <div><dt className="text-muted">Stock value</dt><dd className="mt-1 text-lg font-semibold tabular-nums">{formatMoney(data.value)}</dd></div>}
              {money && <div><dt className="text-muted">Tied up in excess stock</dt><dd className="mt-1 text-lg font-semibold tabular-nums">{formatMoney(data.excess_value)}</dd></div>}
              <div><dt className="text-muted">Products not selling</dt><dd className="mt-1 text-lg font-semibold tabular-nums">{formatCount(data.dead)}</dd></div>
            </dl>
            <section aria-label="Age of the stock" className="card p-5 text-sm">
              <h2 className="mb-3 font-semibold">Age of the stock</h2>
              {data.ageing.map((a) => (
                <div key={a.label} className="flex justify-between gap-4 py-1">
                  <span>{a.label}</span>
                  <span className="tabular-nums">{formatQty(a.units)} units, {units ? `${((a.units / units) * 100).toFixed(1)}%` : "0%"}</span>
                </div>
              ))}
            </section>
          </div>
          <div className="card">
            <Table
              rows={data.rows.map((r) => ({ ...r, id: `${r.warehouse_id}-${r.product_id}` }))}
              empty="No stock matches."
              columns={[
                { head: "Product", cell: (r) => <>{r.product_name}<div className="text-xs text-muted">{r.sku}, {r.warehouse_name}</div></> },
                { head: "In stock", number: true, cell: (r) => <>{formatQty(r.on_hand)}{r.expired > 0 && <div className="text-xs text-danger">{formatQty(r.expired)} expired</div>}</> },
                ...(money ? [{ head: "Value", number: true, cell: (r: StockReport["rows"][number]) => formatMoney(r.value) }] : []),
                { head: "Sold per day", number: true, cell: (r) => amount(r.per_day, 2) },
                { head: "Lasts, days", number: true, cell: (r) => (r.days_left === null ? (r.dead ? "Not selling" : "No sales") : amount(r.days_left, 0)) },
                { head: "Oldest, days", number: true, cell: (r) => amount(r.oldest, 0) },
                { head: "Last sale", cell: (r) => <span className="whitespace-nowrap">{formatDate(r.last_sale)}</span> },
                { head: "Turns per year", number: true, cell: (r) => amount(r.turns) },
                { head: "Best order size", number: true, cell: (r) => (r.eoq === null ? "Not known" : amount(r.eoq, 0)) },
              ]}
            />
            {data.total > data.rows.length && <p className="border-t border-line px-4 py-3 text-sm text-muted">The first {formatCount(data.rows.length)} of {formatCount(data.total)} are listed. The totals include all.</p>}
          </div>
          <ul className="mt-3 max-w-3xl list-disc space-y-1 pl-5 text-sm text-muted">
            <li>Sales per day are those of the last 90 days. Excess is what lasts longer than another 90 days, and all stock that did not sell.</li>
            <li>The age assumes that the oldest units are sold first.</li>
            <li>Turns per year: yearly sales divided by the stock of today, not by the average stock.</li>
            {data.eoq_missing.length > 0 && <li>For the best order size, enter {data.eoq_missing.join(" and ")}. <Link className="text-brand underline underline-offset-4" to="/settings/business">Settings</Link>, <Link className="text-brand underline underline-offset-4" to="/warehouses">Warehouses</Link></li>}
          </ul>
        </div>
      )}
    </>
  );
}

function Suppliers() {
  const { data, error, loading, reload } = useApi<SupplierPerformance[]>("/performance/suppliers");
  if (error) return <ErrorNote error={error} onRetry={reload} />;
  if (loading && !data) return <Loading />;
  const money = data!.some((s) => s.bought !== null);
  return (
    <>
      <div className="card">
        <Table
          rows={data!.map((s) => ({ ...s, id: s.supplier_id }))}
          empty="No suppliers yet."
          columns={[
            { head: "Supplier", cell: (s) => <Link className="text-brand underline underline-offset-4" to={`/suppliers/${s.supplier_id}`}>{s.supplier_name}</Link> },
            { head: "Orders", number: true, cell: (s) => formatCount(s.orders) },
            { head: "Late", number: true, cell: (s) => <>{share(s.delay_rate)}{s.overdue > 0 && <div className="text-xs text-danger">{formatCount(s.overdue)} overdue now</div>}</> },
            { head: "Worst delay, days", number: true, cell: (s) => amount(s.worst_delay, 0) },
            { head: "Average time, days", number: true, cell: (s) => amount(s.days_taken) },
            { head: "Supplied", number: true, cell: (s) => share(s.fill_rate) },
            { head: "Arrived damaged", number: true, cell: (s) => share(s.damage_rate) },
            ...(money ? [{ head: "Bought", number: true, cell: (s: SupplierPerformance) => formatMoney(s.bought) }] : []),
          ]}
        />
      </div>
      <p className="mt-3 max-w-3xl text-sm text-muted">Purchase orders of the last 365 days. An order is late if it was complete after its expected date, or is overdue now. Orders without an expected date are not judged.</p>
    </>
  );
}

const RULES = { yours: "Your rule", supplysense: "SupplySense" };
function Policy() {
  const [f, setF] = useState({ order_below: "7", fill_to: "30", check_every: "7", days: "180", warehouse_id: "" });
  const [asked, setAsked] = useState<string | null>(null); // calculated on request: it takes seconds
  const warehouses = useOptions("/warehouses?size=200");
  const { data, error, loading, reload } = useApi<PolicyReport>(asked);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const [yours, ours] = data?.results ?? [];
  const row = (name: string, show: (r: PolicyResult) => string) => ({ id: name, name, yours: yours ? show(yours) : "", ours: ours ? show(ours) : "" });
  const money = (v: number | null) => (v === null ? "Not known" : formatMoney(Math.round(v)));
  const saved = yours && ours && yours.total !== null && ours.total !== null ? yours.total - ours.total : null;
  return (
    <>
      <form className="card mb-6 p-5" onSubmit={(e) => { e.preventDefault(); const q = `/performance/policy?${new URLSearchParams(Object.entries(f).filter(([, v]) => v))}`; if (q === asked) reload(); else setAsked(q); }}>
        <p className="mb-4 max-w-3xl text-sm">How do you order today? Enter it as days of sales. Your rule and the one of the Replenishment page are then tried on the same past demand, with the same suppliers and delivery times.</p>
        <div className="flex flex-wrap items-end gap-3">
          <div className="w-44"><Field label="I check every, days" type="number" min={1} max={60} required value={f.check_every} onChange={set("check_every")} /></div>
          <div className="w-52"><Field label="I order if it lasts less than" type="number" min={0} max={180} required value={f.order_below} onChange={set("order_below")} /></div>
          <div className="w-44"><Field label="I fill up to, days" type="number" min={1} max={365} required value={f.fill_to} onChange={set("fill_to")} /></div>
          <div className="w-40"><Select label="Past demand" options={[{ value: "90", label: "90 days" }, { value: "180", label: "180 days" }]} value={f.days} onChange={set("days")} /></div>
          <div className="w-52"><Select label="Warehouse" empty="All warehouses" options={warehouses} value={f.warehouse_id} onChange={set("warehouse_id")} /></div>
          <button type="submit" className="btn-primary" disabled={loading && !!asked}>Compare</button>
        </div>
      </form>
      {error && <ErrorNote error={error} onRetry={reload} />}
      {loading && !!asked && <Loading label="Trying both rules" />}
      {data && !error && !loading && (
        <>
          <p className="mb-4 max-w-3xl text-sm">
            {saved === null || data.cheaper_runs === null
              ? <>The total is not known. Enter the cost of one purchase order in <Link className="text-brand underline underline-offset-4" to="/settings/business">Settings</Link> and the yearly holding cost of every <Link className="text-brand underline underline-offset-4" to="/warehouses">warehouse</Link>.</>
              : <>In this simulation the rule of SupplySense costs <strong>{formatMoney(Math.abs(Math.round(saved)))} {saved >= 0 ? "less" : "more"}</strong> in {formatDate(data.date_from)} to {formatDate(data.date_to)}. It was the cheaper one in {data.cheaper_runs} of {data.runs} tries with different delivery times.</>}
          </p>
          <div className="card">
            <Table
              rows={[
                row("Demand supplied", (r) => share(r.supplied)), row("Average stock value", (r) => money(r.stock_value)), row("Purchase orders", (r) => amount(r.purchase_orders, 0)),
                row("Cost of placing orders", (r) => money(r.ordering)), row("Holding cost", (r) => money(r.holding)), row("Profit missed, not in stock", (r) => money(r.missed_profit)), row("Total of the three", (r) => money(r.total)),
              ]}
              empty=""
              columns={[{ head: "", cell: (r) => r.name }, { head: RULES.yours, number: true, cell: (r) => r.yours }, { head: RULES.supplysense, number: true, cell: (r) => r.ours }]}
            />
          </div>
          <ul className="mt-3 max-w-3xl list-disc space-y-1 pl-5 text-sm text-muted">
            <li>A simulation, not what your business really spent. It covers {formatCount(data.products)} products per warehouse{data.left_out > 0 && `; ${formatCount(data.left_out)} are left out because they are too new or have no supplier with a known lead time`}.</li>
            <li>SupplySense orders every {data.review_days} days with a target of {share(data.service_level)}, as last used under Replenishment. Here it knows only the average of the last 28 days, not the forecast.</li>
            <li>What is not in stock counts as a lost sale at today's price. If your retailers wait for it instead, less is lost, most of all with your rule.</li>
            <li>Budget, warehouse space, expiry, transfers and maximum stock are left out for both.</li>
          </ul>
        </>
      )}
    </>
  );
}

function Warehouses() {
  const { data, error, loading, reload } = useApi<WarehousePerformance[]>("/performance/warehouses");
  if (error) return <ErrorNote error={error} onRetry={reload} />;
  if (loading && !data) return <Loading />;
  const money = data!.some((w) => w.value !== null);
  return (
    <>
      <div className="card">
        <Table
          rows={data!.map((w) => ({ ...w, id: w.warehouse_id }))}
          empty="No warehouses yet."
          columns={[
            { head: "Warehouse", cell: (w) => w.warehouse_name },
            { head: "Space used", number: true, cell: (w) => <>{share(w.used)}<div className="text-xs text-muted">{amount(w.used_m3)} of {amount(w.capacity_m3)} m³</div>{w.unmeasured > 0 && <div className="text-xs text-danger">{formatCount(w.unmeasured)} without a volume</div>}</> },
            { head: "Orders sent", number: true, cell: (w) => formatCount(w.orders) },
            { head: "Demand supplied", number: true, cell: (w) => share(w.fill_rate) },
            { head: "Turns per year", number: true, cell: (w) => amount(w.turns) },
            ...(money ? [{ head: "Stock value", number: true, cell: (w: WarehousePerformance) => formatMoney(w.value) }] : []),
          ]}
        />
      </div>
      <p className="mt-3 max-w-3xl text-sm text-muted">Orders of the last 90 days. Turns per year: yearly goods cost divided by the stock value of today.</p>
    </>
  );
}
