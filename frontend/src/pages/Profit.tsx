import { useState } from "react";
import { Link } from "react-router";
import { Select } from "../components/forms";
import { GROUPS, isTime, labelOf, ReportChart, useReport } from "../components/report";
import { ErrorNote, Loading, PageHeader, Table, useSubmit, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { formatCount, formatDate, formatMoney, formatPercent } from "../lib/format";
import type { CostCheck, ProfitFigures, ProfitReport, StockValue } from "../lib/types";
import { useApi } from "../lib/useApi";

/** Sales, but not one with a known goods cost: a profit of zero would be a claim nobody can make. */
const dark = (r: ProfitFigures) => Number(r.all_revenue) > 0 && Number(r.revenue) === 0;
const share = (v: number | null) => (v === null ? "None" : `${(v * 100).toFixed(1)}%`);
const Amount = ({ value }: { value: string }) => <span className={Number(value) < 0 ? "font-semibold text-danger" : ""}>{formatMoney(value)}</span>;

export default function Profit() {
  const { group, query, bar } = useReport("month", "365");
  const [estimate, setEstimate] = useState(false);
  const [worst, setWorst] = useState(false);
  const { data, error, loading, reload } = useApi<ProfitReport>(query && `/profit?${query}${estimate ? "&estimate=true" : ""}${worst ? "&worst=true" : ""}`);
  const time = isTime(group);
  const t = data?.totals;
  const unknown = t ? Number(t.all_revenue) - Number(t.revenue) : 0;
  return (
    <>
      <PageHeader title="Costs and profit" />
      <div className="mb-4 flex flex-wrap gap-3">
        {bar}
        {!time && <Select hideLabel label="Order" options={[{ value: "", label: "Highest profit first" }, { value: "worst", label: "Lowest profit first" }]} value={worst ? "worst" : ""} onChange={(e) => setWorst(!!e.target.value)} />}
      </div>
      <label className="mb-6 flex items-center gap-2 text-sm">
        <input type="checkbox" className="size-4 accent-brand" checked={estimate} onChange={(e) => setEstimate(e.target.checked)} />
        Estimate unknown goods costs with today's purchase cost
      </label>
      {error && <ErrorNote error={error} onRetry={reload} />}
      {loading && !data && <Loading />}
      {data && t && !error && (
        <div aria-busy={loading} className={loading ? "opacity-60" : ""}>
          {unknown > 0 && (
            <p role="status" className="mb-4 rounded-md bg-amber-50 px-4 py-3 text-sm text-amber-950">
              The goods cost of {formatMoney(unknown)} of {formatMoney(t.all_revenue)} net revenue is not known, mostly imported past sales. These sales are not in the profit. You can tick the estimate above, or include unit_cost when you import.
            </p>
          )}
          {Number(t.estimated_revenue) > 0 && <p role="status" className="mb-4 rounded-md bg-amber-50 px-4 py-3 text-sm text-amber-950">Partly an estimate: for {formatMoney(t.estimated_revenue)} of net revenue the goods cost is today's purchase cost, not what was paid then.</p>}
          <div className="mb-6 grid items-start gap-6 lg:grid-cols-[22rem_1fr]">
            <div className="space-y-6">
              <Statement t={t} />
              <Beside data={data} />
            </div>
            {data.rows.length > 0 && (
              <figure className="card p-5">
                <figcaption className="mb-4 text-sm font-medium">Profit by {GROUPS[group].toLowerCase()}{!time && data.rows.length > 10 ? `, ${worst ? "lowest" : "top"} 10` : ""}</figcaption>
                <ReportChart name="Profit" group={group} rows={data.rows.map((r) => ({ label: labelOf(group, r), value: dark(r) ? null : Number(r.profit) }))} />
              </figure>
            )}
          </div>
          <div className="card">
            <Table
              rows={(group === "day" ? [...data.rows].reverse() : data.rows).map((r) => ({ ...r, id: r.key }))}
              empty="No sales or stock losses in this period."
              columns={[
                { head: GROUPS[group], cell: (r) => <span className={time ? "whitespace-nowrap" : ""}>{labelOf(group, r)}</span> },
                { head: "Net revenue", number: true, cell: (r) => <>{formatMoney(r.all_revenue)}{Number(r.all_revenue) > Number(r.revenue) && <div className="text-xs text-muted">cost known for {formatMoney(r.revenue)}</div>}</> },
                { head: "Goods cost", number: true, cell: (r) => (dark(r) ? "Not known" : formatMoney(r.goods_cost)) },
                { head: "Delivery cost", number: true, cell: (r) => formatMoney(r.delivery_cost) },
                ...(t.losses === null ? [] : [{ head: "Stock losses", number: true, cell: (r: ProfitFigures) => formatMoney(r.losses) }]),
                { head: "Profit", number: true, cell: (r) => (dark(r) ? "Not known" : <Amount value={r.profit} />) },
                { head: "Margin", number: true, cell: (r) => (dark(r) ? "Not known" : share(r.margin)) },
              ]}
            />
            {data.more && <p className="border-t border-line px-4 py-3 text-sm text-muted">Only the first 200 are listed. The totals include all.</p>}
          </div>
          <ul className="mt-3 max-w-3xl list-disc space-y-1 pl-5 text-sm text-muted">
            <li>Dispatched and delivered orders by order date. Rent, salaries and other overheads are not included.</li>
            <li>The cost of a delivery route is an estimate, shared among its orders by weight. Failed attempts count.</li>
            {data.delivered_without_route > 0 && <li>{data.delivered_without_route === 1 ? "1 order was" : `${formatCount(data.delivered_without_route)} orders were`} sent without a delivery route, so the delivery cost is missing there.</li>}
            <li>{t.losses === null ? "Stock losses belong to no retailer and are left out here." : "Stock losses are damage, expiry and count corrections, by the day they were recorded."}</li>
          </ul>
        </div>
      )}
      <Costs />
      <Stock />
    </>
  );
}

/** Real, but not part of the profit: buying is not a cost until the goods are sold, and missed sales never happened. */
function Beside({ data }: { data: ProfitReport }) {
  const lines: [string, string][] = [
    ["Goods received", formatMoney(data.purchased)],
    ...(data.orders_placed === null ? [] : [[`Placing ${formatCount(data.orders_placed)} purchase orders`, data.ordering_cost === null ? "Not known" : formatMoney(data.ordering_cost)] as [string, string]]),
    ["Sales missed, not in stock", formatMoney(data.missed_sales)],
    ["Profit missed with them", formatMoney(data.missed_profit)],
  ];
  return (
    <section aria-label="Not in the profit" className="card p-5 text-sm">
      <h2 className="mb-2 font-semibold">Not in the profit</h2>
      <dl>{lines.map(([k, v]) => <div key={k} className="flex justify-between gap-4 py-1"><dt>{k}</dt><dd className="tabular-nums">{v}</dd></div>)}</dl>
      {data.orders_placed !== null && data.ordering_cost === null && <p className="mt-2 text-muted">Enter the cost of one purchase order under <Link className="text-brand underline underline-offset-4" to="/settings/business">Settings</Link>.</p>}
    </section>
  );
}

function Statement({ t }: { t: ProfitFigures }) {
  const lines: [string, string | null, boolean?][] = [
    [Number(t.all_revenue) > Number(t.revenue) ? "Net revenue with known cost" : "Net revenue before GST", t.revenue], ["Goods cost", t.goods_cost], ["Gross profit", t.gross_profit, true], ["Delivery cost", t.delivery_cost],
    ...(t.losses === null ? [] : [["Stock losses", t.losses] as [string, string]]), ["Profit before overheads", t.profit, true],
  ];
  return (
    <section aria-label="Profit statement" className="card p-5 text-sm">
      <dl>
        {lines.map(([name, value, strong]) => (
          <div key={name} className={`flex justify-between gap-4 py-1.5 ${strong ? "mb-2 border-t border-line font-semibold" : ""}`}>
            <dt>{name}</dt>
            <dd className="tabular-nums">{strong ? dark(t) ? "Not known" : <Amount value={value!} /> : formatMoney(value)}</dd>
          </div>
        ))}
        <div className="flex justify-between gap-4 text-muted">
          <dt>Margin</dt>
          <dd className="tabular-nums">{dark(t) ? "Not known" : share(t.margin)}</dd>
        </div>
      </dl>
    </section>
  );
}

/** Goods cost comes from the product's purchase cost, so an outdated one makes every later profit wrong. */
function Costs() {
  const me = useMe();
  const toast = useToast();
  const { data, error, reload } = useApi<CostCheck[]>("/profit/cost-check");
  const { busy, error: failed, run } = useSubmit();
  if (error) return <div className="mt-8"><ErrorNote error={error} onRetry={reload} /></div>;
  if (!data?.length) return null;
  const use = (c: CostCheck) => run(async () => {
    await api("PATCH", `/products/${c.product_id}`, { purchase_cost: c.last_paid });
    toast("Purchase cost updated");
    reload();
  });
  return (
    <section className="card mt-8">
      <h2 className="px-4 pt-4 font-semibold">Purchase costs to check</h2>
      <p className="px-4 pt-1 pb-2 text-sm text-muted">The last delivery had another cost than the one recorded for the product. Future sales are calculated with the recorded cost.</p>
      {failed && <div className="px-4"><ErrorNote error={failed} /></div>}
      <Table
        rows={data.map((c) => ({ ...c, id: c.product_id }))}
        empty=""
        columns={[
          { head: "Product", cell: (c) => <>{c.product_name}<div className="text-xs text-muted">{c.sku}</div></> },
          { head: "Recorded", number: true, cell: (c) => formatMoney(c.recorded) },
          { head: "Last paid", number: true, cell: (c) => <>{formatMoney(c.last_paid)}<div className="text-xs text-muted">{formatDate(c.last_date)}</div></> },
          ...(me.can("catalog:write") ? [{ head: "Action", cell: (c: CostCheck) => <button type="button" className="font-medium text-brand underline underline-offset-4" disabled={busy} aria-label={`Use the last cost for ${c.product_name}`} onClick={() => use(c)}>Use last paid</button> }] : []),
        ]}
      />
    </section>
  );
}

function Stock() {
  const { data, error, reload } = useApi<StockValue[]>("/profit/stock");
  if (error) return <div className="mt-8"><ErrorNote error={error} onRetry={reload} /></div>;
  if (!data) return null;
  return (
    <section className="card mt-8">
      <h2 className="px-4 pt-4 font-semibold">Money in stock now</h2>
      <p className="px-4 pt-1 pb-2 text-sm text-muted">At today's purchase cost. The holding cost is not part of the profit above. Its yearly rate is set under <Link className="text-brand underline underline-offset-4" to="/warehouses">Warehouses</Link>.</p>
      <Table
        rows={data.map((s) => ({ ...s, id: s.warehouse_id }))}
        empty="No warehouses yet."
        columns={[
          { head: "Warehouse", cell: (s) => s.warehouse_name },
          { head: "Stock value", number: true, cell: (s) => formatMoney(s.value) },
          { head: "Of damaged goods", number: true, cell: (s) => formatMoney(s.damaged_value) },
          { head: "Yearly rate", number: true, cell: (s) => formatPercent(s.holding_rate_annual) },
          { head: "Holding cost per month", number: true, cell: (s) => (s.holding_month === null ? "Not known" : formatMoney(s.holding_month)) },
        ]}
      />
    </section>
  );
}
