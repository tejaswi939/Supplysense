import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { ErrorNote, PageHeader, Pill, Table, useSubmit } from "../components/ui";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { formatCount, formatDate, formatMoney, formatQty } from "../lib/format";
import type { AssistantAnswer } from "../lib/types";
import { useApi } from "../lib/useApi";

type Asked = { id: number; question: string; answer: AssistantAnswer };
type Cell = string | number | null;
const show = (kind: AssistantAnswer["columns"][number]["kind"], v: Cell) =>
  v === null ? "Not known" : kind === "money" ? formatMoney(v) : kind === "qty" ? formatQty(v) : kind === "percent" ? `${(Number(v) * 100).toFixed(1)}%` : kind === "date" ? formatDate(String(v)) : v;
/** Shown first, to those who may see the answer. All of them are questions that the word patterns of the server know. "send" is the wording it understands fully. */
const SUGGESTED: { ask: string; send?: string; needs: string[] }[] = [
  { ask: "Which products may run out of stock next week?", needs: ["inventory:read", "forecasts:read"] },
  { ask: "Which items are overstocked?", needs: ["inventory:read", "analytics:read"] },
  { ask: "Top-selling SKUs last 30 days", send: "Top selling SKUs last 30 days", needs: ["sales:read"] },
];
const CHIPS = 6;

export function Assistant() {
  const me = useMe();
  const examples = useApi<string[]>("/assistant/examples");
  const [question, setQuestion] = useState("");
  const [asked, setAsked] = useState<Asked[]>([]);
  const { busy, error, fields, run } = useSubmit();
  const ask = (q: string) => run(async () => {
    const answer = await api<AssistantAnswer>("POST", "/assistant/ask", { question: q });
    setAsked((old) => [{ id: (old[0]?.id ?? 0) + 1, question: q, answer }, ...old]);
    setQuestion("");
  });
  const all = [...new Set([...SUGGESTED.filter((s) => s.needs.every(me.can)).map((s) => s.ask), ...(examples.data ?? [])])];
  const more = all.slice(CHIPS);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (question.trim().length > 1) void ask(question.trim());
  };
  return (
    <>
      <PageHeader title="Ask a question" />
      <form onSubmit={submit} className="mb-3 flex gap-3">
        <input aria-label="Your question" className="input grow" maxLength={300} placeholder="Which products may run out of stock next week?" value={question} onChange={(e) => setQuestion(e.target.value)} />
        <button type="submit" className="btn-primary" disabled={busy || question.trim().length < 2}>{busy ? "Looking" : "Ask"}</button>
      </form>
      {all.length > 0 && (
        <div role="group" aria-label="Suggested questions" className="mb-4 flex flex-wrap gap-2">
          {all.slice(0, CHIPS).map((q) => (
            <button key={q} type="button" className="rounded-full border border-brand/25 bg-brand-soft px-3 py-1 text-left text-sm text-brand-dark hover:border-brand disabled:opacity-60" disabled={busy} onClick={() => ask(SUGGESTED.find((s) => s.ask === q)?.send ?? q)}>{q}</button>
          ))}
        </div>
      )}
      <p className="mb-6 max-w-3xl text-sm text-muted">Answers are calculated from your data with the same rules as the pages. It knows fixed kinds of questions in English, not free conversation, and nothing is sent to another service.</p>
      {error && <div className="mb-6"><ErrorNote error={{ message: fields.question ?? error.message }} /></div>}
      <div aria-live="polite" className="space-y-6">
        {asked.map((a) => <Reply key={a.id} {...a} />)}
      </div>
      {examples.error && <ErrorNote error={examples.error} onRetry={examples.reload} />}
      {examples.data && (
        <section className={asked.length ? "mt-8" : ""}>
          {more.length > 0 && <h2 className="mb-3 font-semibold">You can ask</h2>}
          <div className="flex flex-wrap gap-2">
            {more.map((q) => <button key={q} type="button" className="btn-plain text-left" disabled={busy} onClick={() => ask(q)}>{q}</button>)}
          </div>
          <p className="mt-3 max-w-3xl text-sm text-muted">Add the name of a product, category, warehouse, retailer or supplier, or a period such as "last month" or "next 14 days".</p>
        </section>
      )}
    </>
  );
}

const URGENT_DAYS = 2;
function Reply({ question, answer: a }: Asked) {
  const me = useMe();
  const at = (label: string) => a.columns.findIndex((c) => c.label === label);
  const [days, coming, product, warehouse] = [at("Lasts, days"), at("On order"), at("Product"), at("Warehouse")];
  const urgent = (r: { cells: Cell[] }) => days >= 0 && coming >= 0 && r.cells[days] !== null && Number(r.cells[days]) < URGENT_DAYS && Number(r.cells[coming]) === 0;
  const rows = a.rows.map((cells, id) => ({ id, cells }));
  const buy = me.can("purchasing:write") && product >= 0 && warehouse >= 0 && rows.some(urgent);
  return (
    <article aria-label={question} className="card">
      <div className="p-5">
        <h2 className="text-sm text-muted">{question}</h2>
        <p className="mt-1 max-w-3xl font-medium">{a.text}</p>
        {a.ignored.length > 0 && <p className="mt-3 rounded-md bg-amber-50 px-4 py-3 text-sm text-amber-950">I did not use: {a.ignored.map((w) => `"${w}"`).join(", ")}. The answer may be about more than you asked.</p>}
        {a.scope && <p className="mt-3 text-sm text-muted">Covers: {a.scope}</p>}
      </div>
      {a.rows.length > 0 && (
        <Table
          rows={rows}
          empty=""
          columns={[
            ...a.columns.map((c, i) => ({
              head: c.label, number: c.kind !== "text" && c.kind !== "date",
              cell: (r: { cells: Cell[] }) => {
                const text = show(c.kind, r.cells[i] ?? null);
                return i === days && urgent(r) ? <Pill tone="red"><span className="sr-only">Urgent: </span>{text}</Pill> : text;
              },
            })),
            ...(buy ? [{
              head: "Action",
              cell: (r: { cells: Cell[] }) => urgent(r) && (
                <Link className="inline-block rounded-md border border-line bg-white px-2 py-0.5 text-xs font-medium whitespace-nowrap hover:bg-canvas" aria-label={`Create PO for ${r.cells[product]} in ${r.cells[warehouse]}`}
                  to={`/purchase-orders/new?${new URLSearchParams({ product: String(r.cells[product]), warehouse: String(r.cells[warehouse]) })}`}>Create PO</Link>
              ),
            }] : []),
          ]}
        />
      )}
      {a.how && (
        <p className="border-t border-line px-5 py-3 text-sm text-muted">
          {a.total > a.rows.length && `The first ${formatCount(a.rows.length)} of ${formatCount(a.total)} are listed. `}{a.how}{" "}
          {a.path && <Link className="text-brand underline underline-offset-4" to={a.path}>Open the page</Link>}
        </p>
      )}
    </article>
  );
}
