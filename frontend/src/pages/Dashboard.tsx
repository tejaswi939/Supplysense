import { type ReactNode, useState } from "react";
import { Link } from "react-router";
import { Select, useOptions } from "../components/forms";
import { ReportChart } from "../components/report";
import { ErrorNote, Loading } from "../components/ui";
import { useMe } from "../lib/auth";
import { addDays, formatCount, formatDate, formatMoney, todayIn } from "../lib/format";
import type { Dashboard as Data } from "../lib/types";
import { useApi } from "../lib/useApi";

const share = (v: number | null) => (v === null ? "Not known" : `${(v * 100).toFixed(1)}%`);

export default function Dashboard() {
  const me = useMe();
  const today = todayIn(me.company.timezone);
  const [f, setF] = useState({ days: "30", warehouse_id: "", category_id: "", product_id: "", retailer_id: "" });
  const options = { warehouse_id: useOptions("/warehouses?size=200"), category_id: useOptions("/categories?size=200"), product_id: useOptions("/products?size=200"), retailer_id: useOptions("/retailers?size=200") };
  const query = new URLSearchParams({ date_from: addDays(today, 1 - Number(f.days)), date_to: today });
  for (const [k, v] of Object.entries(f)) if (v && k !== "days") query.set(k, v);
  const { data, error, loading, reload } = useApi<Data>(`/dashboard?${query}`);
  const names = { warehouse_id: ["Warehouse", "All warehouses"], category_id: ["Category", "All categories"], product_id: ["Product", "All products"], retailer_id: ["Retailer", "All retailers"] } as const;
  return (
    <>
      <div className="mb-6 flex flex-wrap gap-3">
        <Select hideLabel label="Period" options={[7, 30, 90, 365].map((d) => ({ value: String(d), label: `Last ${d} days` }))} value={f.days} onChange={(e) => setF({ ...f, days: e.target.value })} />
        {(Object.keys(names) as (keyof typeof names)[]).map((k) => (
          <Select key={k} hideLabel label={names[k][0]} empty={names[k][1]} options={options[k]} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} />
        ))}
      </div>
      {(f.category_id || f.product_id || f.retailer_id) && <p className="mb-4 text-sm text-muted">Category and product apply to sales and stock, the retailer to sales. The other figures are not split up that way.</p>}
      {error && <ErrorNote error={error} onRetry={reload} />}
      {loading && !data && <Loading />}
      {data && !error && <div aria-busy={loading} className={loading ? "opacity-60" : ""}><Content data={data} days={f.days} /></div>}
    </>
  );
}

function Tile({ label, value, note, to }: { label: string; value: string; note?: ReactNode; to: string }) {
  return (
    <div className="card p-5">
      <dt className="text-sm text-muted"><Link className="hover:underline" to={to}>{label}</Link></dt>
      <dd className="mt-1 text-xl font-semibold tabular-nums">{value}</dd>
      {note && <dd className="mt-1 text-xs text-muted">{note}</dd>}
    </div>
  );
}

function Content({ data: { sales, stock, alerts, purchasing, deliveries, forecast }, days }: { data: Data; days: string }) {
  const per = `last ${days} days`;
  return (
    <>
      <dl className="mb-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {sales && <Tile label="Net revenue" to="/analysis" value={formatMoney(sales.revenue)} note={`${formatCount(sales.orders)} orders, ${per}${sales.last_day ? `. Last order ${formatDate(sales.last_day)}` : ""}`} />}
        {sales && <Tile label="Demand supplied" to="/analysis" value={share(sales.fill_rate)} note={per} />}
        {alerts && <Tile label="Open risks" to="/alerts" value={alerts.checked_at ? formatCount(alerts.critical + alerts.warning) : "Not checked"} note={alerts.checked_at ? `${formatCount(alerts.critical)} critical, all warehouses` : "Open Risks and alerts and check"} />}
        {alerts?.checked_at && <Tile label="Running out of stock" to="/alerts?alert_type=stockout" value={formatCount(alerts.stockout)} note="products in a warehouse, all warehouses" />}
        {stock && stock.value !== null && <Tile label="Stock value" to="/reports/stock" value={formatMoney(stock.value)} note={`${formatCount(stock.products)} products in stock now`} />}
        {stock && stock.excess_value !== null && <Tile label="Tied up in excess stock" to="/reports/stock" value={formatMoney(stock.excess_value)} note={`${formatCount(stock.dead)} products not selling`} />}
        {stock && <Tile label="Stock turns per year" to="/reports/stock" value={stock.turns === null ? "Not known" : stock.turns.toFixed(1)} note="sales of the last 90 days, stock of today" />}
        {purchasing && <Tile label="Purchase orders on the way" to="/purchase-orders" value={formatCount(purchasing.pending)} note={`${formatCount(purchasing.late)} late, ${formatCount(purchasing.drafts)} drafts`} />}
        {purchasing && <Tile label="Suppliers on time" to="/reports/suppliers" value={share(purchasing.on_time_rate)} note="orders of the last 365 days, all warehouses" />}
        {deliveries && <Tile label="Deliveries made" to="/routes" value={share(deliveries.success_rate)} note={`${formatCount(deliveries.delivered)} delivered, ${formatCount(deliveries.failed)} failed, ${per}`} />}
        {deliveries && <Tile label="Vehicle load" to="/routes" value={share(deliveries.utilisation)} note={`${formatCount(deliveries.routes)} trips, ${per}`} />}
        {deliveries && deliveries.cost !== null && <Tile label="Transport cost" to="/profit" value={formatMoney(deliveries.cost)} note={`${formatCount(Math.round(deliveries.km))} km planned, ${per}`} />}
        {forecast && <Tile label="Forecast error" to="/forecast" value={share(forecast.wape)} note={`of daily demand per product, measured on past sales. Trained until ${formatDate(forecast.trained_until)}`} />}
      </dl>
      {sales && sales.days.length > 0 && (
        <figure className="card p-5">
          <figcaption className="mb-4 text-sm font-medium">Net revenue by day</figcaption>
          <ReportChart name="Net revenue" group="day" rows={sales.days.map((d) => ({ label: formatDate(d.key), value: Number(d.value) }))} />
        </figure>
      )}
    </>
  );
}
