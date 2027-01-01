# Development progress

Last updated: 2027-01-01

| Phase | State |
|---|---|
| Datasets and first forecast baseline | Done, except Online Retail (download incomplete) |
| 1. Foundation: database, sign-in, application shell | Done |
| 2. Business operations: records, stock, orders, analysis, imports | Done |
| 3. Demand forecasting: history, methods, tests on past periods, forecast page | Done |
| 4. Replenishment: purchase orders, stock transfers, order recommendations | Done |
| 5. Logistics: vehicles, drivers, delivery routes | Done |
| 6. Costs and profit | Done |
| 7. Assistant | Done |
| 8. Missing parts of the master prompt, Docker, installation guide | Done |

The sections below describe each phase as it was when it ended. Phase 8 removed some of the limitations listed there.

## Interface and demo data (after phase 8)

Changed: forecast chart (15% free space at the top, legend, P50 line for one product), coloured labels, stock report (fixed column
names, search, sorting, CSV export), suggested questions, "Create PO" from an answer, grouped menu, realistic demo names.

- The stock report API has one new optional parameter, `limit` (default 500 as before, at most 5,000).
- P50 and P10 to P90 exist for one product in one warehouse only. For several products the chart shows the average forecast.

Tests on 2027-01-01: backend 250, frontend 72, data pipeline 48, and the end-to-end run in a real browser.

## Supplier login (after phase 8)

Works: the role Supplier. An owner adds a login in Settings and chooses its supplier. The supplier sees "My orders": the orders
placed with them, with products and prices, and confirms or changes the delivery date. The purchase order shows that date beside
the expected one. Every confirmation is in the audit log.

Tests on 2027-01-01: backend 250, frontend 60, data pipeline 46, and the end-to-end run in a real browser.

Limitations:

- Nothing is sent to the supplier. They see new orders when they sign in.
- The promised date is information only: recommendations and the lateness of a supplier use the expected date.
- An order that is cancelled before the supplier confirmed it disappears from their list.
- A supplier cannot decline an order, change quantities or write a message.

## Phase 8

Added:

- **Replenishment**: a budget, free warehouse space, fair sharing of scarce stock, transfers from several warehouses, and supplier
  reliability (late and damaged deliveries) in the choice. What does not fit is listed as postponed with the reason.
- **Forecast**: festivals and promotions with the change you expect, what earlier ones did, weekday and monthly pattern, and
  labels for trend and demand type.
- **Costs**: orders placed, ordering cost and missed sales, shown beside the profit and not mixed into it.
- **Compare ordering rules** (Reports): today's rule and the one of the Replenishment page on the same past demand.
- **Routes**: a map, and road distances from an OSRM server of your own.
- **Risks** are checked automatically every hour.
- **Docker** and [docs/INSTALL.md](docs/INSTALL.md).

Tests on 2027-01-01: backend 241, frontend 55, data pipeline 46, and the end-to-end run in a real browser. The same browser run
passed against the Docker containers, on Windows with Docker Desktop. Also tried there: demo company, forecast, backup, deleting
everything, restore, and road distances from a real OSRM server with a small map (Monaco). A map of India was not tried.

Response times on the demo company: every page under 0.6 s, comparing ordering rules 3 s.

Comparison on the demo company (SYNTHETIC, 180 days, 20 runs with random delivery times). It says nothing about a real business:

| | Rule: below 7 days, fill to 30 | Replenishment page |
|---|---|---|
| Demand supplied | 82.8% | 99.3% |
| Average stock | ₹65.1 lakh | ₹91.0 lakh |
| Total cost | Not known, the demo has no cost per order | Not known |

| Error | Cause and fix |
|---|---|
| The readiness check failed after migration 0006 | It called Alembic while being loaded; now only while it runs |
| A fresh installation was impossible | `ortools` was misspelled and `python-multipart` missing in the requirements; found by building the images |
| LightGBM did not load on the laptop | `vcomp140.dll` had disappeared with an uninstalled Visual C++ runtime; see docs/INSTALL.md |
| Old recommendations could be clicked while new ones loaded | The buttons now wait for the new list |

Limitations:

- An event changes the forecast only by the percentage you enter, and only if it starts after the last day with sales.
- The comparison of ordering rules uses averages of the last 28 days, not the forecast, because past forecasts are not stored.
- The map connects the stops with straight lines, also when the distance follows the roads. Traffic is not included.
- Risks are shown in the application, not sent by e-mail. No e-mail service is connected, so there is also no "forgot password".
- The forecast is still updated by hand.
- No limit on sign-in attempts per network address. Use it inside your own network or VPN, behind HTTPS.
- DuckDB is used only in the data pipeline; Statsmodels and Geopy are not used. PostgreSQL and our own formulas do that work.

## Phase 7

Works: "Ask a question" answers 17 kinds of questions about stock, reordering, expiry, suppliers, purchase orders, routes,
vehicles, demand, sales and profit. Names of products, warehouses, categories, retailers and suppliers and common periods narrow
the answer. Each answer says what it covers, how it was calculated and which words were not used. Roles see only what the pages
would show them. Rules: `backend/app/services/assistant.py`.

Tests on 2027-01-01: backend 209, frontend 47, and the end-to-end run in a real browser. Five answers for the demo company were
also compared with separately written SQL; that found one error (a fall of exactly 20% was not listed), now fixed.

Limitations:

- No language model. Word patterns choose a fixed calculation, so it understands English questions of these kinds only.
- Questions that exclude something, compare two things or ask for reasons are refused.
- Earlier questions are not remembered, and the conversation is gone when the page is left.

## Phase 6

Works: net revenue, goods cost, delivery cost, stock losses, profit before overheads and margin, by day, month, product,
category, retailer or warehouse, highest or lowest profit first; the value of the stock and its monthly holding cost per
warehouse; a list of products whose last purchase price differs from the recorded cost, corrected with one click. Only for
roles that may see costs. `backend/app/api/profit.py` starts with the exact definition.

Added after the master prompt (`docs/MASTER_PROMPT.md`) was compared with the code:

- Overview dashboard: sales, stock, risks, purchasing, deliveries and forecast error, with filters.
- Risks and alerts: running out, demand jump or fall, dead stock, overstock, expiry, late suppliers, warehouse space, unusual
  stock changes, late deliveries, overloaded vehicles. A check runs when someone chooses "Check now". One risk is one alert; it
  closes itself when the risk is gone. A check that cannot run says why and closes nothing. Rules: `backend/app/services/alerts.py`.
- Reports: age, reach, turns and best order size (EOQ) of the stock; lateness and damage per supplier; space and supply per warehouse.
- A route whose vehicle is overloaded with today's weights and limits cannot be sent.

Tests on 2027-01-01: backend 197, frontend 45, and the end-to-end run in a real browser. A full year of the demo company
(4,136 orders, 140,000 lines) takes 1.0 to 1.4 seconds.

Limitations:

- Goods cost is the product's purchase cost on the day the goods leave, not the price of the very batch that was sold.
- Sales without a known cost are left out of the profit and named. An estimate with today's cost is made only on request and
  is labelled. All past sales of the demo company are of this kind; the estimate gives a margin of 12.0% (SYNTHETIC).
- Delivery cost is the planned cost of a route. Real fuel receipts cannot be entered yet. Orders sent without a route have none.
- Rent, salaries and other overheads are not recorded. Holding cost is shown beside the profit, not inside it.
- Units that a supplier delivered damaged are not counted as a loss, because it is not known whether they were credited.

## Phase 5

Works: vehicles and drivers; planning confirmed orders into routes at the lowest cost within weight, volume, delivery windows,
working hours, trips per vehicle and free drivers; orders too large for one vehicle are split; every order left out has a
reason; sending a vehicle takes the stock out; each stop is recorded as delivered or not. Undelivered goods return to stock
and stay reserved for the next plan. While an order is on a route, only the route can change it.

Tests on 2027-01-01: backend 175, frontend 34, and the end-to-end run in a real browser, also on phone width.

Cost against the simple rule "largest vehicle first, always drive to the nearest shop" (demo company, SYNTHETIC, 31 warehouse
days from September to November 2026):

- 3.9% cheaper on the 27 days on which the simple rule also keeps windows, hours and two trips per vehicle. Never dearer there.
- No plan broke a limit. On 3 days not everything fitted, because the larger orders need more than the one 1.5 t vehicle.

Limitations:

- Distances are straight lines times 1.3, and times use one average speed. No road network and no traffic. Real road distances
  would need map data on this computer; an online service would receive the customers' locations.
- Fuel prices are typed in when planning, and the last ones are remembered.
- Planning runs up to 10 seconds. It finds good plans, not provably the best ones. At most 200 orders per plan.
- The order of stops cannot be changed by hand; an order can be taken off and the driver changed.
- The stock of a split order leaves with its first vehicle.
- Vehicles and drivers are entered by hand, not imported from a file.

## Phase 4

Works: purchase orders from draft to received, with part deliveries, several batches per product, damaged units and closing an
order whose rest will not come; stock transfers between warehouses, earliest expiry first; recommendations of what to buy or
transfer, each with its calculation, that become draft orders with one click. Nothing is sent to a supplier.

Tests on 2026-12-31: backend 153, frontend 28, data pipeline 46, and the end-to-end run in a real browser.

How often the order level would have covered the real demand until the next delivery (demo company, SYNTHETIC, 4 past
periods, LightGBM forecasts made without seeing them, review every 7 days):

| Target | Covered | Worst period |
|---|---|---|
| 90% | 85% | 69% |
| 95% | 91% | 80% |
| 98% | 95% | 87% |

So the target is somewhat optimistic, most of all when demand rises quickly, as before festivals. Safety stock from the
variation of past orders did better than safety stock from the P10 to P90 band (95% target: 91% against 88%).

Limitations:

- The forecast must be updated by hand before recommendations are calculated. Nothing runs on a schedule yet.
- Only the cheapest supplier with a known lead time is considered. Products without one are counted, not guessed.
- A transfer is recommended only if one warehouse can spare the whole quantity. Its duration and cost are not known, and are
  not shown.
- Free warehouse space is checked when goods arrive, not when they are recommended.
- A transfer is received in full. Losses on the way are recorded afterwards in Inventory.
- The demo company was loaded without its open purchase orders, so it recommends many orders at first (304 of 360).

## Phase 3

Works: daily (28 days ahead), weekly (8 weeks) and monthly (3 months) forecasts per product and warehouse, made in the
background from the orders in the database. Seasonal naive, recent average, exponential smoothing, Croston, TSB and LightGBM
are compared on past periods; the best expected demand and the best P10 to P90 band are stored and shown on "Demand forecast"
with their measured accuracy. The newest test period never influences the choice.

Tests on 2026-12-31: backend 130, frontend 23, data pipeline 46, and the end-to-end run in a real browser.

Demo company (SYNTHETIC, 360 series), scores on the newest test period. They say nothing about real shops:

| Forecast | Expected demand by | Average miss (WAPE) | Total | At or below P90 (target 90%) | Time |
|---|---|---|---|---|---|
| Daily | LightGBM | 64% | 13% too low | 90% | 49 s |
| Weekly | TSB | 25% | right | 84% | 20 s |
| Monthly | TSB | 14% | 9% too low | 72% | 3 s |

Limitations:

- Monthly P90 is too low (72% instead of 90%) with one year of history. Do not size safety stock with it.
- Festivals, planned offers and price changes are not used. One year holds each festival once, too little to test an effect.
- Demand is confirmed, dispatched and delivered orders. An order that stayed a draft or was cancelled because nothing was in
  stock is not counted, so demand during long shortages is still underestimated.
- The history ends with the last order before today. Whole days, weeks and months only.
- Needs 112 days, 28 weeks or 10 months of sales. LightGBM joins only when there is enough data for it.
- Daily, weekly and monthly forecasts are separate and do not add up to each other.
- Training runs inside the API process, one at a time. If the server stops, the run is given up after 30 minutes.

## Phase 2

Works: products, categories, warehouses, retailers, suppliers and supplier prices (add, edit, search, filter, switch off);
stock with batches, expiry, damage, corrections and capacity checks; sales orders from draft to delivery, with partial
supply, cancellation and returns; sales analysis by day, month, product, category, retailer and warehouse; CSV and Excel
import of products, retailers, suppliers, opening stock and past sales. The demo company has a year of synthetic sales.

Tests on 2026-12-31: backend 111, frontend 18, data pipeline 46, and one end-to-end run of the whole order flow in a real
browser. The analysis totals of the demo year equal an independent calculation from the source files.
Times measured on this laptop: analysis of 141,105 order lines 1.3 to 2.5 s; 20,000-row imports 9 s (products), 17 s (past
sales) and 23 s (opening stock).

| Error | Cause and fix |
|---|---|
| Queries over 5 s were reported as "database not reachable" | pg8000 applies its connect timeout to every query; now 60 s |
| First report after a large load took 46 s | PostgreSQL had no statistics yet; they are refreshed after each load |
| Large imports took over a minute | One savepoint per row; now saved in groups |
| Saving a form before its lists had loaded was blocked | The saved choice now stays selected while a list loads |
| Enter in a search box was ignored before results arrived | It now waits for the matching results |

Limitations:

- A product without a volume is not counted in warehouse space.
- Cancelled orders cannot be reopened, and a delivered order is corrected with a return.
- No printed invoices and no export of lists.

## Phase 1

Works: company registration, sign-in and sign-out, account lockout, 5 roles, users, business profile, audit log, live
record counts, health checks, synthetic demo company. All tables of the master prompt exist, but most have no screens or
endpoints yet.

Tests on 2026-12-31: backend 41 passed, frontend 9 passed, data pipeline 46 passed. Checked in a headless browser: sign-in,
wrong password, reload, invalid GSTIN, saving, audit log, phone width, sign-out. The database was stopped and restarted:
the API answered 503 and then recovered.

### Errors met and fixed

| Error | Cause and fix |
|---|---|
| `initdb: invalid locale name "C.UTF-8"` | Windows has no such locale; the built-in provider is used with `--locale=C` |
| Broken data rules came back as server errors | pg8000 reports them as `ProgrammingError`; now classified by SQLSTATE (409) |
| A failed commit could follow a "saved" response | FastAPI closes dependencies after responding; now `scope="function"` |

### Known limitations

- Registration does not verify email addresses, and there is no "forgot password". Both need an email service.
- The lockout is per account. There is no limit per network address, so do not put this on the internet yet.

## Next step

Try it with real data of one distributor: import products, retailers, suppliers, opening stock and at least 112 days of sales, then
compare the forecast's measured accuracy and the ordering rules with how the business works today.
