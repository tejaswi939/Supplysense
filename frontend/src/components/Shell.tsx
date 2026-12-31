import { useState } from "react";
import { NavLink, Outlet } from "react-router";
import { ApiError } from "../lib/api";
import { useAuth, useMe } from "../lib/auth";
import { useToast } from "./ui";

/** Only pages that work are listed. Add a page here when its module is finished. */
const PAGES = [
  { to: "/", label: "Overview" },
  { to: "/assistant", label: "Ask a question" },
  { to: "/alerts", label: "Risks and alerts", needs: "alerts:read" },
  { to: "/orders", label: "Sales orders", needs: "sales:read" },
  { to: "/analysis", label: "Sales analysis", needs: "sales:read" },
  { to: "/profit", label: "Costs and profit", needs: "analytics:read" },
  { to: "/reports", label: "Reports", anyOf: ["inventory:read", "purchasing:read"] },
  { to: "/forecast", label: "Demand forecast", needs: "forecasts:read" },
  { to: "/replenishment", label: "Replenishment", needs: "purchasing:read" },
  { to: "/purchase-orders", label: "Purchase orders", needs: "purchasing:read" },
  { to: "/inventory", label: "Inventory", needs: "inventory:read" },
  { to: "/transfers", label: "Transfers", needs: "inventory:read" },
  { to: "/routes", label: "Deliveries", needs: "logistics:read" },
  { to: "/vehicles", label: "Vehicles and drivers", needs: "logistics:read" },
  { to: "/products", label: "Products" },
  { to: "/warehouses", label: "Warehouses" },
  { to: "/retailers", label: "Retailers" },
  { to: "/suppliers", label: "Suppliers" },
  { to: "/import", label: "Import data", anyOf: ["catalog:write", "sales:write", "inventory:write"] },
  { to: "/settings", label: "Settings" },
];

export function Shell() {
  const me = useMe();
  const { signOut } = useAuth();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const leave = () => signOut().catch((e) => toast(e instanceof ApiError ? e.message : "Could not sign out."));
  return (
    <div className="min-h-dvh md:grid md:grid-cols-[15rem_1fr]">
      <aside className="flex flex-col bg-brand-dark text-white md:sticky md:top-0 md:h-dvh">
        <div className="flex items-center justify-between px-5 py-4">
          <span className="text-lg font-semibold">SupplySense</span>
          <button type="button" className="rounded px-2 py-1 text-sm md:hidden" aria-expanded={open} onClick={() => setOpen(!open)}>
            Menu
          </button>
        </div>
        <div className={`${open ? "flex" : "hidden"} min-h-0 grow flex-col md:flex`}>
          <nav aria-label="Main" className="min-h-0 grow space-y-1 overflow-y-auto px-3 pb-3 [scrollbar-color:rgb(255_255_255/0.3)_transparent] [scrollbar-width:thin]">
            {PAGES.filter((p) => (!p.needs || me.can(p.needs)) && (!p.anyOf || p.anyOf.some(me.can))).map((p) => (
              <NavLink
                key={p.to}
                to={p.to}
                end={p.to === "/"}
                onClick={() => setOpen(false)}
                className={({ isActive }) =>
                  `block rounded-md px-3 py-2 text-sm ${isActive ? "bg-white/15 font-medium" : "text-white/80 hover:bg-white/10"}`
                }
              >
                {p.label}
              </NavLink>
            ))}
          </nav>
          <div className="border-t border-white/15 px-5 py-4 text-sm">
            <p className="font-medium">{me.full_name}</p>
            <p className="text-white/70">{me.role.name}</p>
            <button type="button" className="mt-3 underline underline-offset-4" onClick={leave}>
              Sign out
            </button>
          </div>
        </div>
      </aside>
      <div className="min-w-0">
        <div className="border-b border-line bg-white px-6 py-3 text-sm font-medium">{me.company.name}</div>
        {me.company.data_class === "synthetic" && (
          <p className="border-b border-amber-300 bg-amber-50 px-6 py-2 text-sm text-amber-950">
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
