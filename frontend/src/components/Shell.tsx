import { useState } from "react";
import { NavLink, Outlet } from "react-router";
import { ApiError } from "../lib/api";
import { useAuth, useMe } from "../lib/auth";
import { useToast } from "./ui";

interface Page {
  to: string;
  label: string;
  needs?: string;
  anyOf?: string[];
}
/** Only pages that work are listed. Add a page here when its module is finished. */
const GROUPS: { name: string; pages: Page[] }[] = [
  {
    name: "Overview",
    pages: [
      { to: "/my-orders", label: "My orders", needs: "supplier:portal" },
      { to: "/", label: "Overview", needs: "catalog:read" },
      { to: "/assistant", label: "Ask a question", needs: "catalog:read" },
      { to: "/alerts", label: "Risks and alerts", needs: "alerts:read" },
    ],
  },
  {
    name: "Analytics",
    pages: [
      { to: "/analysis", label: "Sales analysis", needs: "sales:read" },
      { to: "/profit", label: "Costs and profit", needs: "analytics:read" },
      { to: "/reports", label: "Reports", anyOf: ["inventory:read", "purchasing:read"] },
      { to: "/forecast", label: "Demand forecast", needs: "forecasts:read" },
    ],
  },
  {
    name: "Operations",
    pages: [
      { to: "/orders", label: "Sales orders", needs: "sales:read" },
      { to: "/replenishment", label: "Replenishment", needs: "purchasing:read" },
      { to: "/purchase-orders", label: "Purchase orders", needs: "purchasing:read" },
      { to: "/inventory", label: "Inventory", needs: "inventory:read" },
      { to: "/transfers", label: "Transfers", needs: "inventory:read" },
      { to: "/routes", label: "Deliveries", needs: "logistics:read" },
    ],
  },
  {
    name: "Catalog & Setup",
    pages: [
      { to: "/products", label: "Products", needs: "catalog:read" },
      { to: "/warehouses", label: "Warehouses", needs: "catalog:read" },
      { to: "/retailers", label: "Retailers", needs: "catalog:read" },
      { to: "/suppliers", label: "Suppliers", needs: "catalog:read" },
      { to: "/vehicles", label: "Vehicles and drivers", needs: "logistics:read" },
      { to: "/import", label: "Import data", anyOf: ["catalog:write", "sales:write", "inventory:write"] },
      { to: "/settings", label: "Settings" },
    ],
  },
];

export function Shell() {
  const me = useMe();
  const { signOut } = useAuth();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const groups = GROUPS.map((g) => ({ ...g, pages: g.pages.filter((p) => (!p.needs || me.can(p.needs)) && (!p.anyOf || p.anyOf.some(me.can))) })).filter((g) => g.pages.length);
  const leave = () => signOut().catch((e) => toast(e instanceof ApiError ? e.message : "Could not sign out."));
  return (
    <div className="min-h-dvh md:grid md:grid-cols-[15rem_1fr]">
      <aside className="flex flex-col bg-brand-dark text-white md:sticky md:top-0 md:h-dvh">
        <div className="flex items-center justify-between px-5 py-3">
          <span className="text-lg font-semibold">SupplySense</span>
          <button type="button" className="rounded px-2 py-1 text-sm md:hidden" aria-expanded={open} onClick={() => setOpen(!open)}>
            Menu
          </button>
        </div>
        <div className={`${open ? "flex" : "hidden"} min-h-0 grow flex-col md:flex`}>
          <nav aria-label="Main" className="min-h-0 grow overflow-y-auto px-3 pb-2 [scrollbar-color:rgb(255_255_255/0.3)_transparent] [scrollbar-width:thin]">
            {groups.map((g) => (
              <section key={g.name} aria-label={g.name} className="mt-2.5 first:mt-0 short:mt-1.5">
                <h2 className="px-3 pb-0.5 text-[0.6875rem] leading-4 font-medium text-white/60">{g.name}</h2>
                {g.pages.map((p) => (
                  <NavLink
                    key={p.to}
                    to={p.to}
                    end={p.to === "/"}
                    onClick={() => setOpen(false)}
                    className={({ isActive }) =>
                      `block rounded-md px-3 py-2 text-sm md:py-1 short:py-0.5 short:text-[0.8125rem] short:leading-[1.125rem] ${isActive ? "bg-white/15 font-medium" : "text-white/80 hover:bg-white/10"}`
                    }
                  >
                    {p.label}
                  </NavLink>
                ))}
              </section>
            ))}
          </nav>
          <div className="flex items-center justify-between gap-3 border-t border-white/15 px-5 py-2.5 text-sm">
            <div className="min-w-0">
              <p className="truncate font-medium">{me.full_name}</p>
              <p className="text-xs text-white/70">{me.role.name}</p>
            </div>
            <button type="button" className="shrink-0 text-xs underline underline-offset-4" onClick={leave}>
              Sign out
            </button>
          </div>
        </div>
      </aside>
      <div className="min-w-0">
        <div className="border-b border-line bg-white px-6 py-3 text-sm font-medium">{me.company.name}</div>
        {me.company.data_class === "synthetic" && (
          <p className="border-b border-amber-200 bg-amber-50 px-6 py-1 text-xs text-amber-950">
            Synthetic demo data. Nothing here describes a real business.
          </p>
        )}
        <main className="mx-auto max-w-6xl p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
