# Architecture

```mermaid
flowchart LR
  B[Browser: React] -->|/api, same origin| A[FastAPI]
  A --> P[(PostgreSQL: business records)]
  D[Data pipeline] --> K[(DuckDB and Parquet: public and synthetic datasets)]
  K -->|seed_demo.py, synthetic only| P
  K --> M[M5 forecast experiment]
  A -->|background task| F[Forecast training]
  F --> P
```

| Folder | Purpose |
|---|---|
| `backend/app/api` | HTTP endpoints, input validation, permission checks |
| `backend/app/services` | Business rules, independent of HTTP |
| `backend/app/models` | Tables: `identity`, `catalog`, `operations` |
| `backend/app/core` | Settings, database session, security, errors, logging, roles |
| `backend/alembic` | Migrations |
| `docker`, `docker-compose.yml` | Images for the API, the web server and the demo data |
| `frontend/src` | `lib` (API client, sign-in), `components`, `pages` |
| `supplysense`, `scripts`, `config` | Data pipeline and forecasting |

## Rules the design enforces

- **Companies are separated by the database.** Business rows carry `company_id`, and foreign keys include it, so a row
  cannot point at another company's warehouse or product. Queries must still filter by company; tests cover this.
- **Stock changes only through `inventory_transactions`.** A trigger applies each movement to `warehouse_inventory` in the
  same transaction. Direct edits are refused, stock cannot go below zero, and history cannot be changed or deleted. This
  guards against application mistakes, not against someone with full control of the database.
- **An order moves in fixed steps**: draft, confirmed (stock reserved, earliest expiry first, never expired batches),
  dispatched (stock leaves), delivered, or cancelled (stock comes back). Steps lock the order, then stock rows in id order,
  so parallel users cannot oversell. What was ordered but not supplied is kept as unmet demand for forecasting.
- **Purchase orders and transfers** use the same ledger, lock order (document, warehouse, stock rows by id) and batch rules
  as sales. A delivery sent twice is booked once.
- **Recommendations are only proposals.** `services/replenishment.py` explains the formula; `plan` is free of database code.
  Space and budget go to the most urgent products first; what does not fit is stored as postponed. Scarce stock is shared so
  that every warehouse lasts equally long. Each one stores its inputs. Open and draft documents count as stock on the way, so nothing is ordered twice.
- **Delivery routes.** `services/routing.py` is the optimiser (OR-Tools) without database code; `services/delivery.py` saves its
  plans and moves orders and stock. The plan is computed without locks, then the inputs are read again under a lock, and the
  plan is refused if anything changed. Route steps queue per warehouse, then lock orders by id, then stock rows by id.
- **Distances.** `services/roads.py` asks an OSRM server for all distances of a plan at once. If it is missing or one answer is,
  the whole plan uses estimates, so the two are never mixed, and every route records which kind it has.
- **Imports save a whole file or nothing.** The preview runs the same code and then undoes it. Imported past sales are
  marked `import` and never change current stock.
- **Forecasts are tested before they are shown.** `services/forecasting.py` holds the methods (arrays only) and
  `services/forecast_runs.py` the history, training and storage. Mean demand is chosen by squared error, the band by pinball
  loss, and the newest test only checks the choice. One run per company and grain at a time; percentiles are never added up.
- **Events change a forecast only by the percentage a user enters** (`services/events.py`). What earlier events did is measured
  against the same weekdays around them and shown as a hint; it is never applied by itself.
- **Ordering rules are compared, not claimed.** `services/policy.py` runs both rules on the same past demand with the same
  suppliers and random delivery times. Neither rule sees the future.
- **Risks are checked by a timer** in the API process (`services/timer.py`). A row lock per company keeps several processes from
  doing the same work.
- **Costs** (purchase cost, unit cost) are sent only to roles with `analytics:read`.
- **One request is one database transaction**, committed before the response is sent.
- **Actual and synthetic data stay apart.** Each company is `actual` or `synthetic`; synthetic ones always show a banner.
- **Sessions.** The access token lasts 15 minutes and is kept in memory. The refresh token is an HttpOnly cookie that works
  once; using a stolen copy ends that login. Changing a role or password ends the user's sessions.
- **Roles**: Owner, Planner, Sales, Warehouse, Viewer, Supplier. Permissions are defined in `backend/app/core/permissions.py`.
- **Suppliers are outsiders.** Their role has one permission, `supplier:portal`, and each login belongs to one supplier. They use
  separate endpoints (`api/supplier_portal.py`); a test calls every other endpoint and expects a refusal. The date a supplier
  promises is stored beside the expected date, never in it, because lateness is measured by the expected date.

## Choices forced by the development laptop

| Wanted | Problem | Used instead |
|---|---|---|
| Installed PostgreSQL | No administrator rights | Portable PostgreSQL 17 |
| psycopg | DLL blocked by Windows policy | pg8000 (pure Python) |
| scikit-learn, statsmodels | DLLs blocked | LightGBM, and own exponential smoothing, Croston and TSB |
| pyarrow | DLL blocked | DuckDB writes Parquet |

## Figures, alerts and answers

- One calculation per figure. `services/performance.py` (stock, suppliers, warehouses, deliveries), `services/replenishment.py`,
  `api/sales.py` and `api/profit.py` hold them; the dashboard, the reports, the alerts and the assistant only call them.
- A value the data cannot support is null and shown as "Not known", never as zero.
- Profit is net revenue less goods cost, delivery cost and stock losses. Sales without a known goods cost stay outside.
- An alert has a key per risk. A check adds, updates and closes alerts by that key; a check that could not run closes nothing.
- The assistant has no free SQL and no language model. Patterns choose one of the calculations above, after a permission check.

## With Docker

```mermaid
flowchart LR
  U[Browser] -->|port 8080| W[web: nginx, built frontend]
  W -->|/api| A[api: migrations, then FastAPI]
  A --> D[(db: PostgreSQL, volume)]
  A -.->|optional| O[osrm: road distances]
```

Only the web server is reachable from outside, by default only from the same computer. The application's database account has no
administrator rights, and the containers of the API and the web server do not run as root.
