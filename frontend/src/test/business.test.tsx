import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeAll, expect, test, vi } from "vitest";
import { App } from "../App";

beforeAll(() => {
  // jsdom has no dialogs
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
});

const COMPANY = { id: 1, name: "Acme", timezone: "Asia/Kolkata", currency: "INR", data_class: "actual" };
const ALL = ["catalog:read", "catalog:write", "sales:read", "sales:write", "inventory:read", "inventory:write", "analytics:read"];
const page = (...items: object[]) => ({ items, total: items.length, page: 1, size: 25 });
const TEA = { id: 7, sku: "TEA", name: "Assam Tea", category_id: 3, category_name: "Drinks", unit: "case", gst_rate: "0.0500", purchase_cost: "80.00", selling_price: "100.00", weight_kg: null, volume_m3: "0.010000", shelf_life_days: null, min_stock: null, max_stock: null, is_active: true };
const LINE = { id: 1, product_id: 7, sku: "TEA", product_name: "Assam Tea", unit: "case", qty_ordered: "5.000", qty_fulfilled: "0.000", qty_returned: "0", unit_price: "100.00", discount_rate: "0", gst_rate: "0.05", net: "500.00", gst: "25.00", batches: [] };
const ORDER = { id: 4, number: "SO-000004", external_ref: null, order_date: "2026-01-05", status: "draft", source: "app", priority: 0, retailer_id: 1, retailer_name: "Corner Shop", warehouse_id: 1, warehouse_name: "Hub", lines: 1, net: "500.00", gst: "25.00", total: "525.00", items: [LINE], returns: [], deliveries: [] as object[] };

type Handler = (body: Record<string, unknown> | undefined, url: string) => [number, unknown];
function start(path: string, routes: Record<string, Handler>, permissions = ALL) {
  const calls: { key: string; url: string; body: unknown }[] = [];
  const all: Record<string, Handler> = {
    "POST /auth/refresh": () => [200, { access_token: "t" }],
    "GET /auth/me": () => [200, { id: 1, full_name: "Olive", role: { id: 1, name: "Owner" }, company: COMPANY, permissions }],
    "GET /categories": () => [200, page({ id: 3, name: "Drinks" })],
    "GET /warehouses": () => [200, page({ id: 1, name: "Hub" })],
    ...routes,
  };
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const key = `${init.method} ${url.replace("/api/v1", "").split("?")[0]}`;
    const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
    calls.push({ key, url, body });
    if (!all[key]) throw new Error(`unexpected request ${key}`);
    const [status, reply] = all[key](body, url);
    return new Response(JSON.stringify(reply), { status });
  });
  render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
  return calls;
}

test("rates are shown and edited in percent but sent as fractions", async () => {
  const calls = start("/products", { "GET /products": () => [200, page(TEA)], "PATCH /products/7": () => [200, TEA] });
  await userEvent.click(await screen.findByRole("button", { name: "Edit Assam Tea" }));
  const gst = screen.getByLabelText("GST %");
  expect(gst).toHaveValue("5");
  await userEvent.clear(gst);
  await userEvent.type(gst, "12.5");
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  await screen.findByText("Changes saved");
  expect(calls.find((c) => c.key === "PATCH /products/7")?.body).toMatchObject({ gst_rate: "0.1250", volume_m3: "0.01", weight_kg: null, category_id: 3 });
});

test("a duplicate SKU is explained beside its field", async () => {
  start("/products", { "GET /products": () => [200, page()], "POST /products": () => [409, { error: { code: "duplicate", message: "Exists.", fields: { sku: "This SKU is already in use" } } }] });
  await userEvent.click(await screen.findByRole("button", { name: "Add product" }));
  for (const [label, value] of [["SKU", "TEA"], ["Name", "Tea"], ["Purchase cost", "1"], ["Selling price", "2"], ["GST %", "5"]] as const) await userEvent.type(screen.getByLabelText(label), value);
  await userEvent.selectOptions(screen.getByLabelText("Category"), "Drinks");
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("This SKU is already in use")).toBeVisible();
});

test("roles without permission see neither buttons nor costs", async () => {
  start("/products", { "GET /products": () => [200, page({ ...TEA, purchase_cost: null })] }, ["catalog:read"]);
  expect(await screen.findByText("Assam Tea")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Add product" })).toBeNull();
  expect(screen.queryByText("Cost")).toBeNull();
  expect(screen.queryByRole("link", { name: "Sales orders" })).toBeNull();
  expect(screen.queryByRole("link", { name: "Import data" })).toBeNull();
});

test("search waits for typing to pause and returns to page one", async () => {
  const calls = start("/products?page=3", { "GET /products": () => [200, { ...page(TEA), total: 90, page: 3 }] });
  await userEvent.type(await screen.findByLabelText("Search products"), "tea");
  await vi.waitFor(() => expect(calls.at(-1)?.url).toContain("q=tea"));
  expect(calls.at(-1)?.url).not.toContain("page=");
  expect(calls.filter((c) => c.key === "GET /products")).toHaveLength(2);
});

test("a shortage offers to confirm with the stock available", async () => {
  let order: object = ORDER;
  const calls = start("/orders/4", {
    "GET /sales/orders/4": () => [200, order],
    "POST /sales/orders/4/confirm": (body) => {
      if (!body?.allow_partial) return [409, { error: { code: "insufficient_stock", message: "Not enough stock. Assam Tea: 5 ordered, 3 available." } }];
      order = { ...ORDER, status: "confirmed", items: [{ ...LINE, qty_fulfilled: "3.000", batches: ["B1 (3)"] }] };
      return [200, order];
    },
  });
  await userEvent.click(await screen.findByRole("button", { name: "Confirm" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("5 ordered, 3 available");
  await userEvent.click(screen.getByRole("button", { name: "Confirm with the stock available" }));
  expect(await screen.findByRole("button", { name: "Dispatch" })).toBeVisible();
  expect(screen.getByText(/batch B1 \(3\)/)).toBeVisible();
  expect(calls.filter((c) => c.key.endsWith("confirm")).map((c) => c.body)).toEqual([{ allow_partial: false }, { allow_partial: true }]);
});

test("cancelling asks first", async () => {
  const calls = start("/orders/4", { "GET /sales/orders/4": () => [200, ORDER], "POST /sales/orders/4/cancel": () => [200, ORDER] });
  await userEvent.click(await screen.findByRole("button", { name: "Cancel order" }));
  expect(calls.some((c) => c.key.endsWith("cancel"))).toBe(false);
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel order" }));
  await screen.findByText("Order cancelled");
});

test("an order is built with the keyboard", async () => {
  const calls = start("/orders/new", {
    "GET /retailers": () => [200, page({ id: 9, name: "Corner Shop", warehouse_id: 1 })],
    "GET /products": () => [200, page(TEA)],
    "POST /sales/orders": () => [201, ORDER],
    "GET /sales/orders/4": () => [200, ORDER],
  });
  await userEvent.click(await screen.findByLabelText("Retailer"));
  await screen.findByRole("option", { name: "Corner Shop" });
  await userEvent.keyboard("{Enter}{Tab}");
  await userEvent.click(screen.getByLabelText("Product"));
  await screen.findByRole("option", { name: /Assam Tea/ });
  await userEvent.keyboard("{Enter}{Tab}");
  await userEvent.type(screen.getByLabelText("Quantity"), "5");
  expect(screen.getByLabelText("Price")).toHaveValue("100");
  expect(screen.getByText("₹525.00")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Create draft" }));
  await screen.findByText("Order SO-000004");
  expect(calls.find((c) => c.key === "POST /sales/orders")?.body).toMatchObject({ retailer_id: 9, warehouse_id: 1, items: [{ product_id: 7, quantity: "5", unit_price: "100" }] });
});

test("Enter pressed before the search has finished chooses the matching record", async () => {
  start("/orders/new", {
    "GET /retailers": (_, url) => [200, page(...[{ id: 1, name: "Apple Store", warehouse_id: 1 }, { id: 2, name: "Zebra Mart", warehouse_id: 1 }].filter((r) => r.name.includes(new URL(url, "http://x").searchParams.get("q") ?? "")))],
  });
  const field = await screen.findByLabelText("Retailer");
  await userEvent.click(field);
  await screen.findByRole("option", { name: "Apple Store" });
  await userEvent.type(field, "Zebra{Enter}", { skipClick: true });
  await vi.waitFor(() => expect(field).toHaveValue("Zebra Mart"));
});

test("import can only be saved after a clean check", async () => {
  const result = { saved: false, rows: 1, created: 1, updated: 0, skipped: 0, error_count: 0, errors: [], notes: [] };
  const replies = [{ ...result, created: 0, error_count: 1, errors: [{ row: 2, column: "sku", message: "Not found" }] }, result, { ...result, saved: true }];
  const calls = start("/import", { "GET /imports": () => [200, [{ kind: "stock", label: "Opening stock", about: "About.", columns: [{ name: "sku", required: true, help: "" }] }]], "POST /imports/stock": () => [200, replies.shift()] });
  await userEvent.upload(await screen.findByLabelText(/CSV or Excel/), new File(["sku\n1"], "a.csv"));
  await userEvent.click(screen.getByRole("button", { name: "Check file" }));
  expect(await screen.findByText("Not found")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Save import" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Check file" }));
  await userEvent.click(await screen.findByRole("button", { name: "Save import" }));
  expect(await screen.findByText("Import saved")).toBeVisible();
  expect(calls.filter((c) => c.key.startsWith("POST /imports")).map((c) => c.url.split("dry_run=")[1])).toEqual(["true", "true", "false"]);
});
