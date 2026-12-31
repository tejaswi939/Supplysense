import { type ReactNode, useState } from "react";
import { api } from "../lib/api";
import { useMe } from "../lib/auth";
import { useList } from "../lib/useList";
import { FormDialog, Picker, Search, Select, useOptions } from "./forms";
import { type ColumnDef, ErrorNote, Field, Loading, PageHeader, Pager, Table, useSubmit, useToast } from "./ui";

// biome-ignore lint: rows of different record types share this page
export type Row = { id: number; is_active?: boolean } & Record<string, any>;

export interface FieldDef {
  name: string;
  label: string;
  type?: "text" | "number" | "percent" | "time" | "email" | "select" | "picker";
  required?: boolean;
  hint?: string;
  start?: string;
  options?: string; // select or picker: list address
  choices?: { value: string; label: string }[]; // select: a fixed list instead
  describe?: (row: Row) => string; // picker
  current?: (row: Row) => string; // picker: text for the saved value
  fixed?: boolean; // cannot change after creation
}

interface Props {
  title: string;
  singular: string;
  path: string;
  columns: ColumnDef<Row>[];
  fields: FieldDef[];
  filter?: { name: string; label: string; options: string };
  extra?: Record<string, number>; // values every row shares, such as the supplier
  hasActive?: boolean;
  canDelete?: boolean;
  area?: string; // whose write permission is needed
  children?: ReactNode;
}

/** List, search, filter, add and edit for one kind of record. */
export function ResourcePage({ title, singular, path, columns, fields, filter, extra, hasActive = true, canDelete, area = "catalog", children }: Props) {
  const me = useMe();
  const may = me.can(`${area}:write`);
  const names = ["q", ...(filter ? [filter.name] : []), ...(hasActive ? ["is_active"] : [])];
  const list = useList<Row>(path, names, extra, hasActive ? { is_active: "true" } : {});
  const filterOptions = useOptions(filter?.options ?? "/categories?size=1");
  const [editing, setEditing] = useState<Row | "new" | null>(null);
  const shown = may ? [...columns, { head: "Edit", cell: (r: Row) => <EditButton onClick={() => setEditing(r)} name={r.name ?? r.product_name ?? r.code} /> }] : columns;
  return (
    <>
      <PageHeader title={title}>
        {may && (
          <button type="button" className="btn-primary" onClick={() => setEditing("new")}>
            Add {singular}
          </button>
        )}
      </PageHeader>
      {children}
      <div className="mb-4 flex flex-wrap gap-3">
        <Search label={`Search ${title.toLowerCase()}`} value={list.get("q")} onChange={(v) => list.set("q", v)} />
        {filter && <Select hideLabel label={filter.label} empty={`All ${filter.label.toLowerCase()}`} options={filterOptions} value={list.get(filter.name)} onChange={(e) => list.set(filter.name, e.target.value)} />}
        {hasActive && (
          <Select hideLabel label="Status" empty="Active and switched off" options={[{ value: "true", label: "Active" }, { value: "false", label: "Switched off" }]} value={list.get("is_active")} onChange={(e) => list.set("is_active", e.target.value)} />
        )}
      </div>
      {list.error && <ErrorNote error={list.error} onRetry={list.reload} />}
      {list.loading && !list.data && <Loading />}
      {list.data && !list.error && (
        <div className="card" aria-busy={list.loading}>
          <Table rows={list.data.items} columns={shown} empty={`No ${title.toLowerCase()} match.`} />
          <Pager {...list.data} onPage={(p) => list.set("page", String(p))} />
        </div>
      )}
      {editing && (
        <Editor
          key={editing === "new" ? "new" : editing.id}
          {...{ singular, path, fields, extra, hasActive, canDelete }}
          row={editing === "new" ? null : editing}
          onClose={(changed) => {
            setEditing(null);
            if (changed) list.reload();
          }}
        />
      )}
    </>
  );
}

function EditButton({ onClick, name }: { onClick: () => void; name: string }) {
  return (
    <button type="button" className="font-medium text-brand underline underline-offset-4" aria-label={`Edit ${name}`} onClick={onClick}>
      Edit
    </button>
  );
}

/** Stored value to form text: 80.000000 becomes 80, and a rate of 0.05 becomes 5. */
function toText(field: FieldDef, value: unknown): string {
  if (value === null || value === undefined) return "";
  if (field.type === "number") return String(Number(value));
  if (field.type === "percent") return String(+(Number(value) * 100).toFixed(2));
  if (field.type === "time") return String(value).slice(0, 5);
  return String(value);
}
function toValue(field: FieldDef, text: string): string | number | null {
  const t = text.trim();
  if (!t) return null;
  if (field.type === "percent") return (Number(t) / 100).toFixed(4);
  if (field.choices) return t;
  return field.type === "select" || field.type === "picker" ? Number(t) : t;
}

interface EditorProps extends Pick<Props, "singular" | "path" | "fields" | "extra" | "hasActive" | "canDelete"> {
  row: Row | null;
  onClose: (changed: boolean) => void;
}
function Editor({ singular, path, fields, extra, hasActive, canDelete, row, onClose }: EditorProps) {
  const toast = useToast();
  const { busy, error, fields: errors, run } = useSubmit();
  const [form, setForm] = useState<Record<string, string>>(() => Object.fromEntries(fields.map((f) => [f.name, row ? toText(f, row[f.name]) : (f.start ?? "")])));
  const [active, setActive] = useState(row?.is_active ?? true);
  const set = (name: string, value: string) => setForm((f) => ({ ...f, [name]: value }));
  const done = (text: string) => {
    toast(text);
    onClose(true);
  };
  const save = () =>
    run(async () => {
      const values = Object.fromEntries(fields.map((f) => [f.name, toValue(f, form[f.name] ?? "")]));
      if (row) await api("PATCH", `${path}/${row.id}`, { ...values, ...(hasActive ? { is_active: active } : {}) });
      else await api("POST", path, { ...Object.fromEntries(Object.entries(values).filter(([, v]) => v !== null)), ...extra });
      done(row ? "Changes saved" : `Added ${singular}`);
    });
  return (
    <FormDialog title={row ? `Edit ${singular}` : `Add ${singular}`} submit="Save" shown={fields.map((f) => f.name)} {...{ busy, error }} onClose={() => onClose(false)} onSubmit={save}>
      <div className="grid gap-4 sm:grid-cols-2">
        {fields.map((f) => {
          const common = { label: f.required ? f.label : `${f.label} (optional)`, error: errors[f.name] };
          if (f.type === "select") return <OptionField key={f.name} field={f} {...common} value={form[f.name] ?? ""} onChange={(v) => set(f.name, v)} />;
          if (f.type === "picker")
            return <PickerField key={f.name} field={f} row={row} {...common} onChange={(v) => set(f.name, v)} />;
          const number = f.type === "number" || f.type === "percent";
          return (
            <Field
              key={f.name}
              {...common}
              hint={f.hint}
              type={f.type === "time" || f.type === "email" ? f.type : "text"}
              inputMode={number ? "decimal" : undefined}
              pattern={number ? "-?[0-9]*\\.?[0-9]*" : undefined}
              title={number ? "A number" : undefined}
              required={f.required}
              value={form[f.name]}
              onChange={(e) => set(f.name, e.target.value)}
            />
          );
        })}
      </div>
      {row && hasActive && (
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
          Active. Switch off instead of deleting, so past records stay readable.
        </label>
      )}
      {row && canDelete && (
        <button
          type="button"
          className="text-sm text-danger underline underline-offset-4"
          disabled={busy}
          onClick={() =>
            run(async () => {
              await api("DELETE", `${path}/${row.id}`);
              done(`Deleted ${singular}`);
            })
          }
        >
          Delete this {singular}
        </button>
      )}
    </FormDialog>
  );
}

interface PartProps {
  field: FieldDef;
  label: string;
  error?: string;
  onChange: (v: string) => void;
}
function OptionField({ field, value, onChange, ...rest }: PartProps & { value: string }) {
  const listed = useOptions(field.options ?? "/categories?size=1");
  return <Select {...rest} options={field.choices ?? listed} empty={field.required ? "Choose" : "None"} required={field.required} value={value} onChange={(e) => onChange(e.target.value)} />;
}
function PickerField({ field, row, onChange, ...rest }: PartProps & { row: Row | null }) {
  const [value, setValue] = useState<Row | null>(null);
  if (row && field.fixed) return <Field label={field.label} value={field.current?.(row) ?? ""} disabled readOnly />;
  return (
    <Picker<Row>
      {...rest}
      path={field.options ?? ""}
      value={value}
      describe={field.describe ?? ((r) => r.name)}
      onPick={(r) => {
        setValue(r);
        onChange(r ? String(r.id) : "");
      }}
    />
  );
}
