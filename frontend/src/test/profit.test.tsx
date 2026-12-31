import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeAll, expect, test, vi } from "vitest";
import { App } from "../App";

beforeAll(async () => {
  await import("../pages/Profit"); // loaded on demand in the app; loading the chart library takes longer than a test waits
});

const COMPANY = { id: 1, name: "Acme", timezone: "Asia/Kolkata", currency: "INR", data_class: "actual" };
const page = (...items: object[]) => ({ items, total: items.length, page: 1, size: 25 });
const ROW = { key: "2026-01", label: "2026-01", orders: 2, all_revenue: "2000.00", revenue: "1000.00", estimated_revenue: "0.00", goods_cost: "600.00", gross_profit: "400.00", delivery_cost: "450.00", losses: "80.00", profit: "-130.00", margin: -0.13 };
const REPORT = { totals: { ...ROW, key: "total", label: "Total" }, rows: [ROW], more: false, purchased: "5000.00", orders_placed: 3, ordering_cost: null, missed_units: "2.00", missed_sales: "200.00", missed_profit: "40.00", delivered_without_route: 1 };
const CHECK = { product_id: 7, sku: "TEA", product_name: "Assam Tea", recorded: "80.00", last_paid: "88.00", last_date: "2026-01-05" };
function start(reply: (query: URLSearchParams) => object, checks: object[] = [], permissions = ["catalog:read", "catalog:write", "sales:read", "analytics:read"]) {
  const calls: { key: string; query: URLSearchParams; body: any }[] = [];
  let open = checks;
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const [path, query] = url.replace("/api/v1", "").split("?");
    const key = `${init.method} ${path}`;
    const params = new URLSearchParams(query);
    calls.push({ key, query: params, body: init.body ? JSON.parse(init.body as string) : undefined });
    if (key === "PATCH /products/7") open = [];
    const all: Record<string, unknown> = {
      "POST /auth/refresh": { access_token: "t" }, "GET /auth/me": { id: 1, full_name: "Olive", role: { id: 1, name: "Owner" }, company: COMPANY, permissions },
      "GET /warehouses": page({ id: 1, name: "Hub" }), "GET /categories": page(), "GET /profit": reply(params), "GET /profit/cost-check": open,
      "GET /profit/stock": [{ warehouse_id: 1, warehouse_name: "Hub", value: "720.00", damaged_value: "80.00", holding_rate_annual: null, holding_month: null }], "PATCH /products/7": {},
    };
    if (!(key in all)) throw new Error(`unexpected request ${key}`);
    return new Response(JSON.stringify(all[key]), { status: 200 });
  });
  render(<MemoryRouter initialEntries={["/profit"]}><App /></MemoryRouter>);
  return calls;
}

test("a loss is shown as one, and unknown costs are named", async () => {
  start(() => REPORT);
  const statement = within(await screen.findByRole("region", { name: "Profit statement" }));
  expect(statement.getByText("-₹130.00")).toHaveClass("text-danger");
  expect(statement.getByText("-13.0%")).toBeVisible();
  expect(screen.getByText(/goods cost of ₹1,000.00 of ₹2,000.00 net revenue is not known/)).toBeVisible();
  expect(screen.getByText(/1 order was sent without a delivery route/)).toBeVisible();
  const beside = within(screen.getByRole("region", { name: "Not in the profit" }));
  expect(beside.getByText("Placing 3 purchase orders").nextSibling).toHaveTextContent("Not known");
  expect(beside.getByText("₹40.00")).toBeVisible();
  expect(await screen.findAllByText("Not known")).toHaveLength(2); // and the holding cost
});

test("without any known cost no profit is claimed", async () => {
  const none = { ...ROW, revenue: "0.00", goods_cost: "0.00", gross_profit: "0.00", delivery_cost: "0.00", losses: "0.00", profit: "0.00", margin: null };
  start(() => ({ ...REPORT, totals: none, rows: [none] }));
  const statement = within(await screen.findByRole("region", { name: "Profit statement" }));
  expect(statement.getAllByText("Not known")).toHaveLength(3); // gross profit, profit, margin
  const row = within(screen.getByRole("row", { name: /2026-01/ }));
  expect(row.getAllByText("Not known")).toHaveLength(3); // goods cost, profit, margin
  expect(row.getByText("₹2,000.00")).toBeVisible();
});

test("the estimate is asked for and labelled", async () => {
  const calls = start((q) => (q.get("estimate") ? { ...REPORT, totals: { ...REPORT.totals, revenue: "2000.00", estimated_revenue: "1000.00" } } : REPORT));
  await screen.findByRole("region", { name: "Profit statement" });
  expect(screen.queryByText(/Partly an estimate/)).toBeNull();
  await userEvent.click(screen.getByLabelText(/Estimate unknown goods costs/));
  expect(await screen.findByText(/Partly an estimate: for ₹1,000.00/)).toBeVisible();
  expect(screen.queryByText(/is not known, mostly/)).toBeNull();
  expect(calls.at(-1)!.query.get("group")).toBe("month");
});

test("retailers bear no stock losses, and the lowest profit can come first", async () => {
  const calls = start((q) => (q.get("group") === "retailer" ? { ...REPORT, totals: { ...REPORT.totals, losses: null }, rows: [{ ...ROW, key: "1", label: "Corner Shop", losses: null }] } : REPORT));
  await screen.findByRole("region", { name: "Profit statement" });
  await userEvent.selectOptions(screen.getByLabelText("Group by"), "By retailer");
  expect(await screen.findByText(/belong to no retailer/)).toBeVisible();
  expect(screen.queryByText("Stock losses")).toBeNull();
  await userEvent.selectOptions(screen.getByLabelText("Order"), "Lowest profit first");
  await vi.waitFor(() => expect(calls.at(-1)!.query.get("worst")).toBe("true"));
});

test("an outdated purchase cost is corrected with one click", async () => {
  const calls = start(() => REPORT, [CHECK]);
  await userEvent.click(await screen.findByRole("button", { name: "Use the last cost for Assam Tea" }));
  expect(await screen.findByText("Purchase cost updated")).toBeVisible();
  await vi.waitFor(() => expect(screen.queryByText("Purchase costs to check")).toBeNull());
  expect(calls.find((c) => c.key === "PATCH /products/7")!.body).toEqual({ purchase_cost: "88.00" });
});

test("the page is not offered without permission", async () => {
  start(() => REPORT, [], ["catalog:read", "sales:read"]);
  await screen.findByRole("link", { name: "Sales analysis" });
  expect(screen.queryByRole("link", { name: "Costs and profit" })).toBeNull();
});
