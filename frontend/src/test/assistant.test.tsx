import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { expect, test, vi } from "vitest";
import { App } from "../App";

const NOTHING = { topic: null, how: null, path: null, scope: null, ignored: [], columns: [], rows: [], total: 0 };
const SALES = { ...NOTHING, status: "answered", topic: "sales", text: "Net revenue is ₹400 from 1 order.", how: "Before GST.", path: "/analysis", scope: "whole company, last 30 days", ignored: ["delhi"], total: 12,
  columns: [{ label: "Product", kind: "text" }, { label: "Net revenue", kind: "money" }, { label: "Share", kind: "percent" }, { label: "Last", kind: "date" }], rows: [["Assam Tea", 400, 0.25, null]] };
function start(reply: (question: string) => [number, unknown]) {
  const asked: string[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const key = `${init.method} ${url.replace("/api/v1", "")}`;
    if (key === "POST /assistant/ask") {
      const { question } = JSON.parse(init.body as string);
      asked.push(question);
      const [status, body] = reply(question);
      return new Response(JSON.stringify(body), { status });
    }
    const all: Record<string, unknown> = { "POST /auth/refresh": { access_token: "t" }, "GET /assistant/examples": ["Which products are not selling?"],
      "GET /auth/me": { id: 1, full_name: "Olive", role: { id: 1, name: "Owner" }, company: { id: 1, name: "Acme", timezone: "Asia/Kolkata", data_class: "actual" }, permissions: ["catalog:read"] } };
    if (!(key in all)) throw new Error(`unexpected request ${key}`);
    return new Response(JSON.stringify(all[key]), { status: 200 });
  });
  render(<MemoryRouter initialEntries={["/assistant"]}><App /></MemoryRouter>);
  return asked;
}

test("an answer shows what it covers, what was not used and its rows", async () => {
  const asked = start(() => [200, SALES]);
  await userEvent.type(await screen.findByLabelText("Your question"), " sales in delhi {Enter}");
  const reply = within(await screen.findByRole("article", { name: "sales in delhi" }));
  expect(asked).toEqual(["sales in delhi"]);
  expect(reply.getByText(/I did not use: "delhi"/)).toBeVisible();
  expect(reply.getByText("Covers: whole company, last 30 days")).toBeVisible();
  expect(reply.getAllByRole("cell").map((c) => c.textContent)).toEqual(["Assam Tea", "₹400.00", "25.0%", "Not known"]);
  expect(reply.getByText(/The first 1 of 12 are listed/)).toBeVisible();
  expect(reply.getByRole("link", { name: "Open the page" })).toHaveAttribute("href", "/analysis");
  expect(screen.getByLabelText("Your question")).toHaveValue("");
});

test("examples can be clicked, and a failed question is kept", async () => {
  let ok = true;
  const asked = start(() => (ok ? [200, { ...NOTHING, status: "not_understood", text: "I cannot answer that." }] : [503, { error: { code: "x", message: "The database is not reachable." } }]));
  await userEvent.click(await screen.findByRole("button", { name: "Which products are not selling?" }));
  expect(await screen.findByText("I cannot answer that.")).toBeVisible();
  expect(asked).toEqual(["Which products are not selling?"]);
  ok = false;
  await userEvent.type(screen.getByLabelText("Your question"), "profit");
  await userEvent.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("The database is not reachable.");
  expect(screen.getByLabelText("Your question")).toHaveValue("profit");
});
