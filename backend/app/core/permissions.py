"""Permission codes and the default role of each new company."""

AREAS = {"catalog": "products, categories, warehouses, retailers and suppliers", "sales": "sales orders and returns",
         "purchasing": "purchase orders and replenishment", "inventory": "stock and transfers",
         "logistics": "vehicles, drivers and routes", "forecasts": "forecasts", "alerts": "alerts"}
PERMISSIONS = {f"{a}:{verb}": f"{label} {text}" for a, text in AREAS.items()
               for verb, label in (("read", "View"), ("write", "Change"))}
PERMISSIONS |= {"analytics:read": "View costs, profit and reports", "company:write": "Change the business profile",
                "users:manage": "Add users and change their role", "audit:read": "View the audit log",
                "supplier:portal": "See and confirm the orders of one supplier"}

_READ = {p for p in PERMISSIONS if p.endswith(":read")}
OWNER, SUPPLIER = "Owner", "Supplier"
ROLES = {
    OWNER: set(PERMISSIONS) - {"supplier:portal"},
    "Planner": (_READ - {"audit:read"}) | {"catalog:write", "purchasing:write", "inventory:write", "forecasts:write",
                                           "alerts:write"},
    "Sales": {"catalog:read", "sales:read", "sales:write", "inventory:read", "alerts:read"},
    "Warehouse": {"catalog:read", "sales:read", "purchasing:read", "inventory:read", "inventory:write", "logistics:read",
                  "logistics:write", "alerts:read", "alerts:write"},
    "Viewer": _READ - {"audit:read", "analytics:read"},
    SUPPLIER: {"supplier:portal"},            # people outside the company; each login belongs to one supplier
}
