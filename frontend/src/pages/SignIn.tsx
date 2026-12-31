import { type FormEvent, useState } from "react";
import { Link, Navigate, useLocation } from "react-router";
import { ErrorNote, Field, useSubmit } from "../components/ui";
import { useAuth } from "../lib/auth";

export function SignIn({ register = false }: { register?: boolean }) {
  const { state, signIn } = useAuth();
  const from = (useLocation().state as { from?: string } | null)?.from ?? "/";
  const [form, setForm] = useState({ company_name: "", full_name: "", email: "", password: "" });
  const { busy, error, fields, run } = useSubmit();
  if (state.status === "in") return <Navigate to={from} replace />;

  const bind = (name: keyof typeof form) => ({
    value: form[name],
    onChange: (e: { target: { value: string } }) => setForm({ ...form, [name]: e.target.value }),
    error: fields[name],
    required: true,
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const { email, password } = form;
    void run(() => (register ? signIn("/auth/register", form) : signIn("/auth/login", { email, password })));
  };
  return (
    <main className="grid min-h-dvh place-items-center p-6">
      <div className="w-full max-w-sm">
        <p className="mb-6 text-lg font-semibold text-brand">SupplySense</p>
        <form onSubmit={submit} className="card space-y-4 p-6" noValidate={false}>
          <h1 className="text-xl font-semibold">{register ? "Register your company" : "Sign in"}</h1>
          {error && !Object.keys(fields).length && <ErrorNote error={error} />}
          {register && <Field label="Company name" autoComplete="organization" {...bind("company_name")} />}
          {register && <Field label="Your name" autoComplete="name" {...bind("full_name")} />}
          <Field label="Email" type="email" autoComplete="email" {...bind("email")} />
          <Field
            label="Password"
            type="password"
            autoComplete={register ? "new-password" : "current-password"}
            hint={register ? "At least 12 characters" : undefined}
            minLength={register ? 12 : undefined}
            {...bind("password")}
          />
          <button type="submit" className="btn-primary w-full" disabled={busy}>
            {busy ? "Please wait" : register ? "Register" : "Sign in"}
          </button>
        </form>
        <p className="mt-4 text-sm text-muted">
          {register ? "Already registered? " : "New company? "}
          <Link className="font-medium text-brand underline underline-offset-4" to={register ? "/sign-in" : "/register"}>
            {register ? "Sign in" : "Register"}
          </Link>
        </p>
      </div>
    </main>
  );
}
