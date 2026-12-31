import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeAll, expect, test, vi } from "vitest";
import { App } from "../App";

beforeAll(async () => void (await import("../pages/Forecast")), 30_000); // the chart library is slow to load the first time

const COMPANY = { id: 1, name: "Acme", timezone: "Asia/Kolkata", currency: "INR", data_class: "actual" };
const mean = { rmse: 1.2, wape: 0.63, bias: -0.13 };
const band = { pinball: 0.2, below_p10: 0.05, within_p90: 0.72 };
const RUN = {
  id: 5, grain: "day", status: "done", message: null, trained_until: "2026-01-31", horizon: 2, created_at: "2026-02-01T05:00:00Z", finished_at: "2026-02-01T05:01:00Z",
  metrics: { events: [], mean: [{ method: "lightgbm", choice: mean, check: mean }, { method: "tsb", choice: mean, check: { ...mean, bias: 0 } }], band: [{ method: "recent_range", choice: band, check: band }], history_from: "2025-01-01", periods: 396, tests: [{ date_from: "2026-01-02", date_to: "2026-01-29" }, { date_from: "2026-01-30", date_to: "2026-01-31" }], series: 1, too_new: 3, seconds: 9 },
};
const ROW = { warehouse_id: 1, warehouse_name: "Hub", product_id: 7, sku: "TEA", product_name: "Assam Tea", unit: "case", expected: 41.2, before: 38, pattern: "lumpy", trend: "falling", trend_per_week: -0.031 };
const SERIES = { history: [{ start: "2026-01-30", ordered: 20, short: 4 }, { start: "2026-01-31", ordered: 18, short: 0 }], forecast: [{ start: "2026-02-01", mean: 21, p10: null, p50: null, p90: null }, { start: "2026-02-02", mean: 20.2, p10: null, p50: null, p90: null }] };
const page = (...items: object[]) => ({ items, total: items.length, page: 1, size: 25 });

function start(summary: () => object, permissions = ["catalog:read", "forecasts:read", "forecasts:write"], post: [number, object] = [202, RUN]) {
  const calls: string[] = [];
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const path = url.replace("/api/v1", "");
    calls.push(`${init.method} ${path}`);
    const answers: Record<string, () => [number, unknown]> = {
      "/auth/refresh": () => [200, { access_token: "t" }],
      "/auth/me": () => [200, { id: 1, full_name: "Olive", role: { id: 1, name: "Owner" }, company: COMPANY, permissions }],
      "/categories": () => [200, page()],
      "/warehouses": () => [200, page({ id: 1, name: "Hub" })],
      "/forecasts/summary": () => [200, summary()],
      "/forecasts/series": () => [200, SERIES],
      "/forecasts/runs": () => post,
      "/forecasts": () => [200, page(ROW)],
    };
    const [status, body] = answers[path.split("?")[0]!]!();
    return new Response(JSON.stringify(body), { status });
  });
  render(<MemoryRouter initialEntries={["/forecast"]}><App /></MemoryRouter>);
  return calls;
}
const state = (more: object = {}) => ({ latest: RUN, newest: RUN, plans_changed: false, periods: 396, periods_needed: 112, ...more });

test("accuracy is told as measured, also when it is poor", async () => {
  start(() => state());
  const text = (await screen.findByText(/missed by/)).textContent!.replace(/\s+/g, " ");
  expect(text).toContain("missed by 63% of demand on average. Its total was 13% too low.");
  expect(text).toContain("at or below P90 in 72% of cases; the target is 90%");
  expect(screen.getByText("3 products in a warehouse are too new to forecast.")).toBeVisible();
  expect(screen.getByText(/based on old sales/)).toBeVisible();
  expect(await screen.findByText(/could not be supplied/)).toHaveTextContent("41 units. Ordered in the 2 days before: 38, of which 4 could not be supplied");
});

test("choosing a product shows that product in its warehouse", async () => {
  const calls = start(() => state());
  await userEvent.click(await screen.findByRole("button", { name: "Assam Tea" }));
  expect(await screen.findByText("Assam Tea, Hub: units ordered by day")).toBeVisible();
  await vi.waitFor(() => expect(calls).toContain("GET /forecasts/series?grain=day&warehouse_id=1&product_id=7"));
});

test("a run is followed until it is done", async () => {
  const none = { latest: null, newest: null };
  const replies = [none, { latest: null, newest: { ...RUN, status: "running", metrics: null } }, {}];
  const calls = start(() => state(replies.length > 1 ? replies.shift() : replies[0]));
  await userEvent.click(await screen.findByRole("button", { name: "Create forecast" }));
  expect(await screen.findByText(/You can leave this page/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Create forecast" })).toBeDisabled();
  expect(await screen.findByText("How accurate is it?", {}, { timeout: 4000 })).toBeVisible();
  expect(calls).toContain("POST /forecasts/runs");
});

test("too little history and a failed run are explained", async () => {
  start(() => ({ latest: null, newest: { ...RUN, status: "failed", message: "No luck.", metrics: null }, plans_changed: false, periods: 30, periods_needed: 112 }));
  expect(await screen.findByText(/needs 112 complete days of sales.*There are 30/)).toBeVisible();
  expect(screen.getByRole("alert")).toHaveTextContent("The last attempt failed. No luck.");
  expect(screen.getByRole("button", { name: "Create forecast" })).toBeDisabled();
});

test("readers cannot start a run", async () => {
  start(() => state(), ["catalog:read", "forecasts:read"]);
  await screen.findByText("How accurate is it?");
  expect(screen.queryByRole("button", { name: "Update forecast" })).toBeNull();
});

test("trend, sales pattern and planned events are shown", async () => {
  const events = [{ id: 1, name: "Diwali", starts: "2026-02-01", ends: "2026-02-02", change: 0.3 }];
  const run = { ...RUN, metrics: { ...RUN.metrics, events } };
  start(() => state({ latest: run, newest: run, plans_changed: true }));
  expect(await screen.findByText("Falling, 3.1% a week")).toBeVisible();
  expect(screen.getByText("Rare and uneven")).toBeVisible();
  expect(screen.getByText(/Includes what you entered for Diwali \(\+30%/)).toBeVisible();
  expect(screen.getByText(/have changed since this forecast was made/)).toBeVisible();
});
