import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeAll, expect, test, vi } from "vitest";
import { App } from "../App";

beforeAll(async () => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
  await import("../pages/Events");
}, 30_000);

const effect = { units: 140, usual_units: 70, change: 1, sales_change: 0.6, days_compared: 50, shared: ["Navratri offer"] };
const PAST = { id: 1, kind: "festival", name: "Diwali", starts: "2025-10-06", ends: "2025-10-20", category_id: null, product_id: null, scope: "All products", expected_change: null, effect };
const AHEAD = { ...PAST, id: 2, name: "Summer offer", kind: "promotion", starts: "2099-04-01", ends: "2099-04-10", category_id: 3, scope: "Beverages", expected_change: -0.1, effect: null };
const page = (...items: object[]) => ({ items, total: items.length, page: 1, size: 25 });

function start(permissions = ["catalog:read", "forecasts:read", "forecasts:write"]) {
  const calls: { key: string; body: any }[] = [];
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const key = `${init.method} ${url.replace("/api/v1", "").split("?")[0]}`;
    calls.push({ key, body: init.body ? JSON.parse(init.body as string) : undefined });
    const answers: Record<string, unknown> = {
      "POST /auth/refresh": { access_token: "t" },
      "GET /auth/me": { id: 1, full_name: "Olive", role: { id: 1, name: "Owner" }, company: { id: 1, name: "Acme", timezone: "Asia/Kolkata", currency: "INR", data_class: "actual" }, permissions },
      "GET /categories": page({ id: 3, name: "Beverages" }),
      "GET /products": page(),
      "GET /events": [AHEAD, PAST],
      "GET /events/festivals": [{ name: "Diwali", day: "2099-11-08", starts: "2099-10-25", ends: "2099-11-08" }],
      "GET /events/seasons": { date_from: null, date_to: null, weekdays: [], months: [] },
      "POST /events": AHEAD,
      "DELETE /events/2": null,
    };
    if (!(key in answers)) throw new Error(`unexpected request ${key}`);
    return new Response(key.startsWith("DELETE") ? null : JSON.stringify(answers[key]), { status: key.startsWith("DELETE") ? 204 : 200 });
  });
  render(<MemoryRouter initialEntries={["/forecast/events"]}><App /></MemoryRouter>);
  return (key: string) => calls.filter((c) => c.key === key).map((c) => c.body);
}

test("the last effect helps to enter the next festival", async () => {
  const sent = start();
  expect(await screen.findByText("+100%")).toBeVisible();
  expect(screen.getByText("-10%")).toBeVisible();
  expect(screen.getByText("At the same time as Navratri offer")).toBeVisible();
  await userEvent.click(screen.getByText("Festival dates you can add"));
  await userEvent.click(await screen.findByRole("button", { name: /^Diwali, 8 Nov/ }));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(/^Last time .*: \+100%\.$/)).toBeVisible();
  await userEvent.type(dialog.getByLabelText("Expected change in demand, %"), "80");
  await userEvent.click(dialog.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("Event saved")).toBeVisible();
  expect(sent("POST /events")).toEqual([{ kind: "festival", name: "Diwali", starts: "2099-10-25", ends: "2099-11-08", category_id: null, product_id: null, expected_change: 0.8 }]);
});

test("deleting asks first", async () => {
  const sent = start();
  await userEvent.click(await screen.findByRole("button", { name: "Delete Summer offer" }));
  expect(sent("DELETE /events/2")).toHaveLength(0);
  await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
  expect(await screen.findByText("Event deleted")).toBeVisible();
});

test("readers cannot change anything", async () => {
  start(["catalog:read", "forecasts:read"]);
  expect(await screen.findByText("Summer offer")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Add event" })).toBeNull();
  expect(screen.queryByText("Festival dates you can add")).toBeNull();
});
