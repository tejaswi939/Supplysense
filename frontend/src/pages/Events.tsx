import { useState } from "react";
import { Link } from "react-router";
import { Bar, BarChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { FormDialog, Picker, Select, useOptions } from "../components/forms";
import { ErrorNote, Field, Loading, PageHeader, Table, useSubmit, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { formatDate, formatQty, todayIn } from "../lib/format";
import type { DemandEvent, Festival, Seasons } from "../lib/types";
import { useApi } from "../lib/useApi";

const KINDS = { festival: "Festival", promotion: "Promotion" };
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const signed = (v: number) => `${v > 0 ? "+" : ""}${Math.round(v * 100)}%`;
type Draft = Partial<DemandEvent> & { product?: Found | null };
type Found = { id: number; name: string; sku: string };

export default function Events() {
  const me = useMe();
  const today = todayIn(me.company.timezone);
  const write = me.can("forecasts:write");
  const list = useApi<DemandEvent[]>("/events");
  const known = useApi<Festival[]>("/events/festivals");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [removing, setRemoving] = useState<DemandEvent | null>(null);
  const toast = useToast();
  const remove = useSubmit();
  const reload = () => {
    list.reload();
    known.reload();
  };
  const rows = list.data ?? [];
  const ahead = rows.filter((e) => e.ends >= today).reverse();
  const past = rows.filter((e) => e.ends < today);
  const actions = (e: DemandEvent) => write && (
    <span className="flex gap-3 whitespace-nowrap">
      <button type="button" className="text-brand underline underline-offset-4" aria-label={`Change ${e.name}`} onClick={() => setDraft({ ...e, product: e.product_id ? { id: e.product_id, name: e.scope, sku: "" } : null })}>Change</button>
      <button type="button" className="text-brand underline underline-offset-4" aria-label={`Delete ${e.name}`} onClick={() => setRemoving(e)}>Delete</button>
    </span>
  );
  const what = { head: "Event", cell: (e: DemandEvent) => <>{e.name}<div className="text-xs text-muted">{KINDS[e.kind]}, {e.scope}</div></> };
  const when = { head: "Dates", cell: (e: DemandEvent) => <span className="whitespace-nowrap">{formatDate(e.starts)} to {formatDate(e.ends)}</span> };
  return (
    <>
      <PageHeader title="Festivals and promotions">
        <div className="flex flex-wrap items-center gap-3">
          <Link className="btn-plain" to="/forecast">Back to the forecast</Link>
          {write && <button type="button" className="btn-primary" onClick={() => setDraft({ kind: "promotion" })}>Add event</button>}
        </div>
      </PageHeader>
      {list.error && <ErrorNote error={list.error} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading />}
      {list.data && (
        <>
          <h2 className="mb-3 text-base font-semibold">Coming up</h2>
          <div className="card mb-3">
            <Table rows={ahead} empty="Nothing planned." columns={[what, when,
              { head: "Expected change", number: true, cell: (e) => (e.expected_change === null ? "Not entered" : signed(e.expected_change)) }, { head: "Actions", cell: actions }]} />
          </div>
          <p className="mb-8 max-w-3xl text-sm text-muted">The next forecast is changed by the percentage you enter. Without one, the event has no effect on it.</p>
          <h2 className="mb-3 text-base font-semibold">What earlier events did</h2>
          <div className="card mb-3">
            <Table rows={past} empty="Add a past festival or promotion to see how demand changed." columns={[what, when,
              { head: "Ordered", number: true, cell: (e) => (e.effect ? formatQty(e.effect.units) : "Not known") },
              { head: "Ordinary days", number: true, cell: (e) => (e.effect ? formatQty(e.effect.usual_units) : "Not known") },
              { head: "Demand", number: true, cell: (e) => (e.effect ? <strong>{signed(e.effect.change)}</strong> : "Not known") },
              { head: "Value of sales", number: true, cell: (e) => (e.effect ? signed(e.effect.sales_change) : "Not known") },
              { head: "Actions", cell: (e) => <>{e.effect && e.effect.shared.length > 0 && <div className="mb-1 text-xs text-amber-950">At the same time as {e.effect.shared.join(", ")}</div>}{actions(e)}</> }]} />
          </div>
          <p className="mb-8 max-w-3xl text-sm text-muted">
            Compared with the same weekdays up to 28 days before and after, leaving out other events you entered. Something else may have changed demand on those days too, so treat one event as a hint, not as proof.
          </p>
        </>
      )}
      {write && known.data && known.data.length > 0 && (
        <details className="card mb-8 p-5 text-sm" open={!rows.length}>
          <summary className="cursor-pointer font-medium">Festival dates you can add</summary>
          <p className="mt-2 max-w-3xl text-muted">For the states of your warehouses. Festivals that follow the moon can shift by a day. The dates start when shops usually begin to stock up; change them if yours differ.</p>
          <ul className="mt-3 flex flex-wrap gap-2">
            {known.data.map((f) => (
              <li key={f.name + f.day}><button type="button" className="btn-plain" onClick={() => setDraft({ kind: "festival", ...f })}>{f.name}, {formatDate(f.day)}</button></li>
            ))}
          </ul>
        </details>
      )}
      <Season />
      {draft && <EventForm draft={draft} past={past} onClose={() => setDraft(null)} onSaved={() => { setDraft(null); toast("Event saved"); reload(); }} />}
      {removing && (
        <FormDialog title={`Delete ${removing.name}?`} submit="Delete" danger busy={remove.busy} error={remove.error} onClose={() => setRemoving(null)}
          onSubmit={() => remove.run(async () => { await api("DELETE", `/events/${removing.id}`); setRemoving(null); toast("Event deleted"); reload(); })}>
          <p className="text-sm">The next forecast no longer includes it. Your orders stay as they are.</p>
        </FormDialog>
      )}
    </>
  );
}

function EventForm({ draft, past, onClose, onSaved }: { draft: Draft; past: DemandEvent[]; onClose: () => void; onSaved: () => void }) {
  const [v, setV] = useState({
    kind: draft.kind ?? "promotion", name: draft.name ?? "", starts: draft.starts ?? "", ends: draft.ends ?? "", category_id: String(draft.category_id ?? ""),
    change: draft.expected_change == null ? "" : String(+(draft.expected_change * 100).toFixed(2)),
  });
  const [product, setProduct] = useState<Found | null>(draft.product ?? null);
  const categories = useOptions("/categories?size=200");
  const { busy, error, fields, run } = useSubmit();
  const set = (k: keyof typeof v) => (e: { target: { value: string } }) => setV({ ...v, [k]: e.target.value });
  const before = past.find((e) => e.name.toLowerCase() === v.name.trim().toLowerCase() && e.effect && e.id !== draft.id);
  const save = () => run(async () => {
    const body = { kind: v.kind, name: v.name, starts: v.starts, ends: v.ends, category_id: product ? null : Number(v.category_id) || null, product_id: product?.id ?? null, expected_change: v.change.trim() ? Number(v.change) / 100 : null };
    await (draft.id ? api("PUT", `/events/${draft.id}`, body) : api("POST", "/events", body));
    onSaved();
  });
  return (
    <FormDialog title={draft.id ? "Change event" : "Add event"} submit="Save" busy={busy} error={error} shown={["name", "starts", "ends", "category_id", "product_id", "expected_change"]} onClose={onClose} onSubmit={save}>
      <Select label="Kind" options={Object.entries(KINDS).map(([value, label]) => ({ value, label }))} value={v.kind} onChange={(e) => setV({ ...v, kind: e.target.value as "festival" })} />
      <Field label="Name" required maxLength={200} value={v.name} onChange={set("name")} error={fields.name} />
      <div className="grid grid-cols-2 gap-4">
        <Field label="First day" type="date" required value={v.starts} onChange={set("starts")} error={fields.starts} />
        <Field label="Last day" type="date" required min={v.starts} value={v.ends} onChange={set("ends")} error={fields.ends} />
      </div>
      {!product && <Select label="Category" empty="All products" options={categories} value={v.category_id} onChange={set("category_id")} error={fields.category_id} />}
      {!v.category_id && <Picker<Found> label="Only one product (optional)" path="/products?is_active=true" value={product} onPick={setProduct} describe={(p) => (p.sku ? `${p.name} (${p.sku})` : p.name)} error={fields.product_id} />}
      <Field label="Expected change in demand, %" type="number" step="any" min={-100} max={1000} placeholder="30 means 30% more" value={v.change} onChange={set("change")} error={fields.expected_change}
        hint={before ? `Last time (${formatDate(before.starts)}): ${signed(before.effect!.change)}.` : "Leave it empty if you do not know. Only future events change the forecast."} />
    </FormDialog>
  );
}

function Season() {
  const [category, setCategory] = useState("");
  const categories = useOptions("/categories?size=200");
  const { data, error, reload } = useApi<Seasons>(`/events/seasons${category ? `?category_id=${category}` : ""}`);
  const month = (d: string) => new Date(`${d}T00:00:00Z`).toLocaleDateString("en-IN", { month: "short", year: "2-digit", timeZone: "UTC" });
  return (
    <section aria-label="Seasons" className="card p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-base font-semibold">When is demand high?</h2>
        <Select hideLabel label="Category of the seasons" empty="All categories" options={categories} value={category} onChange={(e) => setCategory(e.target.value)} />
      </div>
      {error && <ErrorNote error={error} onRetry={reload} />}
      {data && !data.date_from && <p className="text-sm text-muted">This needs at least four weeks of sales.</p>}
      {data?.date_from && (
        <>
          <div className="grid gap-6 lg:grid-cols-2">
            <Index title="By weekday" rows={data.weekdays.map((w) => ({ label: DAYS[w.key]!, index: w.index }))} />
            {data.months.length > 0 && <Index title="By month" rows={data.months.map((m) => ({ label: month(m.start), index: m.index }))} />}
          </div>
          <p className="mt-4 max-w-3xl text-sm text-muted">
            Units ordered per day from {formatDate(data.date_from)} to {formatDate(data.date_to!)}, compared with an average day. With one year of sales, a busy month can also be growth or a festival.
          </p>
        </>
      )}
    </section>
  );
}

function Index({ title, rows }: { title: string; rows: { label: string; index: number }[] }) {
  const text = { fill: "#5b6865", fontSize: 12 };
  const points = rows.map((r) => ({ label: r.label, value: +((r.index - 1) * 100).toFixed(1) }));
  return (
    <figure>
      <figcaption className="mb-2 text-sm font-medium">{title}, above or below average</figcaption>
      <ResponsiveContainer width="100%" height={220}>
        <BarChart data={points} margin={{ left: 0, right: 8 }}>
          <CartesianGrid stroke="#dde3e1" vertical={false} />
          <XAxis dataKey="label" tick={text} tickLine={false} axisLine={false} />
          <YAxis tick={text} tickLine={false} axisLine={false} tickFormatter={(v: number) => `${v}%`} width={48} />
          <Tooltip formatter={(v) => [`${Number(v) > 0 ? "+" : ""}${v}%`, "Against average"]} isAnimationActive={false} cursor={{ fill: "#e4f0ed" }} />
          <ReferenceLine y={0} stroke="#5b6865" />
          <Bar dataKey="value" fill="#12594c" maxBarSize={24} radius={[4, 4, 0, 0]} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </figure>
  );
}
