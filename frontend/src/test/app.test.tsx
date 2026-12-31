import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { expect, test, vi } from "vitest";
import { App } from "../App";
import { api, setAccessToken } from "../lib/api";

const COMPANY = { id: 1, name: "Acme", gstin: null, phone: null, address: null, timezone: "Asia/Kolkata", currency: "INR", data_class: "actual" };
const ME = { id: 1, email: "o@acme.example", full_name: "Olive Owner", role: { id: 1, name: "Owner" }, is_active: true, last_login_at: null, company: COMPANY, permissions: ["catalog:read", "company:write", "users:manage", "audit:read"] };
const COUNTS = { warehouses: 3, products: 120000, categories: 7, suppliers: 10, retailers: 40, vehicles: 9, drivers: 12, sales_orders: 0 };

type Reply = [number, unknown];
/** Fake server: each route is a reply, or a function called per request. */
function serve(routes: Record<string, Reply | ((init: RequestInit) => Reply)>) {
  const calls: { key: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const key = `${init.method} ${url.replace("/api/v1", "").split("?")[0]}`;
    calls.push({ key, body: init.body ? JSON.parse(init.body as string) : undefined });
    const route = routes[key];
    if (!route) throw new Error(`unexpected request ${key}`);
    const [status, body] = typeof route === "function" ? route(init) : route;
    return new Response(status === 204 ? null : JSON.stringify(body), { status });
  });
  return calls;
}
const fail = (status: number, code: string, message: string, fields?: object): Reply => [status, { error: { code, message, fields } }];
const signedIn = { "POST /auth/refresh": [200, { access_token: "t" }] as Reply, "GET /auth/me": [200, ME] as Reply, "GET /overview": [200, { counts: COUNTS }] as Reply };
const open = (path: string) => render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);

test("a visitor signs in and returns to the page they asked for", async () => {
  let attempts = 0;
  serve({
    ...signedIn,
    "POST /auth/refresh": fail(401, "session_expired", "Please sign in again."),
    "POST /auth/login": () => (++attempts === 1 ? fail(401, "invalid_credentials", "Email or password is wrong.") : [200, { access_token: "t" }]),
  });
  open("/settings/password");
  await userEvent.type(await screen.findByLabelText("Email"), "o@acme.example");
  await userEvent.type(screen.getByLabelText("Password"), "secret");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Email or password is wrong.");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("button", { name: "Change password" })).toBeVisible();
});

test("overview shows the server's numbers", async () => {
  serve(signedIn);
  open("/");
  expect(await screen.findByText("1,20,000")).toBeVisible();
  expect(screen.queryByText(/Synthetic demo data/)).toBeNull();
});

test("synthetic companies are always labelled", async () => {
  serve({ ...signedIn, "GET /auth/me": [200, { ...ME, company: { ...COMPANY, data_class: "synthetic" } }] });
  open("/");
  expect(await screen.findByText(/Synthetic demo data/)).toBeVisible();
});

test("an error can be retried", async () => {
  let n = 0;
  serve({ ...signedIn, "GET /overview": () => (++n === 1 ? fail(503, "database_unavailable", "The database is not reachable.") : [200, { counts: COUNTS }]) });
  open("/");
  await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
  expect(await screen.findByText("Warehouses", { selector: "dt" })).toBeVisible();
});

test("a server that is down is not shown as signed out", async () => {
  vi.stubGlobal("fetch", async () => { throw new TypeError("failed"); });
  open("/");
  expect(await screen.findByRole("alert")).toHaveTextContent("Cannot reach the server");
  expect(screen.queryByLabelText("Password")).toBeNull();
});

test("tabs follow the user's permissions", async () => {
  serve({ ...signedIn, "GET /auth/me": [200, { ...ME, permissions: ["catalog:read"] }] });
  open("/settings/users");
  expect(await screen.findByLabelText("Company name")).toBeDisabled();
  expect(screen.queryByRole("link", { name: "Users" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
});

test("field errors from the server appear beside the field", async () => {
  const calls = serve({ ...signedIn, "PATCH /company": fail(422, "validation_error", "Some fields are not valid.", { gstin: "Not a valid GSTIN" }) });
  open("/settings/business");
  await userEvent.type(await screen.findByLabelText("GSTIN"), "123");
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("Not a valid GSTIN")).toBeVisible();
  expect(calls.at(-1)?.body).toMatchObject({ gstin: "123", phone: null });
});

test("simultaneous requests share one token refresh", async () => {
  let refreshes = 0;
  serve({
    "POST /auth/refresh": () => { refreshes++; return [200, { access_token: "new" }]; },
    "GET /x": (init) => ((init.headers as Record<string, string>).Authorization === "Bearer new" ? [200, "ok"] : fail(401, "not_authenticated", "")),
  });
  setAccessToken("old");
  expect(await Promise.all([api("GET", "/x"), api("GET", "/x"), api("GET", "/x")])).toEqual(["ok", "ok", "ok"]);
  expect(refreshes).toBe(1);
});

test("an ended session returns to sign-in", async () => {
  let refreshes = 0;
  serve({ ...signedIn, "POST /auth/refresh": () => (++refreshes === 1 ? [200, { access_token: "t" }] : fail(401, "session_expired", "")), "GET /overview": fail(401, "not_authenticated", "") });
  open("/");
  await waitFor(() => expect(screen.getByLabelText("Password")).toBeVisible());
});
