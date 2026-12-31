import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeAll, expect, test, vi } from "vitest";
import { App } from "../App";

beforeAll(async () => { await import("../pages/Dashboard"); });

const COMPANY = { id: 1, name: "Acme", timezone: "Asia/Kolkata", currency: "INR", data_class: "actual", order_cost: null };
const page = (...items: object[]) => ({ items, total: items.length, page: 1, size: 25 });
const ALL = ["catalog:read", "sales:read", "inventory:read", "alerts:read", "alerts:write", "purchasing:read", "logistics:read", "analytics:read"];
const ALERT = { id: 4, alert_type: "supplier_delay", severity: "critical", status: "open", title: "PO-000001 is 9 days late", recommended_action: "Call the supplier.", details: { path: "/purchase-orders/1" }, created_at: "2026-01-05T06:00:00Z", resolved_at: null };
const DASH = {
  sales: { revenue: "400.00", orders: 1, fill_rate: 0.5, last_day: "2026-01-05", days: [] }, stock: { products: 1, dead: 0, value: 7680, excess_value: 0, turns: null },
  alerts: { checked_at: null, critical: 0, warning: 0, stockout: 0 }, purchasing: { pending: 2, late: 1, drafts: 0, on_time_rate: null }, deliveries: null, forecast: null,
};
const ROW = { warehouse_id: 1, warehouse_name: "Hub", product_id: 7, sku: "TEA", product_name: "Assam Tea", category_name: "Tea", unit: "unit", on_hand: 130, expired: 0, per_day: 1, days_left: 130, last_sale: "2026-01-05", oldest: 95, dead: false, excess: 40, eoq: null, value: 10400, excess_value: 3200, turns: 2.8 };
const STOCK = { rows: [ROW], total: 1, value: 10400, excess_value: 3200, dead: 0, ageing: [{ label: "Up to 30 days", units: 100, value: 8000 }, { label: "Over 90 days", units: 30, value: 2400 }], eoq_missing: ["the cost of placing one order, under Settings"] };
function start(path: string, extra: Record<string, unknown> = {}, permissions = ALL) {
  const calls: { key: string; query: URLSearchParams; body: any }[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const [p, q] = url.replace("/api/v1", "").split("?");
    const key = `${init.method} ${p}`;
    calls.push({ key, query: new URLSearchParams(q), body: init.body ? JSON.parse(init.body as string) : undefined });
    const all: Record<string, unknown> = {
      "POST /auth/refresh": { access_token: "t" }, "GET /auth/me": { id: 1, full_name: "Olive", role: { id: 1, name: "Owner" }, company: COMPANY, permissions },
      "GET /warehouses": page({ id: 1, name: "Hub" }), "GET /categories": page(), "GET /products": page(), "GET /retailers": page(), "GET /overview": { counts: { warehouses: 1, products: 1, categories: 1, suppliers: 1, retailers: 1, vehicles: 0, drivers: 0, sales_orders: 1 } }, "GET /dashboard": DASH,
      "GET /alerts": page(ALERT), "GET /alerts/status": { checked_at: "2026-01-05T06:00:00Z", every_minutes: 60, open: { critical: 1, warning: 0, info: 0 } },
      "POST /alerts/check": { new: 1, resolved: 2, skipped: { stockout: "Make a daily demand forecast first." } }, "PATCH /alerts/4": ALERT, "GET /performance/stock": STOCK, ...extra,
    };
    if (!(key in all)) throw new Error(`unexpected request ${key}`);
    return new Response(JSON.stringify(all[key]), { status: 200 });
  });
  render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
  return calls;
}

test("alerts lead to the record, are noted, and a check says what it could not do", async () => {
  const calls = start("/alerts");
  expect(await screen.findByRole("link", { name: "PO-000001 is 9 days late" })).toHaveAttribute("href", "/purchase-orders/1");
  await userEvent.click(screen.getByRole("button", { name: "Mark as noted: PO-000001 is 9 days late" }));
  expect(calls.find((c) => c.key === "PATCH /alerts/4")!.body).toEqual({ status: "acknowledged" });
  await userEvent.click(await screen.findByRole("button", { name: "Check now" }));
  expect(await screen.findByText(/1 new, 2 gone\. Running out of stock was not checked: Make a daily demand forecast first\./)).toBeVisible();
  await userEvent.selectOptions(screen.getByLabelText("Severity"), "Critical");
  expect(calls.filter((c) => c.key === "GET /alerts").at(-1)!.query.get("severity")).toBe("critical");
});

test("readers cannot check or note", async () => {
  start("/alerts", {}, ["catalog:read", "alerts:read"]);
  await screen.findByText("Call the supplier.");
  expect(screen.queryByRole("button", { name: /Check now|Mark as noted/ })).toBeNull();
});

test("the dashboard shows only known values and sections the role may see", async () => {
  const calls = start("/");
  const tile = async (name: string) => within((await screen.findByText(name)).closest("div")!);
  expect((await tile("Net revenue")).getByText("₹400.00")).toBeVisible();
  expect((await tile("Suppliers on time")).getByText("Not known")).toBeVisible();
  expect((await tile("Open risks")).getByText("Not checked")).toBeVisible();
  expect(screen.queryByText("Transport cost")).toBeNull();
  await userEvent.selectOptions(screen.getByLabelText("Warehouse"), "Hub");
  expect(calls.filter((c) => c.key === "GET /dashboard").at(-1)!.query.get("warehouse_id")).toBe("1");
});

test("the stock report explains what is missing and hides money", async () => {
  start("/reports");
  const row = within(await screen.findByRole("row", { name: /Assam Tea/ }));
  expect(row.getByText("₹10,400.00")).toBeVisible();
  expect(row.getByText("Not known")).toBeVisible(); // best order size
  expect(screen.getByText(/For the best order size, enter the cost of placing one order/)).toBeVisible();
  expect(screen.getByText("30 units, 23.1%")).toBeVisible();
});

test("without cost permission no money column appears", async () => {
  start("/reports/stock", { "GET /performance/stock": { ...STOCK, value: null, excess_value: null, rows: [{ ...ROW, value: null, excess_value: null }] } });
  await screen.findByRole("row", { name: /Assam Tea/ });
  expect(screen.queryByText("Value")).toBeNull();
  expect(screen.queryByText("Tied up in excess stock")).toBeNull();
});

const RULE = { name: "yours", demand: 900, supplied: 0.8, stock_value: 5000, purchase_orders: 12, ordering: 1200, holding: 300, missed_profit: 3600, total: 5100 };
const POLICY = { date_from: "2026-01-01", date_to: "2026-06-29", products: 40, left_out: 2, runs: 20, cheaper_runs: 18, service_level: 0.95, review_days: 7, results: [RULE, { ...RULE, name: "supplysense", supplied: 0.99, total: 2100 }] };
test("ordering rules are compared on request, as a simulation", async () => {
  const calls = start("/reports/ordering", { "GET /performance/policy": POLICY });
  await userEvent.clear(await screen.findByLabelText("I fill up to, days"));
  await userEvent.type(screen.getByLabelText("I fill up to, days"), "21");
  expect(calls.some((c) => c.key === "GET /performance/policy")).toBe(false);
  await userEvent.click(screen.getByRole("button", { name: "Compare" }));
  expect(await screen.findByText("₹3,000.00 less")).toBeVisible();
  expect(screen.getByText(/cheaper one in 18 of 20 tries/)).toBeVisible();
  expect(within(screen.getByRole("row", { name: /Demand supplied/ })).getByText("99.0%")).toBeVisible();
  expect(calls.find((c) => c.key === "GET /performance/policy")!.query.get("fill_to")).toBe("21");
});

test("no saving is named while a cost is missing", async () => {
  const unknown = { ordering: null, total: null };
  start("/reports/ordering", { "GET /performance/policy": { ...POLICY, cheaper_runs: null, results: POLICY.results.map((r) => ({ ...r, ...unknown })) } });
  await userEvent.click(await screen.findByRole("button", { name: "Compare" }));
  expect(await screen.findByText(/The total is not known/)).toBeVisible();
  expect(screen.queryByText(/less|more/, { selector: "strong" })).toBeNull();
});
