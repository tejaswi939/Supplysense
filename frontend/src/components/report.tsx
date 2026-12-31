import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useMe } from "../lib/auth";
import { addDays, formatDate, formatMoney, todayIn } from "../lib/format";
import { Select, useOptions } from "./forms";

export const GROUPS = { day: "Day", month: "Month", product: "Product", category: "Category", retailer: "Retailer", warehouse: "Warehouse" };
export type Group = keyof typeof GROUPS;
const PERIODS = [{ value: "30", label: "Last 30 days" }, { value: "90", label: "Last 90 days" }, { value: "365", label: "Last 365 days" }, { value: "own", label: "Own dates" }];
const lakh = (v: number): string => (v < 0 ? `-${lakh(-v)}` : v >= 1e7 ? `₹${+(v / 1e7).toFixed(1)} Cr` : v >= 1e5 ? `₹${+(v / 1e5).toFixed(1)} L` : v >= 1e3 ? `₹${+(v / 1e3).toFixed(1)}k` : `₹${v}`);
export const isTime = (g: Group) => g === "day" || g === "month";
export const labelOf = (g: Group, r: { key: string; label: string }) => (g === "day" ? formatDate(r.key) : r.label);

/** Grouping, period and filters of a report: the controls, and the address query they stand for (null while a date is missing). */
export function useReport(first: Group, firstPeriod = "30") {
  const today = todayIn(useMe().company.timezone);
  const [group, setGroup] = useState<Group>(first);
  const [period, setPeriod] = useState(firstPeriod);
  const [own, setOwn] = useState({ from: addDays(today, -29), to: today });
  const [filters, setFilters] = useState({ category_id: "", warehouse_id: "" });
  const categories = useOptions("/categories?size=200");
  const warehouses = useOptions("/warehouses?size=200");
  const range = period === "own" ? own : { from: addDays(today, 1 - Number(period)), to: today };
  const query = new URLSearchParams({ group, date_from: range.from, date_to: range.to });
  for (const [k, v] of Object.entries(filters)) if (v) query.set(k, v);
  const bar = (
    <>
      <Select hideLabel label="Group by" options={Object.entries(GROUPS).map(([value, l]) => ({ value, label: `By ${l.toLowerCase()}` }))} value={group} onChange={(e) => setGroup(e.target.value as Group)} />
      <Select hideLabel label="Period" options={PERIODS} value={period} onChange={(e) => setPeriod(e.target.value)} />
      {period === "own" && (
        <>
          <input type="date" aria-label="From date" className="input w-auto" value={own.from} onChange={(e) => setOwn({ ...own, from: e.target.value })} />
          <input type="date" aria-label="To date" className="input w-auto" value={own.to} onChange={(e) => setOwn({ ...own, to: e.target.value })} />
        </>
      )}
      <Select hideLabel label="Category" empty="All categories" options={categories} value={filters.category_id} onChange={(e) => setFilters({ ...filters, category_id: e.target.value })} />
      <Select hideLabel label="Warehouse" empty="All warehouses" options={warehouses} value={filters.warehouse_id} onChange={(e) => setFilters({ ...filters, warehouse_id: e.target.value })} />
    </>
  );
  return { group, query: range.from && range.to ? query.toString() : null, bar };
}

/** A line over time, or the first ten groups as bars. A value that is not known (null) leaves a gap. */
export function ReportChart({ name, group, rows }: { name: string; group: Group; rows: { label: string; value: number | null }[] }) {
  const time = isTime(group);
  const points = time ? rows : rows.slice(0, 10);
  const below = points.some((p) => p.value !== null && p.value < 0);
  const tooltip = <Tooltip formatter={(v) => [formatMoney(Number(v)), name]} isAnimationActive={false} cursor={time ? { stroke: "#5b6865" } : { fill: "#e4f0ed" }} />;
  const text = { fill: "#5b6865", fontSize: 12 };
  return (
    <ResponsiveContainer width="100%" height={time ? 280 : points.length * 34 + 40}>
      {time ? (
        <LineChart data={points} margin={{ left: 8, right: 16 }}>
          <CartesianGrid stroke="#dde3e1" vertical={false} />
          <XAxis dataKey="label" tick={text} tickLine={false} axisLine={{ stroke: "#dde3e1" }} minTickGap={40} />
          <YAxis tick={text} tickLine={false} axisLine={false} tickFormatter={lakh} width={64} />
          {tooltip}
          {below && <ReferenceLine y={0} stroke="#5b6865" />}
          <Line dataKey="value" stroke="#12594c" strokeWidth={2} dot={points.length < 14 ? { r: 4 } : false} activeDot={{ r: 5 }} isAnimationActive={false} />
        </LineChart>
      ) : (
        <BarChart data={points} layout="vertical" margin={{ left: 8, right: 16 }}>
          <CartesianGrid stroke="#dde3e1" horizontal={false} />
          <XAxis type="number" tick={text} tickLine={false} axisLine={false} tickFormatter={lakh} />
          <YAxis type="category" dataKey="label" tick={text} tickLine={false} axisLine={{ stroke: "#dde3e1" }} width={170} />
          {tooltip}
          {below && <ReferenceLine x={0} stroke="#5b6865" />}
          <Bar dataKey="value" fill="#12594c" barSize={16} radius={[0, 4, 4, 0]} isAnimationActive={false} />
        </BarChart>
      )}
    </ResponsiveContainer>
  );
}
