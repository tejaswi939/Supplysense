# Data pipeline (section for the SupplySense master specification)

No master specification file was found in this folder, so this section stands alone until it is merged.

```text
Kaggle / UCI / Open-Meteo -> data/raw -> validate -> clean -> data/processed/<dataset>/model   (method testing)
config/synthetic.yaml     -> data/synthetic/<run> --+
CSV, Excel, REST, ERP, POS, WMS, manual entry ------+-> same validation -> DuckDB workspace -> application
```

## How each module uses the data

| SupplySense module | Input |
|---|---|
| P10/P50/P90 forecasting, intermittent demand | `m5/model/daily`, `m5/model/demand_classes`; check on `favorita/model/daily` |
| Seasonal index, safety stock, reorder points | Workspace tables `sales_order_lines`, `inventory_transactions`, `supplier_contracts` |
| Price and promotion effect | M5 prices, Favorita `onpromotion` |
| Delivery delay risk | `dataco/model/delay_features` |
| Vehicle routing | Workspace tables `vehicles`, `retailers` (time windows), `sales_orders`; distances from `supplysense/distance.py` until OpenStreetMap is added |
| Replay simulator | M5 test period, or a synthetic workspace |

## Decisions

- **Workspaces.** Each company, and the demo, is a separate DuckDB schema with the same tables
  (`supplysense/schema.py`). The application takes a workspace name, so moving from demo to company data changes one
  setting. Synthetic and company data cannot enter the same workspace.
- **Rejected rows are kept** in `<workspace>._rejected` with reasons. Every import is logged in `_imports`, runs as
  one transaction and can be repeated safely.
- **Unmet demand** is visible as `qty_fulfilled < qty_ordered`. A POS import cannot show it, because it records only
  what was sold.
- **Memory.** M5 is unpivoted one store at a time, with DuckDB limited to 2 GB (`config/datasets.yaml`).
- **pyarrow is not used.** Windows Application Control blocks it on the development laptop; DuckDB writes the Parquet.

## Change needed in the abstract

The abstract says DataCo is used "for lead times and delivery delays". DataCo has no supplier lead times, so it can
support only the delivery-delay part.
