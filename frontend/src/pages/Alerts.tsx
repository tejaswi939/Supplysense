import { Link } from "react-router";
import { Select } from "../components/forms";
import { ErrorNote, Loading, PageHeader, Pager, Table, useSubmit, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { formatCount, formatTime } from "../lib/format";
import type { AlertCheck, AlertRow, AlertStatus } from "../lib/types";
import { useApi } from "../lib/useApi";
import { useList } from "../lib/useList";

const KINDS: Record<string, string> = {
  stockout: "Running out of stock", demand_spike: "Demand jumped", demand_drop: "Demand fell", dead_stock: "Not selling", overstock: "Too much stock", expiry: "Expiring",
  supplier_delay: "Late supplier", space: "Warehouse space", movement: "Unusual stock change", delivery_delay: "Late delivery", overload: "Overloaded vehicle",
};
const SEVERITY = { critical: ["Critical", "bg-danger text-white"], warning: ["Warning", "bg-amber-50 text-amber-950"], info: ["Note", "bg-canvas text-ink"] } as const;
const CHECKS: Record<string, string> = { stockout: "Running out of stock", demand: "Unusual demand" };
const options = (o: Record<string, string>) => Object.entries(o).map(([value, label]) => ({ value, label }));

export function Alerts() {
  const me = useMe();
  const toast = useToast();
  const status = useApi<AlertStatus>("/alerts/status");
  const { data, error, loading, reload, get, set } = useList<AlertRow>("/alerts", ["q", "severity", "alert_type", "status"], {}, { status: "open" });
  const { busy, error: failed, run } = useSubmit();
  const write = me.can("alerts:write");
  const refresh = () => (reload(), status.reload());
  const check = () => run(async () => {
    const r = await api<AlertCheck>("POST", "/alerts/check");
    const left = Object.entries(r.skipped).map(([k, why]) => `${CHECKS[k] ?? k} was not checked: ${why}`);
    toast([`${formatCount(r.new)} new, ${formatCount(r.resolved)} gone.`, ...left].join(" "));
    refresh();
  });
  const change = (a: AlertRow) => run(async () => {
    await api("PATCH", `/alerts/${a.id}`, { status: a.status === "open" ? "acknowledged" : "open" });
    refresh();
  });
  const s = status.data;
  return (
    <>
      <PageHeader title="Risks and alerts">
        {write && <button type="button" className="btn-primary" disabled={busy} onClick={check}>{busy ? "Checking" : "Check now"}</button>}
      </PageHeader>
      {s && (
        <p className="mb-4 text-sm text-muted">
          {s.checked_at ? `Last checked ${formatTime(s.checked_at, me.company.timezone)}. Open: ${formatCount(s.open.critical)} critical, ${formatCount(s.open.warning)} ${s.open.warning === 1 ? "warning" : "warnings"}.` : "Not checked yet."}
          {s.every_minutes > 0 && ` Checked automatically every ${s.every_minutes === 60 ? "hour" : `${formatCount(s.every_minutes)} minutes`}.`}
        </p>
      )}
      <div className="mb-4 flex flex-wrap gap-3">
        <input type="search" aria-label="Search" placeholder="Search" className="input w-auto" value={get("q")} onChange={(e) => set("q", e.target.value)} />
        <Select hideLabel label="Severity" empty="All severities" options={options({ critical: "Critical", warning: "Warning", info: "Note" })} value={get("severity")} onChange={(e) => set("severity", e.target.value)} />
        <Select hideLabel label="Kind of risk" empty="All risks" options={options(KINDS)} value={get("alert_type")} onChange={(e) => set("alert_type", e.target.value)} />
        <Select hideLabel label="Status" options={options({ open: "Open", acknowledged: "Noted", resolved: "Gone" })} value={get("status")} onChange={(e) => set("status", e.target.value)} />
      </div>
      {(error ?? failed) && <div className="mb-4"><ErrorNote error={(error ?? failed)!} onRetry={error ? reload : undefined} /></div>}
      {loading && !data && <Loading />}
      {data && !error && (
        <div className="card">
          <Table
            rows={data.items}
            empty={s && !s.checked_at ? "Nothing has been checked yet. Choose Check now." : "No alerts here."}
            columns={[
              { head: "Severity", cell: (a) => <span className={`rounded px-2 py-0.5 text-xs font-medium whitespace-nowrap ${SEVERITY[a.severity][1]}`}>{SEVERITY[a.severity][0]}</span> },
              { head: "Risk", cell: (a) => <>
                  {typeof a.details?.path === "string" ? <Link className="font-medium text-brand underline underline-offset-4" to={a.details.path}>{a.title}</Link> : <span className="font-medium">{a.title}</span>}
                  <div className="mt-1 text-muted">{a.recommended_action}</div>
                </> },
              { head: "Kind", cell: (a) => KINDS[a.alert_type] ?? a.alert_type },
              { head: "Found", cell: (a) => <span className="whitespace-nowrap">{formatTime(a.created_at, me.company.timezone)}</span> },
              ...(write && get("status") !== "resolved" ? [{ head: "Action", cell: (a: AlertRow) => <button type="button" className="font-medium whitespace-nowrap text-brand underline underline-offset-4" disabled={busy} aria-label={`${a.status === "open" ? "Mark as noted" : "Reopen"}: ${a.title}`} onClick={() => change(a)}>{a.status === "open" ? "Mark as noted" : "Reopen"}</button> }] : []),
            ]}
          />
          <Pager page={data.page} size={data.size} total={data.total} onPage={(p) => set("page", String(p))} />
        </div>
      )}
    </>
  );
}
