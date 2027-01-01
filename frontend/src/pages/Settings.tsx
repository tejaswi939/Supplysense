import { type FormEvent, useState } from "react";
import { Navigate, NavLink, Route, Routes } from "react-router";
import { Picker } from "../components/forms";
import { type ColumnDef, ErrorNote, Field, Loading, PageHeader, Pager, Table, useSubmit, useToast } from "../components/ui";
import { api, ApiError, setAccessToken } from "../lib/api";
import { useAuth, useMe } from "../lib/auth";
import { formatTime } from "../lib/format";
import type { AuditEntry, Named, Page, Role, Token, User } from "../lib/types";
import { useApi } from "../lib/useApi";

export function Settings() {
  const me = useMe();
  const tabs = [
    { path: "business", label: "Business profile", show: me.can("catalog:read"), page: <BusinessProfile /> },
    { path: "users", label: "Users", show: me.can("users:manage"), page: <Users /> },
    { path: "password", label: "My password", show: true, page: <Password /> },
    { path: "audit", label: "Audit log", show: me.can("audit:read"), page: <AuditLog /> },
  ].filter((t) => t.show);
  return (
    <>
      <PageHeader title="Settings" />
      <nav aria-label="Settings" className="mb-6 flex gap-1 overflow-x-auto overflow-y-hidden border-b border-line">
        {tabs.map((t) => (
          <NavLink
            key={t.path}
            to={`/settings/${t.path}`}
            className={({ isActive }) =>
              `border-b-2 px-3 py-2 text-sm whitespace-nowrap ${isActive ? "border-brand font-medium" : "border-transparent text-muted hover:text-ink"}`
            }
          >
            {t.label}
          </NavLink>
        ))}
      </nav>
      <Routes>
        {tabs.map((t) => (
          <Route key={t.path} path={t.path} element={t.page} />
        ))}
        <Route path="*" element={<Navigate to={`/settings/${tabs[0]!.path}`} replace />} />
      </Routes>
    </>
  );
}

const PROFILE = { name: "Company name", gstin: "GSTIN", phone: "Phone", address: "Address", timezone: "Time zone", order_cost: "Cost of placing one purchase order (work and paperwork), ₹" };
type ProfileKey = keyof typeof PROFILE;

function BusinessProfile() {
  const me = useMe();
  const { reloadMe } = useAuth();
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const keys = Object.keys(PROFILE) as ProfileKey[];
  const [form, setForm] = useState(() => Object.fromEntries(keys.map((k) => [k, me.company[k] ?? ""])) as Record<ProfileKey, string>);
  const locked = !me.can("company:write");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await api("PATCH", "/company", Object.fromEntries(keys.map((k) => [k, form[k].trim() || null])));
      await reloadMe();
      toast("Business profile saved");
    });
  };
  return (
    <form onSubmit={submit} className="card max-w-xl space-y-4 p-6">
      {locked && <p className="text-sm text-muted">Only an owner can change the business profile.</p>}
      {error && <ErrorNote error={error} />}
      {keys.map((k) => (
        <Field
          key={k}
          label={PROFILE[k]}
          value={form[k]}
          error={fields[k]}
          disabled={locked}
          required={k === "name" || k === "timezone"}
          onChange={(e) => setForm({ ...form, [k]: e.target.value })}
        />
      ))}
      {!locked && (
        <button type="submit" className="btn-primary" disabled={busy}>
          {busy ? "Saving" : "Save"}
        </button>
      )}
    </form>
  );
}

function Users() {
  const me = useMe();
  const toast = useToast();
  const [page, setPage] = useState(1);
  const [adding, setAdding] = useState(false);
  const [pending, setPending] = useState<number | null>(null);
  const users = useApi<Page<User>>(`/users?page=${page}`);
  const roles = useApi<Role[]>("/roles");

  const change = async (user: User, body: object, done: string) => {
    setPending(user.id);
    try {
      await api("PATCH", `/users/${user.id}`, body);
      toast(done);
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "The change was not saved.");
    } finally {
      setPending(null);
      users.reload();
    }
  };
  const columns: ColumnDef<User>[] = [
    { head: "Name", cell: (u) => u.full_name },
    { head: "Email", cell: (u) => u.email },
    {
      head: "Role",
      cell: (u) =>
        u.id === me.id ? (
          u.role.name
        ) : u.supplier ? (
          `Supplier: ${u.supplier.name}`
        ) : (
          <select
            aria-label={`Role of ${u.full_name}`}
            className="input w-auto"
            value={u.role.id}
            disabled={pending !== null || !roles.data}
            onChange={(e) => change(u, { role_id: Number(e.target.value) }, "Role changed")}
          >
            {(roles.data ?? [u.role]).filter((r) => r.name !== "Supplier").map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </select>
        ),
    },
    { head: "Last sign-in", cell: (u) => (u.last_login_at ? formatTime(u.last_login_at, me.company.timezone) : "Never") },
    { head: "Status", cell: (u) => (u.is_active ? "Active" : "Disabled") },
    {
      head: "Access",
      cell: (u) =>
        u.id === me.id ? (
          "You"
        ) : (
          <button
            type="button"
            className="btn-plain"
            disabled={pending !== null}
            onClick={() => change(u, { is_active: !u.is_active }, u.is_active ? "User disabled" : "User enabled")}
          >
            {u.is_active ? "Disable" : "Enable"}
          </button>
        ),
    },
  ];
  return (
    <div className="space-y-4">
      {!adding && (
        <button type="button" className="btn-primary" disabled={!roles.data} onClick={() => setAdding(true)}>
          Add user
        </button>
      )}
      {adding && roles.data && (
        <AddUser
          roles={roles.data}
          onClose={(added) => {
            setAdding(false);
            if (added) users.reload();
          }}
        />
      )}
      {(users.error ?? roles.error) && (
        <ErrorNote
          error={(users.error ?? roles.error)!}
          onRetry={() => {
            users.reload();
            roles.reload();
          }}
        />
      )}
      {users.loading && !users.data && <Loading />}
      {users.data && (
        <div className="card">
          <Table rows={users.data.items} columns={columns} empty="No users." />
          <Pager {...users.data} onPage={setPage} />
        </div>
      )}
    </div>
  );
}

function AddUser({ roles, onClose }: { roles: Role[]; onClose: (added: boolean) => void }) {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const viewer = roles.find((r) => r.name === "Viewer") ?? roles[0];
  const [form, setForm] = useState({ full_name: "", email: "", password: "", role_id: viewer?.id ?? 0 });
  const [supplier, setSupplier] = useState<Named | null>(null);
  const outside = roles.find((r) => r.id === form.role_id)?.name === "Supplier";
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await api("POST", "/users", { ...form, supplier_id: outside ? supplier?.id : null });
      toast("User added");
      onClose(true);
    });
  };
  return (
    <form onSubmit={submit} className="card max-w-xl space-y-4 p-6">
      <h2 className="font-semibold">Add user</h2>
      {error && !Object.keys(fields).length && <ErrorNote error={error} />}
      <Field label="Name" required value={form.full_name} error={fields.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
      <Field label="Email" type="email" required value={form.email} error={fields.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
      <Field
        label="First password"
        type="password"
        autoComplete="new-password"
        required
        minLength={12}
        hint="At least 12 characters. Ask the user to change it after signing in."
        value={form.password}
        error={fields.password}
        onChange={(e) => setForm({ ...form, password: e.target.value })}
      />
      <label className="block text-sm font-medium">
        Role
        <select className="input mt-1 font-normal" value={form.role_id} onChange={(e) => setForm({ ...form, role_id: Number(e.target.value) })}>
          {roles.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </select>
      </label>
      {outside && (
        <>
          <Picker<Named> label="Supplier" path="/suppliers?is_active=true" value={supplier} error={fields.supplier_id} describe={(s) => s.name} onPick={setSupplier} />
          <p className="text-sm text-muted">This login sees only the orders placed with this supplier.</p>
        </>
      )}
      <div className="flex gap-2">
        <button type="submit" className="btn-primary" disabled={busy || (outside && !supplier)}>
          {busy ? "Adding" : "Add user"}
        </button>
        <button type="button" className="btn-plain" onClick={() => onClose(false)}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function Password() {
  const toast = useToast();
  const { busy, error, fields, run } = useSubmit();
  const empty = { current_password: "", new_password: "" };
  const [form, setForm] = useState(empty);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      setAccessToken((await api<Token>("POST", "/auth/password", form)).access_token);
      setForm(empty);
      toast("Password changed. Other devices were signed out.");
    });
  };
  return (
    <form onSubmit={submit} className="card max-w-xl space-y-4 p-6">
      {error && !Object.keys(fields).length && <ErrorNote error={error} />}
      <Field label="Current password" type="password" autoComplete="current-password" required value={form.current_password} error={fields.current_password} onChange={(e) => setForm({ ...form, current_password: e.target.value })} />
      <Field label="New password" type="password" autoComplete="new-password" required minLength={12} hint="At least 12 characters" value={form.new_password} error={fields.new_password} onChange={(e) => setForm({ ...form, new_password: e.target.value })} />
      <button type="submit" className="btn-primary" disabled={busy}>
        {busy ? "Saving" : "Change password"}
      </button>
    </form>
  );
}

const show = (v: unknown) => (v === null || v === "" ? "empty" : String(v));

function AuditLog() {
  const me = useMe();
  const [page, setPage] = useState(1);
  const { data, error, loading, reload } = useApi<Page<AuditEntry>>(`/audit-logs?page=${page}`);
  const columns: ColumnDef<AuditEntry>[] = [
    { head: "Time", cell: (a) => <span className="whitespace-nowrap">{formatTime(a.created_at, me.company.timezone)}</span> },
    { head: "User", cell: (a) => a.user_name ?? "System" },
    { head: "Action", cell: (a) => a.action.replace(/[._]/g, " ") },
    {
      head: "Changes",
      cell: (a) =>
        Object.entries(a.changes ?? {}).map(([k, [from, to]]) => (
          <div key={k}>
            {k.replace(/_/g, " ")}: {show(from)} → {show(to)}
          </div>
        )),
    },
  ];
  return (
    <>
      {error && <ErrorNote error={error} onRetry={reload} />}
      {loading && !data && <Loading />}
      {data && !error && (
        <div className="card">
          <Table rows={data.items} columns={columns} empty="Nothing recorded yet." />
          <Pager {...data} onPage={setPage} />
        </div>
      )}
    </>
  );
}
