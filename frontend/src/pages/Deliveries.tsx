import { type FormEvent, lazy, Suspense, useState } from "react";
import { Link, NavLink, useParams } from "react-router";
import { FormDialog, Select, useOptions } from "../components/forms";
import { ResourcePage } from "../components/Resource";
import { Badge, type ColumnDef, ErrorNote, Facts, Field, Loading, PageHeader, Pager, statusName, Table, useSubmit, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { addDays, formatCount, formatDate, formatMoney, formatQty, formatTime, todayIn } from "../lib/format";
import type { DeliveryRoute, DeliveryStop, Planning, PlanResult, RouteRow } from "../lib/types";
import { useApi } from "../lib/useApi";
import { useList } from "../lib/useList";

const RouteMap = lazy(() => import("../components/RouteMap")); // the map library loads only when needed
const FUELS = [{ value: "diesel", label: "Diesel" }, { value: "petrol", label: "Petrol" }, { value: "cng", label: "CNG" }, { value: "electric", label: "Electric" }];
const FUEL_UNIT: Record<string, string> = { diesel: "Diesel price per litre", petrol: "Petrol price per litre", cng: "CNG price per kg", electric: "Electricity price per kWh" };
const WAREHOUSES = "/warehouses?size=200&is_active=true";
const link = "font-medium whitespace-nowrap text-brand underline underline-offset-4";
const clock = (iso: string, timeZone: string) => new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", timeZone });
const hours = (open: string | null, close: string | null) => (open || close ? `${open?.slice(0, 5) ?? "00:00"} to ${close?.slice(0, 5) ?? "24:00"}` : "Any time");
const DISTANCES = "Distances and times are estimates from the coordinates and your average speed. They are not road distances and do not include traffic.";
const ROADS = "The distance follows the roads. Times are calculated with your average speed and do not include traffic.";

function Tabs() {
  return (
    <nav aria-label="Vehicles and drivers" className="mb-4 flex gap-4 text-sm">
      {[["/vehicles", "Vehicles"], ["/vehicles/drivers", "Drivers"]].map(([to, label]) => (
        <NavLink key={to} to={to!} end className={({ isActive }) => (isActive ? "font-semibold" : "text-brand underline underline-offset-4")}>{label}</NavLink>
      ))}
    </nav>
  );
}
const cost = (v: string | null) => (v === null ? "Hidden" : formatMoney(v));

export function Vehicles() {
  return (
    <ResourcePage
      title="Vehicles"
      singular="vehicle"
      path="/vehicles"
      area="logistics"
      filter={{ name: "warehouse_id", label: "Warehouses", options: "/warehouses?size=200" }}
      columns={[
        { head: "Code", cell: (r) => <span className="whitespace-nowrap">{r.code}</span> },
        { head: "Type", cell: (r) => r.vehicle_type.replace(/_/g, " ") },
        { head: "Warehouse", cell: (r) => r.warehouse_name },
        { head: "Load", number: true, cell: (r) => `${formatQty(r.capacity_kg)} kg, ${formatQty(r.capacity_m3)} m³` },
        { head: "Fuel", cell: (r) => FUELS.find((f) => f.value === r.fuel_type)?.label ?? r.fuel_type },
        { head: "Km per unit of fuel", number: true, cell: (r) => formatQty(r.km_per_litre) },
        { head: "Fixed cost per trip", number: true, cell: (r) => cost(r.fixed_cost_per_trip) },
      ]}
      fields={[
        { name: "code", label: "Code", required: true, hint: "For example the number plate" },
        { name: "vehicle_type", label: "Type", required: true, hint: "For example pickup or mini truck" },
        { name: "warehouse_id", label: "Warehouse", type: "select", required: true, options: WAREHOUSES },
        { name: "fuel_type", label: "Fuel", type: "select", required: true, choices: FUELS },
        { name: "capacity_kg", label: "Maximum load, kg", type: "number", required: true },
        { name: "capacity_m3", label: "Load space, m³", type: "number", required: true },
        { name: "km_per_litre", label: "Km per unit of fuel", type: "number", required: true, hint: "Per litre, per kg of CNG or per kWh" },
        { name: "fixed_cost_per_trip", label: "Fixed cost per trip", type: "number", required: true, start: "0", hint: "Without fuel and driver" },
      ]}
    >
      <Tabs />
    </ResourcePage>
  );
}

export function Drivers() {
  return (
    <ResourcePage
      title="Drivers"
      singular="driver"
      path="/drivers"
      area="logistics"
      filter={{ name: "warehouse_id", label: "Warehouses", options: "/warehouses?size=200" }}
      columns={[
        { head: "Code", cell: (r) => <span className="whitespace-nowrap">{r.code}</span> },
        { head: "Name", cell: (r) => r.name },
        { head: "Warehouse", cell: (r) => r.warehouse_name },
        { head: "Phone", cell: (r) => r.phone ?? "Not set" },
        { head: "Cost per trip", number: true, cell: (r) => cost(r.cost_per_trip) },
      ]}
      fields={[
        { name: "code", label: "Code", required: true },
        { name: "name", label: "Name", required: true },
        { name: "warehouse_id", label: "Warehouse", type: "select", required: true, options: WAREHOUSES },
        { name: "phone", label: "Phone" },
        { name: "cost_per_trip", label: "Cost per trip", type: "number", required: true, start: "0" },
      ]}
    >
      <Tabs />
    </ResourcePage>
  );
}

function useRouteColumns(): ColumnDef<RouteRow>[] {
  const { company } = useMe();
  return [
    { head: "Route", cell: (r) => <Link className={link} to={`/routes/${r.id}`}>{r.number}</Link> },
    { head: "Day", cell: (r) => <span className="whitespace-nowrap">{formatDate(r.route_date)}<div className="text-xs text-muted">{clock(r.start_at, company.timezone)} to {clock(r.return_at, company.timezone)}</div></span> },
    { head: "Warehouse", cell: (r) => r.warehouse_name },
    { head: "Vehicle and driver", cell: (r) => <>{r.vehicle_code}<div className="text-xs text-muted">{r.driver_name ?? "No driver"}</div></> },
    { head: "Status", cell: (r) => <><Badge status={r.status} />{r.failed > 0 && <div className="mt-1 text-xs font-semibold text-danger">{r.failed} not delivered</div>}</> },
    { head: "Stops", number: true, cell: (r) => r.stops },
    { head: "Load", number: true, cell: (r) => <>{formatQty(r.load_kg)} kg<div className="text-xs text-muted">{Math.round(Math.max(Number(r.load_kg) / Number(r.capacity_kg), Number(r.load_m3) / Number(r.capacity_m3)) * 100)}% full</div></> },
    { head: "Distance, estimate", number: true, cell: (r) => `${formatQty(Number(r.distance_km).toFixed(1))} km` },
    { head: "Cost, estimate", number: true, cell: (r) => cost(r.total_cost) },
  ];
}

export function Routes() {
  const me = useMe();
  const columns = useRouteColumns();
  const list = useList<RouteRow>("/routes", ["status", "warehouse_id", "day"]);
  const warehouses = useOptions("/warehouses?size=200");
  return (
    <>
      <PageHeader title="Deliveries">{me.can("logistics:write") && <Link className="btn-primary" to="/routes/plan">Plan deliveries</Link>}</PageHeader>
      <div className="mb-4 flex flex-wrap gap-3">
        <input type="date" aria-label="Day" className="input w-auto" value={list.get("day")} onChange={(e) => list.set("day", e.target.value)} />
        <Select hideLabel label="Status" empty="All statuses" options={["planned", "dispatched", "completed", "cancelled"].map((value) => ({ value, label: statusName(value) }))} value={list.get("status")} onChange={(e) => list.set("status", e.target.value)} />
        <Select hideLabel label="Warehouse" empty="All warehouses" options={warehouses} value={list.get("warehouse_id")} onChange={(e) => list.set("warehouse_id", e.target.value)} />
      </div>
      {list.error && <ErrorNote error={list.error} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading />}
      {list.data && !list.error && (
        <div className="card" aria-busy={list.loading}>
          <Table rows={list.data.items} empty="No routes match." columns={columns} />
          <Pager {...list.data} onPage={(p) => list.set("page", String(p))} />
        </div>
      )}
      <p className="mt-3 text-sm text-muted">{DISTANCES}</p>
    </>
  );
}

export function PlanRoutes() {
  const me = useMe();
  const warehouses = useOptions(WAREHOUSES);
  const today = todayIn(me.company.timezone);
  const [picked, setPicked] = useState("");
  const [day, setDay] = useState(addDays(today, 1));
  const warehouse = picked || String(warehouses[0]?.value ?? "");
  const path = warehouse && day ? `/routes/planning?warehouse_id=${warehouse}&day=${day}` : null;
  const { data, error, loading, reload } = useApi<Planning>(path);
  return (
    <>
      <PageHeader title="Plan deliveries" />
      <div className="card mb-6 grid gap-4 p-5 md:grid-cols-2">
        <Select label="Warehouse" options={warehouses} value={warehouse} onChange={(e) => setPicked(e.target.value)} />
        <Field label="Day" type="date" required min={today} value={day} onChange={(e) => setDay(e.target.value)} />
      </div>
      {error && <ErrorNote error={error} onRetry={reload} />}
      {!error && (!data || loading) && <Loading />}
      {!error && data && !loading && <PlanForm key={path} {...{ data, warehouse, day, reload }} />}
    </>
  );
}

function PlanForm({ data, warehouse, day, reload }: { data: Planning; warehouse: string; day: string; reload: () => void }) {
  const toast = useToast();
  const columns = useRouteColumns();
  const { busy, error, fields, run } = useSubmit();
  const s = data.settings;
  const [form, setForm] = useState({ depart: s.depart.slice(0, 5), back_by: s.back_by.slice(0, 5), speed_kmh: String(Number(s.speed_kmh)), service_min: String(s.service_min), trips: String(s.trips) });
  const [prices, setPrices] = useState<Record<string, string>>(s.fuel_prices);
  const [out, setOut] = useState<Set<number>>(new Set());
  const [result, setResult] = useState<PlanResult | null>(null);
  const ids = data.orders.filter((o) => !o.problem && !out.has(o.id)).map((o) => o.id);
  const set = (name: string) => (e: { target: { value: string } }) => setForm({ ...form, [name]: e.target.value });
  const toggle = (id: number) => setOut((old) => {
    const next = new Set(old);
    if (!next.delete(id)) next.add(id);
    return next;
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const made = await api<PlanResult>("POST", "/routes/plan", {
        ...form, service_min: Number(form.service_min), trips: Number(form.trips), warehouse_id: Number(warehouse), day, order_ids: ids,
        fuel_prices: Object.fromEntries(data.fuels.filter((f) => prices[f]).map((f) => [f, prices[f]])),
      });
      toast(made.routes.length === 1 ? "1 route planned" : `${made.routes.length} routes planned`);
      setResult(made);
    });
  };
  if (result)
    return (
      <div className="space-y-6">
        <section className="card">
          <h2 className="px-4 pt-4 font-semibold">Planned routes</h2>
          <Table rows={result.routes} empty="No route could be planned." columns={columns} />
        </section>
        {result.left.length > 0 && (
          <section className="card">
            <h2 className="px-4 pt-4 font-semibold">Not planned</h2>
            <Table rows={result.left.map((l) => ({ ...l, id: l.order_id }))} empty="" columns={[
              { head: "Order", cell: (l) => <Link className={link} to={`/orders/${l.order_id}`}>{l.number}</Link> },
              { head: "Retailer", cell: (l) => l.retailer_name },
              { head: "Reason", cell: (l) => l.reason },
            ]} />
          </section>
        )}
        <div className="flex flex-wrap gap-3">
          <button type="button" className="btn-plain" onClick={reload}>Plan more</button>
          <Link className="btn-plain" to="/routes">All deliveries</Link>
        </div>
      </div>
    );
  return (
    <form onSubmit={submit}>
      {error && <div className="mb-4"><ErrorNote error={error} onRetry={error.code === "changed" ? reload : undefined} /></div>}
      <fieldset className="card mb-6 p-5">
        <legend className="sr-only">Settings</legend>
        <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Field label="Leave from" type="time" required error={fields.depart} value={form.depart} onChange={set("depart")} />
          <Field label="Back by" type="time" required error={fields.back_by} value={form.back_by} onChange={set("back_by")} />
          <Field label="Average speed, km/h" inputMode="decimal" required error={fields.speed_kmh} value={form.speed_kmh} onChange={set("speed_kmh")} />
          <Field label="Minutes per stop" inputMode="numeric" pattern="[0-9]+" required error={fields.service_min} value={form.service_min} onChange={set("service_min")} />
          <Select label="Trips per vehicle" options={[1, 2, 3, 4].map((n) => ({ value: n, label: `At most ${n}` }))} value={form.trips} onChange={set("trips")} />
          {data.fuels.map((f) => <Field key={f} label={FUEL_UNIT[f] ?? f} inputMode="decimal" pattern="[0-9]*\.?[0-9]*" required error={fields[`fuel_prices.${f}`]} value={prices[f] ?? ""} onChange={(e) => setPrices({ ...prices, [f]: e.target.value })} />)}
        </div>
        <p className="mt-4 text-sm">Free on this day: {data.vehicles} {data.vehicles === 1 ? "vehicle" : "vehicles"} and {data.drivers} {data.drivers === 1 ? "driver" : "drivers"}. <Link className="text-brand underline underline-offset-4" to="/vehicles">Vehicles and drivers</Link></p>
      </fieldset>
      <div className="card">
        <Table
          rows={data.orders}
          empty="No confirmed orders are waiting in this warehouse."
          columns={[
            { head: "Plan", cell: (o) => <input type="checkbox" className="size-4 accent-brand" aria-label={`Plan ${o.number}`} disabled={!!o.problem} checked={!o.problem && !out.has(o.id)} onChange={() => toggle(o.id)} /> },
            { head: "Order", cell: (o) => <><Link className={link} to={`/orders/${o.id}`}>{o.number}</Link>{o.problem && <div className="mt-1 text-xs text-danger">{o.problem}</div>}</> },
            { head: "Retailer", cell: (o) => <>{o.retailer_name}<div className="text-xs text-muted">{o.city}</div></> },
            { head: "Date", cell: (o) => <span className="whitespace-nowrap">{formatDate(o.order_date)}</span> },
            { head: "Delivery window", cell: (o) => hours(o.window_open, o.window_close) },
            { head: "Priority", number: true, cell: (o) => o.priority },
            { head: "Weight", number: true, cell: (o) => (o.weight_kg === null ? "Not known" : `${formatQty(o.weight_kg)} kg`) },
          ]}
        />
      </div>
      {data.total > data.orders.length && <p className="mt-3 text-sm">The first {data.orders.length} of {formatCount(data.total)} waiting orders are shown. Plan these first.</p>}
      <div className="mt-6 flex flex-wrap items-center gap-4">
        <button type="submit" className="btn-primary" disabled={busy || !ids.length || !data.vehicles || !data.drivers}>{busy ? "Planning, up to 10 seconds" : ids.length === 1 ? "Plan 1 order" : `Plan ${ids.length} orders`}</button>
        <Link className="btn-plain" to="/routes">Back</Link>
      </div>
      <p className="mt-3 max-w-3xl text-sm text-muted">The plan looks for the lowest cost that fits the load limits, delivery windows and working hours. Each route says whether its distance follows the roads or is an estimate.</p>
    </form>
  );
}

export function RoutePage() {
  const { id } = useParams();
  const me = useMe();
  const toast = useToast();
  const { data, error, loading, reload } = useApi<DeliveryRoute>(`/routes/${id}`);
  const { busy, error: failed, run } = useSubmit();
  const [asking, setAsking] = useState<"cancel" | DeliveryStop | null>(null);
  const [changing, setChanging] = useState(false);
  if (error) return <ErrorNote error={error} onRetry={reload} />;
  if (loading || !data) return <Loading />;
  const zone = me.company.timezone;
  const step = (name: string, done: string, body?: object) => run(async () => {
    await api("POST", `/routes/${data.id}/${name}`, body);
    toast(done);
    setAsking(null);
    reload();
  });
  const plan = me.can("logistics:write");
  const move = plan && me.can("inventory:write");
  const s = data.status;
  const open = data.deliveries.filter((d) => d.status === "dispatched").map((d) => d.id);
  const shown = data.deliveries.filter((d) => d.status !== "cancelled" || s === "cancelled");
  const placed = shown.flatMap((d, n) => (d.latitude === null || d.longitude === null ? [] : [{ lat: d.latitude, lon: d.longitude, label: String(n + 1), name: d.retailer_name }]));
  const act = "text-sm underline underline-offset-4";
  return (
    <>
      <PageHeader title={`Route ${data.number}`}>
        <div className="flex flex-wrap gap-2">
          {s === "planned" && plan && <button type="button" className="btn-plain" onClick={() => setChanging(true)}>Change driver</button>}
          {s === "planned" && move && <button type="button" className="btn-primary" disabled={busy || data.route_date > todayIn(zone)} onClick={() => step("dispatch", "Vehicle sent, stock taken out")}>Send vehicle</button>}
          {s === "dispatched" && move && open.length > 0 && <button type="button" className="btn-primary" disabled={busy} onClick={() => step("outcome", "Deliveries recorded", { delivery_ids: open, outcome: "delivered" })}>{open.length === shown.length ? "All delivered" : "Rest delivered"}</button>}
          {s === "planned" && plan && <button type="button" className="btn-plain text-danger" onClick={() => setAsking("cancel")}>Cancel route</button>}
        </div>
      </PageHeader>
      {failed && !asking && <div className="mb-4"><ErrorNote error={failed} onRetry={reload} /></div>}
      <Facts items={[
        ["Status", <Badge status={s} />],
        ["Day", <>{formatDate(data.route_date)}, {clock(data.start_at, zone)} to {clock(data.return_at, zone)}</>],
        ["Warehouse", data.warehouse_name],
        ["Vehicle", `${data.vehicle_code}, ${data.vehicle_type.replace(/_/g, " ")}`],
        ["Driver", <>{data.driver_name ?? "None"}{data.driver_phone && <a className="block text-brand underline underline-offset-4" href={`tel:${data.driver_phone}`}>{data.driver_phone}</a>}</>],
        ["Load", `${formatQty(data.load_kg)} of ${formatQty(data.capacity_kg)} kg, ${formatQty(Number(data.load_m3).toFixed(2))} of ${formatQty(data.capacity_m3)} m³`],
        [data.on_roads ? "Distance by road" : "Distance, estimate", `${formatQty(Number(data.distance_km).toFixed(1))} km at ${formatQty(data.speed_kmh)} km/h`],
        ["Cost, estimate", data.total_cost === null ? "Hidden" : <>{formatMoney(data.total_cost)}<span className="block text-xs text-muted">of which fuel {formatMoney(data.fuel_cost)}</span></>],
      ]} />
      {s === "planned" && data.route_date > todayIn(zone) && <p className="mb-4 text-sm text-muted">The vehicle can be sent on {formatDate(data.route_date)}.</p>}
      {data.latitude !== null && data.longitude !== null && placed.length > 0 && (
        <Suspense fallback={<Loading label="Loading the map" />}>
          <RouteMap start={{ lat: data.latitude, lon: data.longitude, label: "W", name: data.warehouse_name }} stops={placed} />
        </Suspense>
      )}
      <ol className="card divide-y divide-line">
        {shown.map((d, n) => (
          <li key={d.id} className="grid gap-3 p-4 md:grid-cols-[2rem_1fr_1fr_auto]">
            <span className="font-semibold tabular-nums">{n + 1}</span>
            <div>
              <p className="font-medium">{d.retailer_name}</p>
              <p className="text-sm text-muted">{d.city ?? "City not set"}{d.phone && <>, <a className="text-brand underline underline-offset-4" href={`tel:${d.phone}`}>{d.phone}</a></>}</p>
              <p className="mt-1 text-sm">Arrives about {d.planned_arrival ? clock(d.planned_arrival, zone) : "Not known"} <span className="text-muted">(open {hours(d.window_open, d.window_close).toLowerCase()})</span></p>
            </div>
            <div className="text-sm">
              <Link className={link} to={`/orders/${d.order_id}`}>{d.order_number}</Link>{d.is_part && <span className="ml-2 text-amber-950">Part of the order</span>}
              <ul className="mt-1 text-muted">{d.items.map((i) => <li key={i.sku}>{formatQty(i.quantity)} {i.unit} {i.product_name}</li>)}</ul>
            </div>
            <div className="flex flex-wrap items-start gap-3 md:flex-col md:items-end">
              <Badge status={d.status} />
              {d.delivered_at && <span className="text-xs text-muted">{formatTime(d.delivered_at, zone)}</span>}
              {d.status === "planned" && plan && <button type="button" className={`${act} text-danger`} disabled={busy} aria-label={`Take off ${d.order_number}`} onClick={() => step("take-off", "Order taken off the route", { delivery_ids: [d.id] })}>Take off</button>}
              {d.status === "dispatched" && move && <button type="button" className={`${act} text-brand`} disabled={busy} aria-label={`Delivered ${d.order_number}`} onClick={() => step("outcome", "Delivery recorded", { delivery_ids: [d.id], outcome: "delivered" })}>Delivered</button>}
              {d.status === "dispatched" && move && <button type="button" className={`${act} text-danger`} disabled={busy} aria-label={`Not delivered ${d.order_number}`} onClick={() => setAsking(d)}>Not delivered</button>}
            </div>
          </li>
        ))}
      </ol>
      <p className="mt-3 text-sm text-muted">{data.on_roads ? ROADS : DISTANCES}</p>
      {asking === "cancel" && (
        <FormDialog title={`Cancel route ${data.number}?`} submit="Cancel route" danger busy={busy} error={failed} onClose={() => setAsking(null)} onSubmit={() => step("cancel", "Route cancelled")}>
          <p className="text-sm">Its orders stay confirmed and can be planned again.</p>
        </FormDialog>
      )}
      {asking && asking !== "cancel" && (
        <FormDialog title={`${asking.order_number} not delivered?`} submit="Record" danger busy={busy} error={failed} onClose={() => setAsking(null)} onSubmit={() => step("outcome", "Recorded, goods are back in stock", { delivery_ids: [asking.id], outcome: "failed" })}>
          <p className="text-sm">{asking.is_part ? "Once every part of this order has a result, the goods that came back are booked into stock." : "The goods are booked back into stock and stay reserved. The order can be planned again."} If goods were damaged, record that afterwards in Inventory.</p>
        </FormDialog>
      )}
      {changing && <ChangeDriver route={data} onClose={(saved) => { setChanging(false); if (saved) reload(); }} />}
    </>
  );
}

function ChangeDriver({ route, onClose }: { route: DeliveryRoute; onClose: (saved: boolean) => void }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const drivers = useOptions(`/drivers?size=200&is_active=true&warehouse_id=${route.warehouse_id}`);
  const [driver, setDriver] = useState(String(route.driver_id ?? ""));
  const save = () => run(async () => {
    await api("PUT", `/routes/${route.id}/driver`, { driver_id: Number(driver) });
    toast("Driver changed");
    onClose(true);
  });
  return (
    <FormDialog title="Change driver" submit="Save" shown={["driver_id"]} {...{ busy, error }} onClose={() => onClose(false)} onSubmit={save}>
      <Select label="Driver" required options={drivers} error={fields.driver_id} value={driver} onChange={(e) => setDriver(e.target.value)} />
    </FormDialog>
  );
}
