import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeAll, expect, test, vi } from "vitest";
import { App } from "../App";

const COMPANY = { id: 1, name: "Acme", gstin: null, phone: null, address: null, order_cost: null, timezone: "Asia/Kolkata", currency: "INR", data_class: "actual" };
const SELLER = { id: 9, email: "s@tea.example", full_name: "Tea Seller", role: { id: 6, name: "Supplier" }, supplier: { id: 4, name: "Tea Estate" }, is_active: true, last_login_at: null, company: COMPANY, permissions: ["supplier:portal"] };
const OWNER = { ...SELLER, id: 1, full_name: "Olive", role: { id: 1, name: "Owner" }, supplier: null, permissions: ["catalog:read", "users:manage"] };
const ORDER = { id: 3, number: "PO-000003", status: "placed", order_date: "2026-01-05", expected_date: "2099-01-09", promised_date: null as string | null, confirmed_at: null, received_date: null, warehouse_name: "Hub", lines: 1, net: "400.00", gst: "20.00", total: "420.00" };
const LINE = { id: 1, sku: "TEA", product_name: "Assam Tea", unit: "case", qty_ordered: "10.000", qty_received: "0.000", qty_damaged: "0.000", unit_cost: "40.00", gst_rate: "0.05" };
const page = (...items: unknown[]) => ({ items, total: items.length, page: 1, size: 25 });

beforeAll(() => { // jsdom has no dialogs
  HTMLDialogElement.prototype.showModal ??= function () { this.open = true; };
  HTMLDialogElement.prototype.close ??= function () { this.open = false; };
});
function serve(me: unknown, routes: Record<string, unknown>) {
  const calls: { key: string; body: unknown }[] = [];
  const all: Record<string, unknown> = { "POST /auth/refresh": { access_token: "t" }, "GET /auth/me": me, ...routes };
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const key = `${init.method} ${url.replace("/api/v1", "").split("?")[0]}`;
    const body = init.body ? JSON.parse(init.body as string) : undefined;
    calls.push({ key, body });
    if (!(key in all)) throw new Error(`unexpected request ${key}`);
    const reply = all[key];
    return new Response(JSON.stringify(typeof reply === "function" ? reply(body) : reply), { status: 200 });
  });
  return calls;
}
const open = (path: string) => render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);

test("a supplier starts at their orders and sees no other page in the menu", async () => {
  serve(SELLER, { "GET /supplier/orders": page(ORDER) });
  open("/");
  expect(await screen.findByRole("link", { name: "PO-000003" })).toBeVisible();
  expect(screen.getByText("Please confirm")).toBeVisible();
  const menu = within(screen.getByRole("navigation", { name: "Main" })).getAllByRole("link").map((a) => a.textContent);
  expect(menu).toEqual(["My orders", "Settings"]);
});

test("a supplier confirms a delivery date", async () => {
  let promised: string | null = null;
  const calls = serve(SELLER, {
    "GET /supplier/orders/3": () => ({ ...ORDER, promised_date: promised, items: [LINE] }),
    "POST /supplier/orders/3/confirm": (b: { promised_date: string }) => { promised = b.promised_date; return {}; },
  });
  open("/my-orders/3");
  await userEvent.click(await screen.findByRole("button", { name: "Confirm delivery date" }));
  expect(screen.getByLabelText("Goods will arrive on")).toHaveValue("2099-01-09");
  await userEvent.click(screen.getByRole("button", { name: "Confirm date" }));
  expect(await screen.findByRole("button", { name: "Change delivery date" })).toBeVisible();
  expect(calls.find((c) => c.key.endsWith("/confirm"))?.body).toEqual({ promised_date: "2099-01-09" });
});

test("a finished order cannot be confirmed", async () => {
  serve(SELLER, { "GET /supplier/orders/3": { ...ORDER, status: "received", items: [LINE] } });
  open("/my-orders/3");
  expect(await screen.findByText("Assam Tea")).toBeVisible();
  expect(screen.queryByRole("button", { name: /delivery date/ })).toBeNull();
});

test("a supplier's settings hold only the password", async () => {
  serve(SELLER, {});
  open("/settings");
  expect(await screen.findByLabelText("Current password")).toBeVisible();
  expect(screen.queryByRole("link", { name: "Business profile" })).toBeNull();
});

test("an owner chooses the supplier when adding its login", async () => {
  const calls = serve(OWNER, {
    "GET /users": page(OWNER, SELLER), "GET /roles": [{ id: 1, name: "Owner" }, { id: 5, name: "Viewer" }, { id: 6, name: "Supplier" }],
    "GET /suppliers": page({ id: 4, name: "Tea Estate" }), "POST /users": {},
  });
  open("/settings/users");
  expect(await screen.findByText("Supplier: Tea Estate")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Add user" }));
  await userEvent.type(screen.getByLabelText("Name"), "New Seller");
  await userEvent.type(screen.getByLabelText("Email"), "n@tea.example");
  await userEvent.type(screen.getByLabelText("First password"), "correct horse battery");
  expect(screen.queryByLabelText("Supplier")).toBeNull();
  await userEvent.selectOptions(screen.getByLabelText("Role"), "Supplier");
  expect(screen.getByRole("button", { name: "Add user" })).toBeDisabled();
  await userEvent.click(screen.getByLabelText("Supplier"));
  await userEvent.click(await screen.findByRole("option", { name: "Tea Estate" }));
  await userEvent.click(screen.getByRole("button", { name: "Add user" }));
  await waitFor(() => expect(calls.find((c) => c.key === "POST /users")?.body).toMatchObject({ role_id: 6, supplier_id: 4 }));
});
