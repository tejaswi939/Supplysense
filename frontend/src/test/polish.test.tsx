import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { expect, test, vi } from "vitest";
import { App } from "../App";
import { axis } from "../lib/axis";
import { toCsv } from "../lib/csv";

const page = (...items: object[]) => ({ items, total: items.length, page: 1, size: 200 });
const ALL = ["catalog:read", "sales:read", "inventory:read", "forecasts:read", "purchasing:read", "purchasing:write", "analytics:read"];
function start(path: string, answers: Record<string, unknown>, permissions = ALL) {
  const calls: { key: string; query: URLSearchParams; body: any }[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const [p, q] = url.replace("/api/v1", "").split("?");
    const key = `${init.method} ${p}`;
    calls.push({ key, query: new URLSearchParams(q), body: init.body ? JSON.parse(init.body as string) : undefined });
    const all: Record<string, unknown> = {
      "POST /auth/refresh": { access_token: "t" }, "GET /warehouses": page({ id: 1, name: "Hub" }, { id: 2, name: "Depot" }), "GET /categories": page({ id: 3, name: "Tea" }),
      "GET /auth/me": { id: 1, full_name: "Olive", role: { id: 1, name: "Owner" }, company: { id: 1, name: "Acme", timezone: "Asia/Kolkata", currency: "INR", data_class: "synthetic" }, permissions }, ...answers,
    };
    if (!(key in all)) throw new Error(`unexpected request ${key}`);
    return new Response(JSON.stringify(all[key]), { status: 200 });
  });
  render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
  return calls;
}

test.each([0, 0.02, 1, 7, 412, 1000, 98_765])("the axis leaves 15% above a highest value of %d", (highest) => {
  const { top, ticks } = axis(highest);
  expect(top).toBeGreaterThanOrEqual(highest * 1.15);
  expect(ticks[0]).toBe(0);
  expect(ticks.length).toBeGreaterThan(2);
  expect(ticks.length).toBeLessThan(8);
  expect(ticks.at(-1)).toBeLessThanOrEqual(top);
});

test("CSV keeps commas and quotes, and a name cannot become a formula", () => {
  expect(toCsv(["A", "B"], [['Tea, "green"', -2.5], ["=1+1", null]])).toBe('A,B\r\n"Tea, ""green""",-2.5\r\n\'=1+1,\r\n');
});

const row = (id: number, sku: string, name: string, more: object) => ({ warehouse_id: 1, warehouse_name: "Hub", product_id: id, sku, product_name: name, category_name: "Tea", unit: "unit", on_hand: 10, expired: 0, per_day: 1, days_left: 10, last_sale: "2026-01-05", oldest: 9, dead: false, excess: 0, eoq: 5, value: 100, excess_value: 0, turns: 2, ...more });
const STOCK = { rows: [row(1, "P-1", "Assam Tea", { on_hand: 30, days_left: 4 }), row(2, "P-2", "Green Tea", { on_hand: 200, days_left: null }), row(3, "X-3", "Filter Coffee", { on_hand: 4, days_left: 90 })], total: 3, value: 300, excess_value: 0, dead: 0, ageing: [], eoq_missing: [] };
const names = () => screen.getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell")[0]!.firstChild!.textContent);

test("the stock table can be searched, sorted and exported as shown", async () => {
  const calls = start("/reports/stock", { "GET /performance/stock": STOCK });
  await screen.findByText("Assam Tea");
  expect(calls.find((c) => c.key === "GET /performance/stock")!.query.get("limit")).toBe("5000");
  await userEvent.click(screen.getByRole("button", { name: "Lasts, days" }));
  expect(names()).toEqual(["Assam Tea", "Filter Coffee", "Green Tea"]);
  expect(screen.getByRole("columnheader", { name: "Lasts, days" })).toHaveAttribute("aria-sort", "ascending");
  await userEvent.click(screen.getByRole("button", { name: "Lasts, days" }));
  expect(names()).toEqual(["Filter Coffee", "Assam Tea", "Green Tea"]); // a missing value stays last
  await userEvent.click(screen.getByRole("button", { name: "Lasts, days" }));
  expect(names()).toEqual(["Assam Tea", "Green Tea", "Filter Coffee"]);
  await userEvent.type(screen.getByLabelText("Search SKU or product"), "p-");
  expect(await screen.findByText("2 of 3 rows match.")).toBeVisible();

  let saved: Blob | undefined, file = "";
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: (b: Blob) => ((saved = b), "blob:x"), revokeObjectURL: () => {} }));
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) { file = this.download; });
  await userEvent.click(screen.getByRole("button", { name: "Export CSV" }));
  click.mockRestore();
  expect(file).toMatch(/^stock-report-demo-data-\d{4}-\d\d-\d\d\.csv$/);
  const lines = (await new Promise<string>((done) => { const r = new FileReader(); r.onload = () => done(r.result as string); r.readAsText(saved!); })).trim().split("\r\n");
  expect(lines).toHaveLength(3);
  expect(lines[0]).toContain("SKU,Product,Warehouse,Category");
  expect(lines[1]).toMatch(/^P-1,Assam Tea,Hub,Tea,unit,30,100,/);
});

const ANSWER = { status: "answered", topic: "stockout", text: "Three products.", how: "H.", path: "/replenishment", scope: "all", ignored: [], total: 3,
  columns: ["Product", "Warehouse", "Lasts, days", "On order"].map((label, i) => ({ label, kind: i < 2 ? "text" : "qty" })), rows: [["Assam Tea", "Depot", 0.4, 0], ["Green Tea", "Hub", 0.4, 12], ["Rose Tea", "Hub", 2, 0]] };
test("suggested questions are asked with one click, and only urgent rows lead to a filled-in order", async () => {
  const calls = start("/assistant", { "GET /assistant/examples": ["Which products may run out of stock next week?", "Which vehicles are overloaded?"], "POST /assistant/ask": ANSWER,
    "GET /products": page({ id: 7, sku: "P-7", name: "Assam Tea" }, { id: 8, sku: "P-8", name: "Assam Tea Premium" }), "GET /supplier-products": page({ product_id: 7, supplier_id: 5, supplier_name: "Leaf Co", min_order_qty: "24.000", unit_cost: "9" }) });
  const chips = within(await screen.findByRole("group", { name: "Suggested questions" }));
  await chips.findByRole("button", { name: "Which vehicles are overloaded?" });
  expect(chips.getAllByRole("button").map((b) => b.textContent)).toEqual(["Which products may run out of stock next week?", "Which items are overstocked?", "Top-selling SKUs last 30 days", "Which vehicles are overloaded?"]);
  await userEvent.click(chips.getAllByRole("button")[0]!);
  expect(await screen.findAllByText("Urgent:")).toHaveLength(1);
  const links = screen.getAllByRole("link", { name: /^Create PO/ });
  expect(links).toHaveLength(1);
  await userEvent.click(links[0]!);
  expect(await screen.findByText(/supplier's minimum order/)).toBeVisible();
  expect(screen.getByLabelText("Quantity")).toHaveValue("24");
  await vi.waitFor(() => expect(screen.getByLabelText("Deliver to")).toHaveValue("2"));
  expect(calls.some((c) => c.key === "POST /purchase-orders")).toBe(false);
});

test("without the permission there is no order button and no question that would be refused", async () => {
  start("/assistant", { "GET /assistant/examples": [], "POST /assistant/ask": ANSWER }, ["catalog:read", "inventory:read", "forecasts:read"]);
  const chips = within(await screen.findByRole("group", { name: "Suggested questions" }));
  expect(chips.getAllByRole("button")).toHaveLength(1);
  await userEvent.click(chips.getByRole("button"));
  expect(await screen.findByText("Urgent:")).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /^Create PO/ })).toBeNull();
});

test("the menu is grouped", async () => {
  start("/assistant", { "GET /assistant/examples": [] });
  const menu = within(await screen.findByRole("navigation", { name: "Main" }));
  expect(menu.getAllByRole("heading").map((h) => h.textContent)).toEqual(["Overview", "Analytics", "Operations", "Catalog & Setup"]);
  expect(within(menu.getByRole("region", { name: "Analytics" })).getByRole("link", { name: "Demand forecast" })).toBeVisible();
});
