import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Select, useOptions } from "../components/forms";
import { ErrorNote, Loading, PageHeader, Table } from "../components/ui";
import { useMe } from "../lib/auth";
import { addDays, formatCount, formatDate, formatMoney, formatQty, todayIn } from "../lib/format";
import type { SalesFigures, SalesReport } from "../lib/types";
import { useApi } from "../lib/useApi";

const GROUPS = { day: "Day", month: "Month", product: "Product", category: "Category", retailer: "Retailer", warehouse: "Warehouse" };
const PERIODS = [{ value: "30", label: "Last 30 days" }, { value: "90", label: "Last 90 days" }, { value: "365", label: "Last 365 days" }, { value: "own", label: "Own dates" }];
const lakh = (v: number) => (v >= 1e7 ? `₹${+(v / 1e7).toFixed(1)} Cr` : v >= 1e5 ? `₹${+(v / 1e5).toFixed(1)} L` : v >= 1e3 ? `₹${+(v / 1e3).toFixed(1)}k` : `₹${v}`);

export default function Analysis() {
  const today = todayIn(useMe().company.timezone);
  const [group, setGroup] = useState<keyof typeof GROUPS>("day");
  const [period, setPeriod] = useState("30");
  const [own, setOwn] = useState({ from: addDays(today, -29), to: today });
  const [filters, setFilters] = useState({ category_id: "", warehouse_id: "" });
  const categories = useOptions("/categories?size=200");
  const warehouses = useOptions("/warehouses?size=200");
  const range = period === "own" ? own : { from: addDays(today, 1 - Number(period)), to: today };
  const query = new URLSearchParams({ group, date_from: range.from, date_to: range.to });
  for (const [k, v] of Object.entries(filters)) if (v) query.set(k, v);
  const { data, error, loading, reload } = useApi<SalesReport>(range.from && range.to ? `/sales/analysis?${query}` : null);
  const time = group === "day" || group === "month";
  const label = (r: SalesFigures) => (group === "day" ? formatDate(r.key) : r.label);
  return (
    <>
      <PageHeader title="Sales analysis" />
      <div className="mb-6 flex flex-wrap gap-3">
        <Select hideLabel label="Group by" options={Object.entries(GROUPS).map(([value, l]) => ({ value, label: `By ${l.toLowerCase()}` }))} value={group} onChange={(e) => setGroup(e.target.value as keyof typeof GROUPS)} />
        <Select hideLabel label="Period" options={PERIODS} value={period} onChange={(e) => setPeriod(e.target.value)} />
        {period === "own" && (
          <>
            <input type="date" aria-label="From date" className="input w-auto" value={own.from} onChange={(e) => setOwn({ ...own, from: e.target.value })} />
            <input type="date" aria-label="To date" className="input w-auto" value={own.to} onChange={(e) => setOwn({ ...own, to: e.target.value })} />
          </>
        )}
        <Select hideLabel label="Category" empty="All categories" options={categories} value={filters.category_id} onChange={(e) => setFilters({ ...filters, category_id: e.target.value })} />
        <Select hideLabel label="Warehouse" empty="All warehouses" options={warehouses} value={filters.warehouse_id} onChange={(e) => setFilters({ ...filters, warehouse_id: e.target.value })} />
      </div>
      {error && <ErrorNote error={error} onRetry={reload} />}
      {loading && !data && <Loading />}
      {data && !error && (
        <div aria-busy={loading} className={loading ? "opacity-60" : ""}>
          <dl className="card mb-6 grid grid-cols-2 md:grid-cols-4">
            {[["Net revenue before GST", formatMoney(data.totals.net_revenue)], ["Orders", formatCount(data.totals.orders)], ["Units supplied", formatQty(data.totals.units_supplied)], ["Units short", formatQty(data.totals.units_short)]].map(([k, v]) => (
              <div key={k} className="px-5 py-4">
                <dt className="text-sm text-muted">{k}</dt>
                <dd className="mt-1 text-xl font-semibold">{v}</dd>
              </div>
            ))}
          </dl>
          {data.totals.orders > 0 && (
            <figure className="card mb-6 p-5">
              <figcaption className="mb-4 text-sm font-medium">Net revenue by {GROUPS[group].toLowerCase()}{!time && data.rows.length > 10 ? ", top 10" : ""}</figcaption>
              <Chart rows={data.rows} time={time} label={label} />
            </figure>
          )}
          <div className="card">
            <Table
              rows={(group === "day" ? [...data.rows].reverse() : data.rows).map((r) => ({ ...r, id: r.key }))}
              empty="No sales in this period."
              columns={[
                { head: GROUPS[group], cell: (r) => <span className={time ? "whitespace-nowrap" : ""}>{label(r)}</span> },
                { head: "Orders", number: true, cell: (r) => formatCount(r.orders) },
                { head: "Units ordered", number: true, cell: (r) => formatQty(r.units_ordered) },
                { head: "Supplied", number: true, cell: (r) => formatQty(r.units_supplied) },
                { head: "Short", number: true, cell: (r) => formatQty(r.units_short) },
                { head: "Revenue", number: true, cell: (r) => formatMoney(r.revenue) },
                { head: "Returns", number: true, cell: (r) => formatMoney(r.returned_value) },
                { head: "Net revenue", number: true, cell: (r) => formatMoney(r.net_revenue) },
              ]}
            />
            {data.more && <p className="border-t border-line px-4 py-3 text-sm text-muted">Only the 200 largest are listed. The totals include all.</p>}
          </div>
          <p className="mt-3 text-sm text-muted">Dispatched and delivered orders by order date. Returns count against the date of the original order.</p>
        </div>
      )}
    </>
  );
}

function Chart({ rows, time, label }: { rows: SalesFigures[]; time: boolean; label: (r: SalesFigures) => string }) {
  const points = (time ? rows : rows.slice(0, 10)).map((r) => ({ label: label(r), value: Number(r.net_revenue) }));
  const tooltip = <Tooltip formatter={(v) => [formatMoney(Number(v)), "Net revenue"]} isAnimationActive={false} cursor={time ? { stroke: "#5b6865" } : { fill: "#e4f0ed" }} />;
  const text = { fill: "#5b6865", fontSize: 12 };
  return (
    <ResponsiveContainer width="100%" height={time ? 280 : points.length * 34 + 40}>
      {time ? (
        <LineChart data={points} margin={{ left: 8, right: 16 }}>
          <CartesianGrid stroke="#dde3e1" vertical={false} />
          <XAxis dataKey="label" tick={text} tickLine={false} axisLine={{ stroke: "#dde3e1" }} minTickGap={40} />
          <YAxis tick={text} tickLine={false} axisLine={false} tickFormatter={lakh} width={64} />
          {tooltip}
          <Line dataKey="value" stroke="#12594c" strokeWidth={2} dot={points.length < 14 ? { r: 4 } : false} activeDot={{ r: 5 }} isAnimationActive={false} />
        </LineChart>
      ) : (
        <BarChart data={points} layout="vertical" margin={{ left: 8, right: 16 }}>
          <CartesianGrid stroke="#dde3e1" horizontal={false} />
          <XAxis type="number" tick={text} tickLine={false} axisLine={false} tickFormatter={lakh} />
          <YAxis type="category" dataKey="label" tick={text} tickLine={false} axisLine={{ stroke: "#dde3e1" }} width={170} />
          {tooltip}
          <Bar dataKey="value" fill="#12594c" barSize={16} radius={[0, 4, 4, 0]} isAnimationActive={false} />
        </BarChart>
      )}
    </ResponsiveContainer>
  );
}
