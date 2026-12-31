import { useState } from "react";
import { Select } from "../components/forms";
import { ErrorNote, Loading, PageHeader, Table, useSubmit, useToast } from "../components/ui";
import { api } from "../lib/api";
import { formatCount } from "../lib/format";
import type { ImportKind, ImportResult } from "../lib/types";
import { useApi } from "../lib/useApi";

export function Import() {
  const { data, error, reload } = useApi<ImportKind[]>("/imports");
  const [chosen, setChosen] = useState("");
  const kind = data?.find((k) => k.kind === chosen) ?? data?.[0];
  return (
    <>
      <PageHeader title="Import data" />
      {error && <ErrorNote error={error} onRetry={reload} />}
      {!data && !error && <Loading />}
      {data && !kind && <p className="text-sm text-muted">Your role cannot import data.</p>}
      {data && kind && (
        <>
          <div className="mb-6 max-w-xs">
            <Select label="What to import" options={data.map((k) => ({ value: k.kind, label: k.label }))} value={kind.kind} onChange={(e) => setChosen(e.target.value)} />
          </div>
          <Upload key={kind.kind} kind={kind} />
        </>
      )}
    </>
  );
}

function template(kind: ImportKind) {
  const url = URL.createObjectURL(new Blob([kind.columns.map((c) => c.name).join(",") + "\r\n"], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = `${kind.kind}-template.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

function Upload({ kind }: { kind: ImportKind }) {
  const toast = useToast();
  const { busy, error, run } = useSubmit();
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const send = (dryRun: boolean) =>
    run(async () => {
      if (!file) return;
      const body = new FormData();
      body.append("file", file);
      setResult(null);
      const r = await api<ImportResult>("POST", `/imports/${kind.kind}?dry_run=${dryRun}`, body);
      setResult(r);
      if (r.saved) toast("Import saved");
    });
  const ready = result && !result.saved && !result.error_count && result.created + result.updated > 0;
  return (
    <>
      <section className="card mb-6 p-5">
        <p className="mb-4 max-w-prose text-sm">{kind.about}</p>
        <label className="block text-sm font-medium">
          CSV or Excel file, up to 10 MB and 20,000 rows
          <input type="file" accept=".csv,.xlsx" className="mt-2 block text-sm font-normal file:mr-3 file:rounded-md file:border file:border-line file:bg-white file:px-3.5 file:py-2 file:font-medium" onChange={(e) => { setFile(e.target.files?.[0] ?? null); setResult(null); }} />
        </label>
        <div className="mt-5 flex flex-wrap gap-2">
          <button type="button" className={ready ? "btn-plain" : "btn-primary"} disabled={!file || busy} onClick={() => send(true)}>{busy ? "Working" : "Check file"}</button>
          {ready && <button type="button" className="btn-primary" disabled={busy} onClick={() => send(false)}>Save import</button>}
          <button type="button" className="btn-plain" onClick={() => template(kind)}>Download template</button>
        </div>
      </section>
      {error && <div className="mb-6"><ErrorNote error={error} /></div>}
      {result && (
        <section aria-live="polite" className="card mb-6">
          <div className="space-y-2 p-5 text-sm">
            <h2 className="text-base font-semibold">{result.saved ? "Saved" : result.error_count ? "Nothing was saved. Correct these rows and check the file again." : ready ? "The file is correct. Nothing is saved yet." : "There is nothing new in this file."}</h2>
            <p>{formatCount(result.rows)} rows read. {formatCount(result.created)} {kind.kind === "sales" ? "orders" : "records"} new, {formatCount(result.updated)} changed, {formatCount(result.skipped)} already there.</p>
            {result.notes.map((n) => <p key={n} className="text-muted">{n}.</p>)}
          </div>
          {result.error_count > 0 && (
            <>
              <Table rows={result.errors.map((e, id) => ({ ...e, id }))} empty="" columns={[{ head: "Row", number: true, cell: (e) => e.row }, { head: "Column", cell: (e) => e.column ?? "Whole row" }, { head: "Problem", cell: (e) => e.message }]} />
              {result.error_count > result.errors.length && <p className="border-t border-line px-4 py-3 text-sm text-muted">{formatCount(result.error_count - result.errors.length)} more problems are not listed.</p>}
            </>
          )}
        </section>
      )}
      <section className="card">
        <h2 className="px-4 pt-4 font-semibold">Columns</h2>
        <Table rows={kind.columns.map((c) => ({ ...c, id: c.name }))} empty="" columns={[{ head: "Name in the first row", cell: (c) => <code>{c.name}</code> }, { head: "Needed", cell: (c) => (c.required ? "Yes" : "No") }, { head: "Notes", cell: (c) => c.help }]} />
      </section>
    </>
  );
}
