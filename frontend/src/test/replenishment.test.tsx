import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeAll, expect, test, vi } from "vitest";
import { App } from "../App";

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
});

const COMPANY = { id: 1, name: "Acme", timezone: "Asia/Kolkata", currency: "INR", data_class: "actual" };
const ALL = ["catalog:read", "purchasing:read", "purchasing:write", "inventory:read", "inventory:write", "analytics:read"];
const page = (...items: object[]) => ({ items, total: items.length, page: 1, size: 25 });
type Handler = (body: any) => [number, unknown];
function start(path: string, routes: Record<string, Handler>, permissions = ALL) {
  const calls: { key: string; body: any }[] = [];
  const all: Record<string, Handler> = {
    "POST /auth/refresh": () => [200, { access_token: "t" }],
    "GET /auth/me": () => [200, { id: 1, full_name: "Olive", role: { id: 1, name: "Owner" }, company: COMPANY, permissions }],
    "GET /warehouses": () => [200, page({ id: 1, name: "Hub" }, { id: 2, name: "North" })],
    ...routes,
  };
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const key = `${init.method} ${url.replace("/api/v1", "").split("?")[0]}`;
    const body = init.body ? JSON.parse(init.body as string) : undefined;
    calls.push({ key, body });
    if (!all[key]) throw new Error(`unexpected request ${key}`);
    const [status, reply] = all[key](body);
    return new Response(status === 204 ? null : JSON.stringify(reply), { status });
  });
  render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
  return calls;
}
const sent = (calls: { key: string; body: any }[], key: string) => calls.filter((c) => c.key === key).map((c) => c.body);

const WHY = { available: 30, incoming: 0, leaving: 0, per_day: 10, days: 11, expected_demand: 110, safety_stock: 12, order_level: 122, order_up_to: 192, days_left: 3, lead_time_days: 4, review_days: 7, service_level: 0.95, notes: ["raised_to_minimum_order"], urgent: true };
const REC = { id: 5, warehouse_id: 1, warehouse_name: "Hub", product_id: 7, sku: "TEA", product_name: "Assam Tea", unit: "case", source: "supplier", source_name: "Tea Estate", quantity: "162.000", expected_date: "2026-02-05", expected_cost: "11340.00", explanation: WHY };
const STATUS = { forecast_until: "2026-01-31", calculated_at: "2026-02-01T05:00:00Z", review_days: 14, service_level: 0.98, open: 1, urgent: 1, no_supplier: 2, late_weight: 0.1, budget: null, cost: "11340.00", postponed: 0, postponed_cost: null };

test("recommendations are explained and turned into draft orders", async () => {
  let open = true;
  const calls = start("/replenishment", {
    "GET /replenishment/status": () => [200, STATUS],
    "GET /replenishment": () => [200, open ? page(REC) : page()],
    "POST /replenishment/accept": () => { open = false; return [200, { purchase_orders: [{ id: 3, number: "PO-000003" }], transfers: [] }]; },
  });
  expect(await screen.findByText("Urgent")).toBeVisible();
  expect(screen.getByText(/2 forecast products have no supplier/)).toBeVisible();
  expect(screen.getByText(/110 in 11 days: 4 days of lead time, plus 7 until you order again/)).toBeInTheDocument();
  expect(screen.getByText("Raised to the supplier's minimum order.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Create draft orders" })).toBeDisabled();
  await userEvent.click(screen.getByLabelText("Select Assam Tea, Hub"));
  await userEvent.click(screen.getByRole("button", { name: "Create draft orders" }));
  expect(await screen.findByRole("link", { name: "PO-000003" })).toHaveAttribute("href", "/purchase-orders/3");
  expect(await screen.findByText("No open recommendations.")).toBeVisible();
  expect(sent(calls, "POST /replenishment/accept")).toEqual([{ ids: [5] }]);
});

test("the last settings are kept and can be changed", async () => {
  const calls = start("/replenishment", { "GET /replenishment/status": () => [200, STATUS], "GET /replenishment": () => [200, page(REC)], "POST /replenishment/calculate": () => [200, { created: 0 }] });
  expect(await screen.findByLabelText("You order every")).toHaveValue("14");
  await userEvent.selectOptions(screen.getByLabelText("Target: demand covered"), "95%");
  await userEvent.type(screen.getByLabelText("Budget before GST, ₹"), "50000");
  await userEvent.selectOptions(screen.getByLabelText("Always late counts as"), "Price only");
  await userEvent.click(screen.getByRole("button", { name: "Calculate" }));
  expect(await screen.findByText("Nothing can be ordered now")).toBeVisible();
  expect(sent(calls, "POST /replenishment/calculate")).toEqual([{ review_days: 14, service_level: 0.95, budget: "50000", late_weight: 0 }]);
});

test("postponed purchases give their reason and cannot be ordered", async () => {
  const record = { name: "Tea Estate", orders: 12, late: 0.05, damaged: 0.01, cheaper: { name: "Cheap Tea", orders: 8, late: 0.5, damaged: 0, } };
  const later = { ...REC, explanation: { ...WHY, postponed: "budget", supplier: record } };
  start("/replenishment", { "GET /replenishment/status": () => [200, { ...STATUS, open: 0, postponed: 1, postponed_cost: "11340.00" }], "GET /replenishment": () => [200, page(later)] });
  await userEvent.click(await screen.findByRole("button", { name: "Show them" }));
  expect(await screen.findByText("Not within the budget")).toBeVisible();
  expect(screen.getByText("Cheap Tea has a lower price, but 50% of its 8 orders were late and 0% of the goods damaged.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Create draft orders" })).toBeNull();
  expect(screen.queryByRole("checkbox")).toBeNull();
});

test("readers see neither costs nor buttons", async () => {
  start("/replenishment", { "GET /replenishment/status": () => [200, { ...STATUS, forecast_until: null }], "GET /replenishment": () => [200, page({ ...REC, expected_cost: null })] }, ["catalog:read", "purchasing:read"]);
  expect(await screen.findByText("Assam Tea")).toBeVisible();
  expect(await screen.findByText(/is needed first/)).toBeVisible();
  expect(screen.queryByRole("button", { name: "Calculate" })).toBeNull();
  expect(screen.queryByText("Cost before GST")).toBeNull();
  expect(screen.queryByRole("checkbox")).toBeNull();
});

const ITEM = { id: 1, product_id: 7, sku: "MILK", product_name: "Fresh Milk", unit: "case", shelf_life_days: 30, qty_ordered: "10.000", qty_received: "2.000", qty_damaged: "1.000", unit_cost: "40.00", gst_rate: "0.05" };
const PO = { id: 3, number: "PO-000003", status: "partially_received", order_date: "2026-01-05", expected_date: "2026-01-09", received_date: null, is_late: true, supplier_id: 4, supplier_name: "Dairy Farm", warehouse_id: 1, warehouse_name: "Hub", lines: 2, net: "400.00", gst: "20.00", total: "420.00", items: [ITEM, { ...ITEM, id: 2, sku: "CURD", product_name: "Curd", qty_received: "0", qty_damaged: "0" }] };

test("a delivery in two batches is booked and errors stay with their line", async () => {
  let tries = 0;
  const calls = start("/purchase-orders/3", {
    "GET /purchase-orders/3": () => [200, PO],
    "POST /purchase-orders/3/receive": () => (tries++ ? [200, PO] : [422, { error: { code: "batch_needed", message: "Curd: dates needed.", fields: { "lines.0.batch_code": "Needed" } } }]),
  });
  expect(await screen.findByText("Late")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Receive goods" }));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getAllByLabelText("Good units").map((i) => (i as HTMLInputElement).value)).toEqual(["7", "10"]);
  await userEvent.clear(dialog.getAllByLabelText("Good units")[0]!);          // milk did not arrive
  await userEvent.click(dialog.getAllByRole("button", { name: "Add another batch" })[1]!);
  await userEvent.type(dialog.getAllByLabelText("Good units")[2]!, "3");
  await userEvent.click(dialog.getByRole("button", { name: "Book goods" }));
  expect(await dialog.findByText("Needed")).toBeVisible();
  expect(dialog.getAllByLabelText("Batch code").map((i) => i.getAttribute("aria-invalid"))).toEqual(["false", "true", "false"]);
  await userEvent.click(dialog.getByRole("button", { name: "Book goods" }));
  expect(await screen.findByText("Goods received")).toBeVisible();
  const [first, second] = sent(calls, "POST /purchase-orders/3/receive");
  expect(first.lines.map((l: any) => [l.order_item_id, l.quantity])).toEqual([[2, "10"], [2, "3"]]);
  expect(second.idempotency_key).toBe(first.idempotency_key);
});

test("cancelling a transfer on the road asks first", async () => {
  const T = { id: 8, number: "TR-000008", status: "in_transit", from_warehouse_id: 1, from_name: "Hub", to_warehouse_id: 2, to_name: "North", created_at: "2026-01-05T05:00:00Z", shipped_at: "2026-01-05T06:00:00Z", received_at: null, lines: 1, items: [{ id: 1, product_id: 7, sku: "TEA", product_name: "Assam Tea", unit: "case", batch_code: "B1", quantity: "4.000" }] };
  const calls = start("/transfers/8", { "GET /transfers/8": () => [200, T], "POST /transfers/8/cancel": () => [200, T] });
  await userEvent.click(await screen.findByRole("button", { name: "Cancel transfer" }));
  expect(screen.getByText(/booked back into Hub/)).toBeVisible();
  expect(sent(calls, "POST /transfers/8/cancel")).toHaveLength(0);
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel transfer" }));
  expect(await screen.findByText("Transfer cancelled")).toBeVisible();
});
