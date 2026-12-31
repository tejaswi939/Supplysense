import { type FormEvent, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { Cell, FormDialog, Picker, Search, Select, useOptions } from "../components/forms";
import { Badge, ErrorNote, Facts, Loading, PageHeader, Pager, statusName, Table, useSubmit, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { formatQty, formatTime } from "../lib/format";
import type { Product, Transfer, TransferRow } from "../lib/types";
import { useApi } from "../lib/useApi";
import { useList } from "../lib/useList";

const STATUSES: TransferRow["status"][] = ["draft", "in_transit", "received", "cancelled"];

export function Transfers() {
  const me = useMe();
  const list = useList<TransferRow>("/transfers", ["q", "status", "warehouse_id"]);
  const warehouses = useOptions("/warehouses?size=200");
  const time = (v: string | null) => <span className="whitespace-nowrap">{v ? formatTime(v, me.company.timezone) : "Not yet"}</span>;
  return (
    <>
      <PageHeader title="Transfers">{me.can("inventory:write") && <Link className="btn-primary" to="/transfers/new">New transfer</Link>}</PageHeader>
      <div className="mb-4 flex flex-wrap gap-3">
        <Search label="Search transfers" value={list.get("q")} onChange={(v) => list.set("q", v)} />
        <Select hideLabel label="Status" empty="All statuses" options={STATUSES.map((value) => ({ value, label: statusName(value) }))} value={list.get("status")} onChange={(e) => list.set("status", e.target.value)} />
        <Select hideLabel label="Warehouse" empty="All warehouses" options={warehouses} value={list.get("warehouse_id")} onChange={(e) => list.set("warehouse_id", e.target.value)} />
      </div>
      {list.error && <ErrorNote error={list.error} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading />}
      {list.data && !list.error && (
        <div className="card" aria-busy={list.loading}>
          <Table
            rows={list.data.items}
            empty="No transfers match."
            columns={[
              { head: "Transfer", cell: (t) => <Link className="font-medium whitespace-nowrap text-brand underline underline-offset-4" to={`/transfers/${t.id}`}>{t.number}</Link> },
              { head: "From", cell: (t) => t.from_name },
              { head: "To", cell: (t) => t.to_name },
              { head: "Status", cell: (t) => <Badge status={t.status} /> },
              { head: "Sent", cell: (t) => time(t.shipped_at) },
              { head: "Received", cell: (t) => time(t.received_at) },
              { head: "Lines", number: true, cell: (t) => t.lines },
            ]}
          />
          <Pager {...list.data} onPage={(p) => list.set("page", String(p))} />
        </div>
      )}
    </>
  );
}

export function TransferPage() {
  const { id } = useParams();
  const me = useMe();
  const toast = useToast();
  const { data, error, loading, reload } = useApi<Transfer>(`/transfers/${id}`);
  const { busy, error: failed, run } = useSubmit();
  const [asking, setAsking] = useState(false);
  if (error) return <ErrorNote error={error} onRetry={reload} />;
  if (loading || !data) return <Loading />;
  const step = (name: string, done: string) => run(async () => {
    await api("POST", `/transfers/${data.id}/${name}`);
    toast(done);
    setAsking(false);
    reload();
  });
  const s = data.status;
  const write = me.can("inventory:write");
  const time = (v: string | null) => (v ? formatTime(v, me.company.timezone) : "Not yet");
  return (
    <>
      <PageHeader title={`Transfer ${data.number}`}>
        {write && (
          <div className="flex flex-wrap gap-2">
            {s === "draft" && <Link className="btn-plain" to={`/transfers/${data.id}/edit`}>Edit</Link>}
            {s === "draft" && <button type="button" className="btn-primary" disabled={busy} onClick={() => step("ship", "Goods sent, stock taken out")}>Send goods</button>}
            {s === "in_transit" && <button type="button" className="btn-primary" disabled={busy} onClick={() => step("receive", "Goods received")}>Receive goods</button>}
            {(s === "draft" || s === "in_transit") && <button type="button" className="btn-plain text-danger" onClick={() => setAsking(true)}>Cancel transfer</button>}
          </div>
        )}
      </PageHeader>
      {failed && !asking && <div className="mb-4"><ErrorNote error={failed} onRetry={failed.code === "wrong_status" ? reload : undefined} /></div>}
      <Facts items={[["Status", <Badge status={s} />], ["Route", `${data.from_name} to ${data.to_name}`], ["Sent", time(data.shipped_at)], ["Received", time(data.received_at)]]} />
      {s === "in_transit" && <p className="mb-4 text-sm text-muted">Receive the full transfer. If something was lost or broken on the way, record it afterwards in Inventory.</p>}
      <div className="card">
        <Table
          rows={data.items}
          empty="No lines."
          columns={[
            { head: "Product", cell: (i) => <>{i.product_name}<div className="text-xs text-muted">{i.sku}</div></> },
            { head: "Batch", cell: (i) => i.batch_code ?? (s === "draft" ? "Chosen when sent, earliest expiry first" : "No batch") },
            { head: "Quantity", number: true, cell: (i) => formatQty(i.quantity) },
          ]}
        />
      </div>
      {asking && (
        <FormDialog title={`Cancel transfer ${data.number}?`} submit="Cancel transfer" danger busy={busy} error={failed} onClose={() => setAsking(false)} onSubmit={() => step("cancel", "Transfer cancelled")}>
          <p className="text-sm">{s === "in_transit" ? `The goods will be booked back into ${data.from_name}.` : "No stock is affected."} This cannot be undone.</p>
        </FormDialog>
      )}
    </>
  );
}

interface Line {
  key: number;
  product: Pick<Product, "id" | "name" | "sku"> | null;
  quantity: string;
}
let lineKey = 0;
const blank = (): Line => ({ key: ++lineKey, product: null, quantity: "" });

export function TransferForm() {
  const { id } = useParams();
  const { data, error, reload } = useApi<Transfer>(id ? `/transfers/${id}` : null);
  if (error) return <ErrorNote error={error} onRetry={reload} />;
  if (id && !data) return <Loading />;
  if (data && data.status !== "draft") return <ErrorNote error={{ message: "Only a draft can be edited." }} />;
  return <Editor transfer={data} />;
}

function Editor({ transfer }: { transfer?: Transfer }) {
  const go = useNavigate();
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const warehouses = useOptions("/warehouses?size=200&is_active=true");
  const [head, setHead] = useState({ from: transfer ? String(transfer.from_warehouse_id) : "", to: transfer ? String(transfer.to_warehouse_id) : "" });
  const [lines, setLines] = useState<Line[]>(() => transfer?.items.map((i) => ({ key: ++lineKey, product: { id: i.product_id, name: i.product_name, sku: i.sku }, quantity: String(Number(i.quantity)) })) ?? [blank()]);
  const change = (key: number, part: Partial<Line>) => setLines((all) => all.map((l) => (l.key === key ? { ...l, ...part } : l)));
  const used = lines.filter((l) => l.product);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const saved = await api<Transfer>(transfer ? "PUT" : "POST", transfer ? `/transfers/${transfer.id}` : "/transfers", {
        from_warehouse_id: Number(head.from), to_warehouse_id: Number(head.to), items: used.map((l) => ({ product_id: l.product!.id, quantity: l.quantity })),
      });
      toast(transfer ? "Transfer saved" : "Draft created");
      go(`/transfers/${saved.id}`);
    });
  };
  return (
    <form onSubmit={submit}>
      <PageHeader title={transfer ? `Edit transfer ${transfer.number}` : "New transfer"} />
      {error && <div className="mb-4"><ErrorNote error={error} /></div>}
      <div className="card mb-6 grid gap-4 p-5 md:grid-cols-2">
        <Select label="From" empty="Choose" required options={warehouses} error={fields.from_warehouse_id} value={head.from} onChange={(e) => setHead({ ...head, from: e.target.value })} />
        <Select label="To" empty="Choose" required options={warehouses} error={fields.to_warehouse_id} value={head.to} onChange={(e) => setHead({ ...head, to: e.target.value })} />
      </div>
      <fieldset className="card p-5">
        <legend className="sr-only">Products</legend>
        <div className="space-y-4">
          {lines.map((l, n) => (
            <div key={l.key} className="grid grid-cols-2 items-start gap-3 md:grid-cols-[1fr_9rem_5rem]">
              <div className="col-span-2 md:col-span-1">
                <Picker<Product> hideLabel={n > 0} label="Product" path="/products?is_active=true" value={l.product as Product | null} error={fields[`items.${used.indexOf(l)}.product_id`]} describe={(p) => `${p.sku}  ${p.name}`} onPick={(p) => change(l.key, { product: p })} />
              </div>
              <Cell first={n === 0} label="Quantity" required={!!l.product} value={l.quantity} error={fields[`items.${used.indexOf(l)}.quantity`]} onChange={(v) => change(l.key, { quantity: v })} />
              <button type="button" className={`text-sm text-danger underline underline-offset-4 ${n === 0 ? "md:mt-8" : "md:mt-2"}`} aria-label={`Remove line ${n + 1}`} onClick={() => setLines((all) => (all.length > 1 ? all.filter((x) => x.key !== l.key) : [blank()]))}>Remove</button>
            </div>
          ))}
        </div>
        <button type="button" className="btn-plain mt-4" onClick={() => setLines((all) => [...all, blank()])}>Add product</button>
      </fieldset>
      <div className="mt-6 flex flex-wrap gap-4">
        <button type="submit" className="btn-primary" disabled={busy || !used.length}>{busy ? "Saving" : transfer ? "Save transfer" : "Create draft"}</button>
        <Link className="btn-plain" to={transfer ? `/transfers/${transfer.id}` : "/transfers"}>Back</Link>
      </div>
    </form>
  );
}
