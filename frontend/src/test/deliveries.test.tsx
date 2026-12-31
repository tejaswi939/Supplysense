import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeAll, expect, test, vi } from "vitest";
import { App } from "../App";
import { todayIn } from "../lib/format";

beforeAll(async () => {
  await import("../components/RouteMap");
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
});

const COMPANY = { id: 1, name: "Acme", timezone: "Asia/Kolkata", currency: "INR", data_class: "actual" };
const ALL = ["catalog:read", "sales:read", "sales:write", "inventory:read", "inventory:write", "logistics:read", "logistics:write", "analytics:read"];
const page = (...items: object[]) => ({ items, total: items.length, page: 1, size: 25 });
type Handler = (body: any, url: string) => [number, unknown];
function start(path: string, routes: Record<string, Handler>, permissions = ALL) {
  const calls: { key: string; body: any }[] = [];
  const all: Record<string, Handler> = {
    "POST /auth/refresh": () => [200, { access_token: "t" }],
    "GET /auth/me": () => [200, { id: 1, full_name: "Olive", role: { id: 1, name: "Owner" }, company: COMPANY, permissions }],
    "GET /warehouses": () => [200, page({ id: 1, name: "Hub" })],
    "GET /categories": () => [200, page()],
    ...routes,
  };
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const key = `${init.method} ${url.replace("/api/v1", "").split("?")[0]}`;
    const body = init.body ? JSON.parse(init.body as string) : undefined;
    calls.push({ key, body });
    if (!all[key]) throw new Error(`unexpected request ${key}`);
    const [status, reply] = all[key](body, url);
    return new Response(JSON.stringify(reply), { status });
  });
  render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
  return calls;
}
const sent = (calls: { key: string; body: any }[], key: string) => calls.filter((c) => c.key === key).map((c) => c.body);

const TODAY = todayIn("Asia/Kolkata");
const ROW = { id: 3, number: "DR-000003", status: "planned", route_date: TODAY, start_at: "2026-01-05T04:00:00Z", return_at: "2026-01-05T07:30:00Z", warehouse_id: 1, warehouse_name: "Hub", vehicle_id: 1, vehicle_code: "V1", vehicle_type: "mini_truck", driver_id: 2, driver_name: "Dev", stops: 2, delivered: 0, failed: 0, distance_km: "41.250000", load_kg: "300", load_m3: "3", capacity_kg: "750", capacity_m3: "4", fuel_cost: "250.00", total_cost: "1150.00" };
const STOP = { id: 11, order_id: 4, order_number: "SO-000004", retailer_name: "Corner Shop", city: "Hyderabad", phone: "9876543210", window_open: "09:00:00", window_close: null, status: "planned", planned_arrival: "2026-01-05T04:40:00Z", delivered_at: null, weight_kg: "150", is_part: false, latitude: 17.45, longitude: 78.4, items: [{ sku: "TEA", product_name: "Assam Tea", unit: "case", quantity: "15.000" }] };
const ROUTE = { ...ROW, driver_phone: null, speed_kmh: "25", service_min: 15, fuel_price: "90", on_roads: false, latitude: 17.4, longitude: 78.4, deliveries: [STOP, { ...STOP, id: 12, order_id: 5, order_number: "SO-000005", retailer_name: "Far Shop", is_part: true }] };
const WAIT = { id: 4, number: "SO-000004", retailer_name: "Corner Shop", city: "Hyderabad", priority: 0, order_date: "2026-01-04", window_open: null, window_close: null, weight_kg: 150, volume_m3: 1, problem: null };
const PLANNING = { settings: { depart: "09:00:00", back_by: "18:00:00", speed_kmh: "25", service_min: 15, trips: 2, fuel_prices: {} }, fuels: ["diesel"], vehicles: 1, drivers: 1, total: 3, orders: [WAIT, { ...WAIT, id: 5, number: "SO-000005" }, { ...WAIT, id: 6, number: "SO-000006", weight_kg: null, problem: "The retailer has no latitude and longitude" }] };

test("orders are chosen, planned, and those left out say why", async () => {
  const calls = start("/routes/plan", {
    "GET /routes/planning": () => [200, PLANNING],
    "POST /routes/plan": () => [201, { routes: [ROW], left: [{ order_id: 4, number: "SO-000004", retailer_name: "Corner Shop", reason: "No room or time left in the free vehicles" }] }],
  });
  expect(await screen.findByText("The retailer has no latitude and longitude")).toBeVisible();
  expect(screen.getByLabelText("Plan SO-000006")).toBeDisabled();
  await userEvent.click(screen.getByLabelText("Plan SO-000005"));
  await userEvent.type(screen.getByLabelText("Diesel price per litre"), "92.5");
  await userEvent.click(screen.getByRole("button", { name: "Plan 1 order" }));
  expect(await screen.findByRole("link", { name: "DR-000003" })).toHaveAttribute("href", "/routes/3");
  expect(screen.getByText("No room or time left in the free vehicles")).toBeVisible();
  expect(screen.getByText("75% full")).toBeVisible();
  expect(sent(calls, "POST /routes/plan")[0]).toMatchObject({ warehouse_id: 1, order_ids: [4], fuel_prices: { diesel: "92.5" }, service_min: 15, trips: 2 });
});

test("a result is recorded per stop, and not delivered asks first", async () => {
  const calls = start("/routes/3", {
    "GET /routes/3": () => [200, { ...ROUTE, status: "dispatched", deliveries: ROUTE.deliveries.map((d) => ({ ...d, status: "dispatched" })) }],
    "POST /routes/3/outcome": () => [200, ROUTE],
  });
  expect(await screen.findAllByText(/Arrives about 10:10/)).toHaveLength(2);
  expect(screen.getByText("Part of the order")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Not delivered SO-000004" }));
  expect(screen.getByText(/stay reserved/)).toBeVisible();
  expect(sent(calls, "POST /routes/3/outcome")).toHaveLength(0);
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Record" }));
  await userEvent.click(await screen.findByRole("button", { name: "All delivered" }));
  await screen.findByText("Deliveries recorded");
  expect(sent(calls, "POST /routes/3/outcome")).toEqual([{ delivery_ids: [11], outcome: "failed" }, { delivery_ids: [11, 12], outcome: "delivered" }]);
});

test("a route of another day cannot be sent, and viewers get no buttons", async () => {
  start("/routes/3", { "GET /routes/3": () => [200, { ...ROUTE, route_date: "2999-01-01" }] });
  expect(await screen.findByRole("button", { name: "Send vehicle" })).toBeDisabled();
});

test("viewers see neither costs nor buttons", async () => {
  start("/routes/3", { "GET /routes/3": () => [200, { ...ROUTE, total_cost: null, fuel_cost: null }] }, ["catalog:read", "logistics:read"]);
  expect(await screen.findByText("Hidden")).toBeVisible();
  expect(screen.queryByRole("button", { name: /Send|Take off|Cancel|Change/ })).toBeNull();
});

test("a vehicle is added with a fuel from the list", async () => {
  const calls = start("/vehicles", { "GET /vehicles": () => [200, page()], "POST /vehicles": () => [201, {}] });
  await userEvent.click(await screen.findByRole("button", { name: "Add vehicle" }));
  const dialog = within(screen.getByRole("dialog"));
  await userEvent.type(dialog.getByLabelText("Code"), "TS09");
  await userEvent.type(dialog.getByLabelText("Type"), "van");
  await userEvent.selectOptions(await dialog.findByLabelText("Warehouse"), await dialog.findByRole("option", { name: "Hub" }));
  await userEvent.selectOptions(dialog.getByLabelText("Fuel"), "CNG");
  await userEvent.type(dialog.getByLabelText("Maximum load, kg"), "750");
  await userEvent.type(dialog.getByLabelText("Load space, m³"), "4");
  await userEvent.type(dialog.getByLabelText("Km per unit of fuel"), "16");
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  await screen.findByText("Added vehicle");
  expect(sent(calls, "POST /vehicles")[0]).toMatchObject({ code: "TS09", warehouse_id: 1, fuel_type: "cng", fixed_cost_per_trip: "0" });
});

test("an order on a route is steered from the route", async () => {
  const order = { id: 4, number: "SO-000004", external_ref: null, order_date: "2026-01-05", status: "confirmed", source: "app", priority: 0, retailer_id: 1, retailer_name: "Corner Shop", warehouse_id: 1, warehouse_name: "Hub", lines: 0, net: "0", gst: "0", total: "0", items: [], returns: [], deliveries: [{ route_id: 3, route_number: "DR-000003", status: "planned", planned_arrival: null, delivered_at: null }] };
  start("/orders/4", { "GET /sales/orders/4": () => [200, order] });
  expect(await screen.findByRole("link", { name: "DR-000003" })).toHaveAttribute("href", "/routes/3");
  expect(screen.queryByRole("button", { name: /Dispatch|Reopen|Cancel order/ })).toBeNull();
});

test("the map loads streets only when asked", async () => {
  localStorage.clear();
  const evil = "<img src=x onerror=alert(1)>";
  start("/routes/3", { "GET /routes/3": () => [200, { ...ROUTE, on_roads: true, deliveries: [{ ...STOP, retailer_name: evil }] }] });
  const map = within(await screen.findByRole("region", { name: "Map" }));
  expect(map.getByText("W")).toBeInTheDocument();
  expect(map.getByText("1")).toBeInTheDocument();
  expect(document.querySelector("img")).toBeNull();
  await userEvent.click(map.getByText("1"));
  expect(await map.findByText(evil)).toBeInTheDocument(); // as text
  expect(screen.getByText("Distance by road")).toBeVisible();
  await userEvent.click(map.getByRole("button", { name: "Show streets" }));
  expect(map.getByRole("link", { name: "OpenStreetMap" })).toBeVisible();
  expect(localStorage.getItem("supplysense.streets")).toBe("yes");
});
