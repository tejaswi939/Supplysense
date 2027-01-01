import { createContext, type ReactNode, useCallback, useContext, useEffect, useId, useRef, useState } from "react";
import { ApiError } from "../lib/api";

export function PageHeader({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <header className="mb-6 flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-xl font-semibold">{title}</h1>
      {children}
    </header>
  );
}

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <p role="status" className="flex items-center gap-3 p-6 text-sm text-muted">
      <span className="size-4 animate-spin rounded-full border-2 border-line border-t-brand" />
      {label}
    </p>
  );
}

export function ErrorNote({ error, onRetry }: { error: { message: string }; onRetry?: () => void }) {
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-md bg-danger-soft px-4 py-3 text-sm text-danger">
      <span className="grow">{error.message}</span>
      {onRetry && (
        <button type="button" className="btn-plain text-ink" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}

interface FieldProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label: string;
  error?: string;
  hint?: string;
}
export function Field({ label, error, hint, ...input }: FieldProps) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-sm font-medium">
        {label}
      </label>
      <input id={id} className="input" aria-invalid={!!error} aria-describedby={error || hint ? `${id}-note` : undefined} {...input} />
      {(error || hint) && (
        <p id={`${id}-note`} className={`mt-1 text-xs ${error ? "text-danger" : "text-muted"}`}>
          {error ?? hint}
        </p>
      )}
    </div>
  );
}

/** Submit state for a form: runs the action once at a time and keeps the server's field messages. */
export function useSubmit() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const run = async (action: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, "unknown", "Something went wrong."));
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, fields: error?.fields ?? {}, run };
}

export interface ColumnDef<T> {
  head: string;
  number?: boolean; // right-aligned, digits lined up
  className?: string; // for every cell of the column
  sortable?: boolean;
  cell: (row: T) => ReactNode;
}
export interface SortState {
  head: string;
  down: boolean;
}
interface TableProps<T> {
  rows: T[];
  columns: ColumnDef<T>[];
  empty: string;
  /** Names the table and gives it its own scroll area, in which the column names stay visible. */
  scrollLabel?: string;
  sort?: SortState | null;
  onSort?: (head: string) => void;
}
export function Table<T extends { id: number | string }>({ rows, columns, empty, scrollLabel, sort, onSort }: TableProps<T>) {
  if (!rows.length) return <p className="p-6 text-sm text-muted">{empty}</p>;
  const scroll = scrollLabel ? { role: "region", "aria-label": scrollLabel, tabIndex: 0, className: "relative max-h-[70vh] overflow-auto" } : { className: "relative overflow-x-auto" };
  const side = scrollLabel ? "px-2 first:pl-4 last:pr-4" : "px-4";
  return (
    <div {...scroll}>
      <table className="w-full text-left text-sm">
        <thead className={`text-muted ${scrollLabel ? "sticky top-0 z-10 bg-white shadow-[inset_0_-1px_0_var(--color-line)]" : "border-b border-line"}`}>
          <tr>
            {columns.map((c) => {
              const active = sort?.head === c.head;
              return (
                <th key={c.head} scope="col" aria-sort={active ? (sort.down ? "descending" : "ascending") : undefined} className={`${side} py-2.5 font-medium whitespace-nowrap ${c.number ? "text-right" : ""}`}>
                  {c.sortable && onSort ? (
                    <button type="button" className={`inline-flex items-center gap-1 hover:text-ink ${c.number ? "flex-row-reverse" : ""} ${active ? "text-ink" : ""}`} onClick={() => onSort(c.head)}>
                      {c.head}
                      <span aria-hidden className={`w-2.5 text-[0.65rem] ${active ? "" : "opacity-40"}`}>{active ? (sort.down ? "▼" : "▲") : "↕"}</span>
                    </button>
                  ) : c.head}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className="border-b border-line last:border-0">
              {columns.map((c) => (
                <td key={c.head} className={`${side} py-2.5 align-top ${c.number ? "text-right whitespace-nowrap tabular-nums" : ""} ${c.className ?? ""}`}>
                  {c.cell(r)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Pager({ page, size, total, onPage }: { page: number; size: number; total: number; onPage: (p: number) => void }) {
  const last = Math.max(1, Math.ceil(total / size));
  if (last === 1) return null;
  return (
    <nav aria-label="Pages" className="flex items-center justify-end gap-3 border-t border-line px-4 py-3 text-sm">
      <span className="text-muted">
        Page {page} of {last}
      </span>
      <button type="button" className="btn-plain" disabled={page <= 1} onClick={() => onPage(page - 1)}>
        Previous
      </button>
      <button type="button" className="btn-plain" disabled={page >= last} onClick={() => onPage(page + 1)}>
        Next
      </button>
    </nav>
  );
}

const ToastContext = createContext<(message: string) => void>(() => {});
export const useToast = () => useContext(ToastContext);
export function ToastProvider({ children }: { children: ReactNode }) {
  const [message, setMessage] = useState("");
  const timer = useRef<number>(undefined);
  const show = useCallback((m: string) => {
    window.clearTimeout(timer.current);
    setMessage(m);
    timer.current = window.setTimeout(() => setMessage(""), 4000);
  }, []);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  return (
    <ToastContext value={show}>
      {children}
      <div aria-live="polite" className="fixed right-5 bottom-5 z-50">
        {message && <p className="rounded-md bg-ink px-4 py-3 text-sm text-white shadow-lg">{message}</p>}
      </div>
    </ToastContext>
  );
}

const STATUS: Record<string, string> = {
  draft: "bg-canvas text-ink", confirmed: "bg-brand-soft text-brand-dark", placed: "bg-brand-soft text-brand-dark",
  dispatched: "bg-amber-50 text-amber-950", in_transit: "bg-amber-50 text-amber-950", partially_received: "bg-amber-50 text-amber-950",
  planned: "bg-brand-soft text-brand-dark", completed: "bg-brand text-white", failed: "bg-danger-soft text-danger",
  delivered: "bg-brand text-white", received: "bg-brand text-white", cancelled: "bg-danger-soft text-danger",
};
export const statusName = (s: string) => (s[0]!.toUpperCase() + s.slice(1)).replace("_", " ");
export const Badge = ({ status }: { status: string }) => <span className={`rounded px-2 py-0.5 text-xs font-medium whitespace-nowrap ${STATUS[status] ?? "bg-canvas"}`}>{statusName(status)}</span>;

const TONES = { gray: "bg-canvas text-muted", green: "bg-emerald-50 text-emerald-800", red: "bg-danger-soft text-danger", amber: "bg-amber-50 text-amber-950" };
export type Tone = keyof typeof TONES;
export const Pill = ({ tone, children }: { tone: Tone; children: ReactNode }) => <span className={`inline-block rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap ${TONES[tone]}`}>{children}</span>;
/** A missing value: a quiet dash to look at, words for a screen reader. */
export const Dash = ({ label = "Not known" }: { label?: string }) => <><span aria-hidden className="text-muted">—</span><span className="sr-only">{label}</span></>;

/** The facts at the top of a document. */
export function Facts({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="card mb-6 grid grid-cols-2 gap-4 p-5 text-sm md:grid-cols-4">
      {items.map(([k, v]) => (
        <div key={k}>
          <dt className="text-muted">{k}</dt>
          <dd className="mt-1">{v}</dd>
        </div>
      ))}
    </dl>
  );
}
