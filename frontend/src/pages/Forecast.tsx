import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { Area, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Search, Select, useOptions } from "../components/forms";
import { ErrorNote, Loading, PageHeader, Pager, Pill, Table, type Tone, useSubmit } from "../components/ui";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { addDays, formatCount, formatDate, formatTime, todayIn } from "../lib/format";
import type { ForecastRow, ForecastRun, ForecastSeries, ForecastSummary, Grain } from "../lib/types";
import { axis } from "../lib/axis";
import { useApi } from "../lib/useApi";
import { useList } from "../lib/useList";

const GRAINS: Record<Grain, string> = { day: "Daily", week: "Weekly", month: "Monthly" };
const METHODS: Record<string, string> = {
  lightgbm: "LightGBM (learned from all products)",
  recent_average: "Recent average",
  seasonal_naive: "Same as last time",
  exponential_smoothing: "Exponential smoothing",
  croston: "Croston (rare sales)",
  tsb: "TSB (rare sales)",
  recent_range: "Recent range",
  weekday_range: "Recent range by weekday",
};
const PATTERNS: Record<string, [string, Tone]> = { smooth: ["Steady sales", "green"], intermittent: ["Sold now and then", "gray"], erratic: ["Quantities vary a lot", "amber"], lumpy: ["Rare and uneven", "amber"] };
const HISTORY = "#008a70";
const AHEAD = "#c2620a";
const units = (v: number) => v.toLocaleString("en-IN", { maximumFractionDigits: v < 10 ? 1 : 0 });
const percent = (v: number) => `${Math.round(v * 100)}%`;
const lean = (v: number) => (Math.abs(v) < 0.005 ? "None" : `${percent(Math.abs(v))} too ${v > 0 ? "high" : "low"}`);

export default function Forecast() {
  const me = useMe();
  const [params, setParams] = useSearchParams();
  const asked = params.get("grain") ?? "day";
  const grain = (asked in GRAINS ? asked : "day") as Grain;
  const { data, error, loading, reload } = useApi<ForecastSummary>(`/forecasts/summary?grain=${grain}`);
  const start = useSubmit();
  const running = !loading && data?.newest?.status === "running";
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(reload, 2000);
    return () => window.clearInterval(timer);
  }, [running, reload]);
  const make = () => start.run(async () => {
    await api("POST", "/forecasts/runs", { grain });
    reload();
  });
  const ready = data && !loading;
  const enough = data && data.periods >= data.periods_needed;
  return (
    <>
      <PageHeader title="Demand forecast">
        <div className="flex flex-wrap items-center gap-3">
          <Link className="btn-plain" to="/forecast/events">Festivals and promotions</Link>
          <Select hideLabel label="Forecast by" options={Object.entries(GRAINS).map(([value, label]) => ({ value, label }))} value={grain} onChange={(e) => setParams({ grain: e.target.value }, { replace: true })} />
          {me.can("forecasts:write") && (
            <button type="button" className="btn-primary" disabled={!ready || !enough || running || start.busy} onClick={make}>
              {data?.latest && ready ? "Update forecast" : "Create forecast"}
            </button>
          )}
        </div>
      </PageHeader>
      {error && <ErrorNote error={error} onRetry={reload} />}
      {start.error && <div className="mb-6"><ErrorNote error={start.error} /></div>}
      {loading && !error && <Loading />}
      {ready && !error && (
        <>
          {running && <div className="card mb-6"><Loading label="Testing the methods and making the forecast. This can take a few minutes. You can leave this page." /></div>}
          {data.newest?.status === "failed" && (
            <div className="mb-6"><ErrorNote error={{ message: `The last attempt failed. ${data.newest.message ?? ""}` }} /></div>
          )}
          {!data.latest && !running && (
            <p className="card p-6 text-sm">
              {enough
                ? `There is no ${GRAINS[grain].toLowerCase()} forecast yet.`
                : `A ${GRAINS[grain].toLowerCase()} forecast needs ${data.periods_needed} complete ${grain}s of sales, so that it can be tested. There are ${data.periods}. Past sales can be added with Import data.`}
            </p>
          )}
          {data.latest && data.plans_changed && !running && <p className="mb-4 rounded-md bg-amber-50 px-4 py-3 text-sm text-amber-950">Your festivals and promotions have changed since this forecast was made. Update it to include them.</p>}
          {data.latest && <Result key={data.latest.id} run={data.latest} />}
        </>
      )}
    </>
  );
}

function Result({ run }: { run: ForecastRun }) {
  const { company } = useMe();
  const { grain, horizon, metrics } = run;
  const [chosen, setChosen] = useState<ForecastRow | null>(null);
  const list = useList<ForecastRow>("/forecasts", ["q", "warehouse_id", "category_id"], { grain });
  const categories = useOptions("/categories?size=200");
  const warehouses = useOptions("/warehouses?size=200");
  const query = new URLSearchParams({ grain });
  if (chosen) {
    query.set("warehouse_id", String(chosen.warehouse_id));
    query.set("product_id", String(chosen.product_id));
  } else for (const name of ["warehouse_id", "category_id"]) if (list.get(name)) query.set(name, list.get(name));
  const series = useApi<ForecastSeries>(`/forecasts/series?${query}`);
  const filter = (name: string, value: string) => {
    setChosen(null);
    list.set(name, value);
  };
  const next = `next ${horizon} ${grain}s`;
  const before = `${horizon} ${grain}s before`;
  const old = run.trained_until < addDays(todayIn(company.timezone), grain === "month" ? -62 : grain === "week" ? -14 : -7);
  const mean = metrics.mean[0]!;
  const band = metrics.band[0]!;
  const name = chosen ? `${chosen.product_name}, ${chosen.warehouse_name}` : list.get("warehouse_id") || list.get("category_id") ? "All products in this selection" : "All products";
  const sum = (v: number[]) => v.reduce((a, b) => a + b, 0);
  return (
    <>
      <p className="mb-4 text-sm text-muted">
        Uses orders until {formatDate(run.trained_until)}. Made {formatTime(run.finished_at ?? run.created_at, company.timezone)}.
      </p>
      {metrics.events.length > 0 && (
        <p className="mb-4 text-sm text-muted">
          Includes what you entered for {metrics.events.map((e) => `${e.name} (${e.change < 0 ? "" : "+"}${Math.round(e.change * 100)}%, ${formatDate(e.starts)} to ${formatDate(e.ends)})`).join(", ")}.
        </p>
      )}
      {old && <p className="mb-4 rounded-md bg-amber-50 px-4 py-3 text-sm text-amber-950">This forecast is based on old sales. Add the latest orders, then update it.</p>}
      <div className="mb-6 flex flex-wrap gap-3">
        <Search label="Search products" value={list.get("q")} onChange={(v) => list.set("q", v)} />
        <Select hideLabel label="Category" empty="All categories" options={categories} value={list.get("category_id")} onChange={(e) => filter("category_id", e.target.value)} />
        <Select hideLabel label="Warehouse" empty="All warehouses" options={warehouses} value={list.get("warehouse_id")} onChange={(e) => filter("warehouse_id", e.target.value)} />
      </div>
      <figure className="card mb-6 p-5">
        <figcaption className="mb-4 flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
          <span className="font-medium">{name}: units ordered by {grain}</span>
          {chosen && <button type="button" className="text-brand underline underline-offset-4" onClick={() => setChosen(null)}>Show all products</button>}
        </figcaption>
        {series.error && <ErrorNote error={series.error} onRetry={series.reload} />}
        {!series.data && series.loading && <Loading />}
        {series.data && !series.error && (
          <div aria-busy={series.loading} className={series.loading ? "opacity-60" : ""}>
            <p className="mb-4 text-sm">
              Expected in the {next}: <strong>{units(sum(series.data.forecast.map((f) => f.mean)))}</strong> units. Ordered in the {before}:{" "}
              <strong>{units(sum(series.data.history.slice(-horizon).map((h) => h.ordered)))}</strong>, of which{" "}
              {units(sum(series.data.history.slice(-horizon).map((h) => h.short)))} could not be supplied.
            </p>
            <Chart data={series.data} />
          </div>
        )}
      </figure>
      <div className="card mb-6">
        {list.error && <ErrorNote error={list.error} onRetry={list.reload} />}
        {!list.data && list.loading && <Loading />}
        {list.data && !list.error && (
          <>
            <Table
              rows={list.data.items.map((r) => ({ ...r, id: `${r.warehouse_id}-${r.product_id}` }))}
              empty="No forecast matches these filters."
              columns={[
                {
                  head: "Product",
                  cell: (r) => (
                    <button
                      type="button"
                      className="text-left text-brand underline underline-offset-4"
                      onClick={() => {
                        setChosen(r);
                        window.scrollTo?.({ top: 0 });
                      }}
                    >
                      {r.product_name}
                    </button>
                  ),
                },
                { head: "SKU", className: "whitespace-nowrap", cell: (r) => r.sku },
                { head: "Warehouse", className: "min-w-44", cell: (r) => r.warehouse_name },
                { head: `Ordered, ${before}`, number: true, cell: (r) => units(r.before) },
                { head: `Expected, ${next}`, number: true, cell: (r) => units(r.expected) },
                { head: "Trend, 12 weeks", cell: (r) => <Trend {...r} /> },
                { head: "Sales pattern", cell: (r) => <Pattern pattern={r.pattern} /> },
              ]}
            />
            <Pager page={list.data.page} size={list.data.size} total={list.data.total} onPage={(p) => list.set("page", String(p))} />
          </>
        )}
      </div>
      {metrics.too_new > 0 && <p className="mb-6 text-sm text-muted">{formatCount(metrics.too_new)} products in a warehouse are too new to forecast.</p>}
      <section className="card p-5 text-sm">
        <h2 className="text-base font-semibold">How accurate is it?</h2>
        <p className="mt-2 max-w-3xl">
          Every method forecast {metrics.tests.length} past periods without seeing them. The best one on the older periods was chosen, then
          checked on {formatDate(metrics.tests.at(-1)!.date_from)} to {formatDate(metrics.tests.at(-1)!.date_to)}. For one product in one warehouse
          and one {grain}, the forecast missed by {percent(mean.check.wape)} of demand on average. Its total was{" "}
          {Math.abs(mean.check.bias) < 0.005 ? "right" : lean(mean.check.bias)}. Demand stayed at or below P90 in{" "}
          {percent(band.check.within_p90)} of cases; the target is 90%.
        </p>
        <details className="mt-4">
          <summary className="cursor-pointer font-medium">Compare the methods</summary>
          <div className="mt-3 rounded-md border border-line">
            <Table
              rows={metrics.mean.map((m) => ({ ...m, id: m.method }))}
              empty=""
              columns={[
                { head: "Expected demand", cell: (m) => `${METHODS[m.method] ?? m.method}${m.method === mean.method ? " (used)" : ""}` },
                { head: "Error when choosing", number: true, cell: (m) => m.choice.rmse.toFixed(3) },
                { head: "Error in the check", number: true, cell: (m) => m.check.rmse.toFixed(3) },
                { head: "Total in the check", number: true, cell: (m) => lean(m.check.bias) },
              ]}
            />
          </div>
          <div className="mt-3 rounded-md border border-line">
            <Table
              rows={metrics.band.map((m) => ({ ...m, id: m.method }))}
              empty=""
              columns={[
                { head: "P10 to P90", cell: (m) => `${METHODS[m.method] ?? m.method}${m.method === band.method ? " (used)" : ""}` },
                { head: "Loss when choosing", number: true, cell: (m) => m.choice.pinball.toFixed(3) },
                { head: "Loss in the check", number: true, cell: (m) => m.check.pinball.toFixed(3) },
                { head: "At or below P90", number: true, cell: (m) => percent(m.check.within_p90) },
              ]}
            />
          </div>
          <p className="mt-3 text-muted">Lower is better. The error is the root mean square error divided by average demand; the loss is the pinball loss divided by demand.</p>
        </details>
        <p className="mt-4 max-w-3xl text-muted">
          Festivals and promotions change the forecast only by the percentage you enter, so the tests above do not cover them. Price changes are not known to it. Daily, weekly and monthly forecasts are made separately, so their totals differ.
        </p>
      </section>
    </>
  );
}

function Trend({ trend, trend_per_week: rate }: ForecastRow) {
  if (!trend) return <Pill tone="gray">Not known</Pill>;
  if (trend === "steady") return <Pill tone="gray">No clear trend</Pill>;
  const up = trend === "rising";
  return <Pill tone={up ? "green" : "red"}>{`${up ? "Rising" : "Falling"}, ${Math.abs((rate ?? 0) * 100).toFixed(1)}% a week`}</Pill>;
}
function Pattern({ pattern }: { pattern: string | null }) {
  const [text, tone] = (pattern && PATTERNS[pattern]) || (["Too few sales", "gray"] as const);
  return <Pill tone={tone}>{text}</Pill>;
}

interface Point {
  start: string;
  ordered?: number;
  mean?: number;
  p50?: number;
  band?: [number, number];
}
function Chart({ data }: { data: ForecastSeries }) {
  // Percentiles exist for one product in one warehouse only: those of several products cannot be added up.
  const banded = data.forecast.some((f) => f.p90 !== null);
  const median = data.forecast.some((f) => f.p50 !== null);
  const points: Point[] = [
    ...data.history.map((h) => ({ start: h.start, ordered: h.ordered })),
    ...data.forecast.map((f) => ({ start: f.start, mean: f.mean, p50: f.p50 ?? undefined, band: f.p10 !== null && f.p90 !== null ? ([f.p10, f.p90] as [number, number]) : undefined })),
  ];
  const text = { fill: "#5b6865", fontSize: 12 };
  const { top, ticks } = axis(Math.max(0, ...data.history.map((h) => h.ordered), ...data.forecast.flatMap((f) => [f.mean, f.p50 ?? 0, f.p90 ?? 0])));
  const line = { strokeWidth: 2, dot: false, activeDot: { r: 5 }, isAnimationActive: false };
  return (
    <>
      <ul className="mb-3 flex flex-wrap gap-x-5 gap-y-1 text-xs text-muted">
        <li className="flex items-center gap-2"><span className="w-5 border-t-2" style={{ borderColor: HISTORY }} />Actual demand</li>
        <li className="flex items-center gap-2"><span className="w-5 border-t-2 border-dashed" style={{ borderColor: AHEAD }} />{median ? "P50 forecast" : "Average forecast"}</li>
        {banded && <li className="flex items-center gap-2"><span className="h-3 w-5" style={{ background: AHEAD, opacity: 0.2 }} />P10–P90 range: 8 of 10 cases should fall here</li>}
        {!banded && <li>Choose one product in the table to see its P50 forecast and P10–P90 range.</li>}
      </ul>
      <ResponsiveContainer width="100%" height={300}>
        <ComposedChart data={points} margin={{ left: 8, right: 16 }}>
          <CartesianGrid stroke="#dde3e1" vertical={false} />
          <XAxis dataKey="start" tickFormatter={formatDate} tick={text} tickLine={false} axisLine={{ stroke: "#dde3e1" }} minTickGap={40} />
          <YAxis domain={[0, top]} ticks={ticks} tick={text} tickLine={false} axisLine={false} tickFormatter={units} width={56} />
          <Tooltip
            isAnimationActive={false}
            cursor={{ stroke: "#5b6865" }}
            labelFormatter={(v) => formatDate(String(v))}
            formatter={(v, name) => [Array.isArray(v) ? v.map((x) => units(Number(x))).join(" to ") : units(Number(v)), name]}
            itemStyle={{ color: "#17211f" }}
          />
          {banded && <Area name="P10–P90 range" dataKey="band" stroke="none" fill={AHEAD} fillOpacity={0.2} activeDot={false} isAnimationActive={false} />}
          <Line name="Actual demand" dataKey="ordered" stroke={HISTORY} {...line} />
          {median && <Line name="P50 forecast" dataKey="p50" stroke={AHEAD} strokeDasharray="5 4" {...line} />}
          {/* With a P50 line, the average is only told in the tooltip */}
          <Line name="Average forecast" dataKey="mean" stroke={median ? "none" : AHEAD} strokeDasharray="5 4" {...line} activeDot={median ? false : line.activeDot} />
        </ComposedChart>
      </ResponsiveContainer>
    </>
  );
}
