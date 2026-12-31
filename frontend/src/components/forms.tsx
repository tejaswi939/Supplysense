import { type FormEvent, type ReactNode, useEffect, useId, useRef, useState } from "react";
import type { ApiError } from "../lib/api";
import type { Page } from "../lib/types";
import { useApi } from "../lib/useApi";
import { ErrorNote } from "./ui";

/** A value that follows another one after typing has paused. */
export function useSettled<T>(value: T, ms = 250): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), ms);
    return () => window.clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

export function Search({ value, onChange, label }: { value: string; onChange: (v: string) => void; label: string }) {
  const [text, setText] = useState(value);
  const settled = useSettled(text);
  const sent = useRef(value);
  useEffect(() => {
    if (settled !== sent.current) {
      sent.current = settled;
      onChange(settled);
    }
  }, [settled, onChange]);
  return <input type="search" aria-label={label} placeholder={label} className="input w-64" maxLength={100} value={text} onChange={(e) => setText(e.target.value)} />;
}

interface SelectProps extends React.SelectHTMLAttributes<HTMLSelectElement> {
  label: string;
  options: { value: string | number; label: string }[];
  empty?: string;
  error?: string;
  hideLabel?: boolean;
}
export function Select({ label, options, empty, error, hideLabel, ...rest }: SelectProps) {
  const id = useId();
  // The saved choice stays selected while the list loads, and when it is no longer offered
  const missing = rest.value && !options.some((o) => String(o.value) === String(rest.value));
  return (
    <div>
      {!hideLabel && (
        <label htmlFor={id} className="mb-1 block text-sm font-medium">
          {label}
        </label>
      )}
      <select id={id} aria-label={hideLabel ? label : undefined} aria-invalid={!!error} className={`input ${hideLabel ? "w-auto" : ""}`} {...rest}>
        {empty !== undefined && <option value="">{empty}</option>}
        {missing && <option value={rest.value as string}>Current choice</option>}
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
      {error && <p className="mt-1 text-xs text-danger">{error}</p>}
    </div>
  );
}

/** All active records of a short list, such as warehouses or categories, as options. */
export function useOptions(path: string) {
  const { data } = useApi<Page<{ id: number; name: string }>>(path);
  return (data?.items ?? []).map((r) => ({ value: r.id, label: r.name }));
}

interface PickerProps<T> {
  label: string;
  path: string; // list address, may already contain a query
  value: T | null;
  onPick: (row: T | null) => void;
  describe: (row: T) => string;
  error?: string;
  hideLabel?: boolean;
}
/** Search and choose one record out of thousands. Works with the arrow keys, Enter and Escape. */
export function Picker<T extends { id: number }>({ label, path, value, onPick, describe, error, hideLabel }: PickerProps<T>) {
  const id = useId();
  const [text, setText] = useState<string | null>(null); // null: not searching
  const [active, setActive] = useState(0);
  const q = useSettled(text ?? "");
  const { data, loading, error: failed } = useApi<Page<T>>(text === null ? null : `${path}${path.includes("?") ? "&" : "?"}size=20&q=${encodeURIComponent(q)}`);
  const rows = text === null ? [] : (data?.items ?? []);
  const pick = (row: T) => {
    onPick(row);
    setText(null);
  };
  const fresh = text !== null && q === text && !loading; // the list belongs to what is typed now
  const entered = useRef(false); // Enter came before the results: choose once they arrive
  useEffect(() => {
    if (!fresh || !entered.current) return;
    entered.current = false;
    if (rows[0]) pick(rows[0]);
  });
  return (
    <div className="relative">
      {!hideLabel && (
        <label htmlFor={id} className="mb-1 block text-sm font-medium">
          {label}
        </label>
      )}
      <input
        id={id}
        role="combobox"
        aria-label={hideLabel ? label : undefined}
        aria-expanded={text !== null}
        aria-controls={`${id}-list`}
        aria-activedescendant={rows[active] ? `${id}-${active}` : undefined}
        aria-invalid={!!error}
        autoComplete="off"
        className="input"
        placeholder="Type to search"
        value={text ?? (value ? describe(value) : "")}
        onFocus={(e) => {
          setText("");
          setActive(0);
          e.target.select();
        }}
        onBlur={() => {
          entered.current = false;
          setText(null);
        }}
        onChange={(e) => {
          entered.current = false;
          setText(e.target.value);
          setActive(0);
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            setActive((a) => Math.max(0, Math.min(rows.length - 1, a + (e.key === "ArrowDown" ? 1 : -1))));
          } else if (e.key === "Enter" && text !== null) {
            e.preventDefault();
            if (!fresh) entered.current = true;
            else if (rows[active]) pick(rows[active]);
          } else if (e.key === "Escape" && text !== null) {
            e.preventDefault();
            e.stopPropagation();
            setText(null);
          }
        }}
      />
      {text !== null && (
        <ul id={`${id}-list`} role="listbox" aria-label={label} className="absolute z-20 mt-1 max-h-64 w-full min-w-64 overflow-y-auto rounded-md border border-line bg-white py-1 text-sm shadow-lg">
          {rows.map((r, i) => (
            <li
              key={r.id}
              id={`${id}-${i}`}
              role="option"
              aria-selected={i === active}
              className={`cursor-pointer px-3 py-2 ${i === active ? "bg-brand-soft" : ""}`}
              onMouseEnter={() => setActive(i)}
              onMouseDown={(e) => {
                e.preventDefault(); // choose before the field loses focus
                pick(r);
                (document.activeElement as HTMLElement | null)?.blur();
              }}
            >
              {describe(r)}
            </li>
          ))}
          {!rows.length && <li className="px-3 py-2 text-muted">{failed ? failed.message : loading ? "Searching" : "Nothing found"}</li>}
        </ul>
      )}
      {error && <p className="mt-1 text-xs text-danger">{error}</p>}
    </div>
  );
}

interface DialogProps {
  title: string;
  onClose: () => void;
  onSubmit: () => void;
  submit: string;
  busy: boolean;
  error: ApiError | null;
  shown?: string[]; // fields that show their own error
  danger?: boolean;
  children: ReactNode;
}
/** A form in a native dialog: focus stays inside and Escape closes it. */
export function FormDialog({ title, onClose, onSubmit, submit, busy, error, shown = [], danger, children }: DialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  const hidden = Object.entries(error?.fields ?? {}).filter(([k]) => !shown.includes(k));
  const general = error && (hidden.length || !Object.keys(error.fields).length);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      className="m-auto w-full max-w-xl rounded-lg border border-line bg-white p-0 text-ink backdrop:bg-ink/40"
    >
      <form
        className="space-y-4 p-6"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          onSubmit();
        }}
      >
        <h2 className="text-lg font-semibold">{title}</h2>
        {general && <ErrorNote error={{ message: [error.message, ...hidden.map(([, v]) => v)].join(" ") }} />}
        {children}
        <div className="flex gap-2 pt-2">
          <button type="submit" className={danger ? "btn bg-danger text-white" : "btn-primary"} disabled={busy}>
            {busy ? "Please wait" : submit}
          </button>
          <button type="button" className="btn-plain" onClick={onClose}>
            Close
          </button>
        </div>
      </form>
    </dialog>
  );
}

/** A number in a row of an order form. Its label is only shown above the first row. */
export function Cell({ first, label, value, onChange, required, error }: { first: boolean; label: string; value: string; onChange: (v: string) => void; required?: boolean; error?: string }) {
  return (
    <label className="block text-sm font-medium">
      <span className={first ? "mb-1 block" : "mb-1 block md:sr-only"}>{label}</span>
      <input className="input font-normal" inputMode="decimal" pattern="[0-9]*\.?[0-9]*" title="A number" aria-invalid={!!error} required={required} value={value} onChange={(e) => onChange(e.target.value)} />
      {error && <span className="mt-1 block text-xs font-normal text-danger">{error}</span>}
    </label>
  );
}
