# Datasets used in SupplySense

Checked against the code and data files on 2027-01-01.

## Short answer

- **The application holds two prepared companies.** The demo company is fully synthetic. The M5 company has **real sales from
  the uploaded M5 dataset**, with synthetic stock and suppliers.
- **The data pipeline uses the uploaded datasets too.** M5 was used to train and test a forecasting model there.
  Favorita and Olist were cleaned and prepared, and Favorita was also explored in a notebook, but no model was trained on them.
- **Online Retail II was not used**, because its download is incomplete.

## Which dataset was used where

| Dataset | Where it came from | Used for | Model trained? | In the application? |
|---|---|---|---|---|
| M5 Forecasting (Walmart, USA) | Uploaded (`archive.zip`) | Cleaning, exploration, forecast baseline on store CA_1 | **Yes**, in the pipeline and in the application | **Yes**, part of it: the M5 company |
| Favorita Store Sales (Ecuador) | Uploaded (`store-sales-time-series-forecasting.zip`) | Cleaning, exploration, prepared daily table | No | No |
| Olist E-Commerce (Brazil) | Uploaded (`archive (2).zip`) | Cleaning, prepared delivery-delay table | No | No |
| DataCo Smart Supply Chain | Downloaded from Kaggle by the pipeline | Cleaning, exploration, prepared delivery-delay table | No | No |
| Open-Meteo weather (Indian cities) | Downloaded by the pipeline | Downloaded only | No | No |
| Indian festival calendar | Python `holidays` library | Festival demand in the synthetic data; festival suggestions in the application | No | **Yes**, calculated from the library |
| **Synthetic distributor** | `scripts/generate_synthetic_data.py` | **All records of the demo company** | **Yes**, the application's own forecasts | **Yes** |
| UCI Online Retail II | Incomplete download | Not used | No | No |
| OpenStreetMap roads | Not downloaded | Not used; distances are estimates | No | No |

Two files in the project folder are not used by any code:

- `Unconfirmed 246429.crdownload`: the unfinished Online Retail II download. It cannot be opened.
- `open-meteo-52.55N13.41E38m.csv`: weather for Berlin, Germany, so it does not fit the Indian demo cities.

## Size of the data

| Dataset | Rows after cleaning or preparation |
|---|---|
| M5 | 30,490 product-store series; 59,181,090 daily rows |
| Favorita | 3,000,888 training rows |
| Olist | 99,441 orders; 96,470 delivered orders prepared for delay analysis |
| DataCo | 180,519 order items; 62,897 orders prepared for delay analysis |
| Synthetic demo | 4,184 sales orders; 141,105 order lines |

## The synthetic demo company

- 3 warehouses (Hyderabad Hub, Secunderabad Depot, Warangal Warehouse), 40 retailers, 120 products, 10 suppliers, 9 vehicles, 12 drivers.
- One year, 1 January to 31 December 2026. Random seed 42, so it can be generated again.
- Product, shop, supplier and driver names look realistic but are made up from generic words (`supplysense/demo_names.py`). No brand
  or real business is meant. The notice at the top of the application says that the data is synthetic.
- Until 2027-01-01 the names began with `SYNTHETIC` and two warehouses were in Bengaluru and Pune. In the existing company the names
  were replaced and those warehouses and shops moved to Telangana with their distances kept. Orders, stock and quantities were not changed.
- Names, prices, GST rates, costs, lead times and demand are assumptions, set in `config/synthetic.yaml`.
- On 2027-01-01, 12 purchase orders, 5 stock transfers, 34 sales orders and 9 delivery routes were added for demonstration.
  They are synthetic too. The sales orders have a reference starting with `DEMO-`.

## The M5 company in the application

Loaded by `backend/scripts/seed_m5.py`. Sign-in details: `~/.supplysense/m5_login`.

| Part | Real or not |
|---|---|
| 200 products, 3 stores (CA_1, TX_1, WI_1), units sold per day | **Real**, from M5: 178,266 order lines, 604,589 units |
| Selling prices | Real, converted at an assumed fixed 66 rupees per US dollar |
| Dates | Real days 2014-05-26 to 2016-05-22, **moved forward by 553 weeks** to end on 2026-12-27. Weekdays stay correct, seasons and holidays do not. The order reference holds the original date |
| Purchase costs (75% of the price), suppliers, lead times, stock, warehouse capacity | **SYNTHETIC** |
| Vehicles, drivers, delivery routes, store locations, product weights | Not in M5, left empty |

The products are a random sample (seed 42) with the same share of every department as in M5. Each store is its own stock
location, and its shoppers are one "retailer". One order is all sales of a store on one day. All order lines were compared with
the raw M5 files: quantities are identical and prices agree after conversion.

The company is marked synthetic in the application because part of it is, so the yellow notice also appears above the real sales.

## Why the other uploaded datasets are not in the application

The application needs linked records of one distributor: products, batches and expiry, stock, suppliers with lead times,
purchase orders, retailers with locations, vehicles and drivers. None of the public datasets has all of these. They also come
from different companies and countries, so joining them would create relationships that do not exist.

## Results that can be quoted

**On real data (M5, store CA_1, 3,049 products, test period 25 April to 22 May 2016):**

- LightGBM (calibrated) had an 8.6% lower quantile forecast error (pinball loss) than the weekday baseline, and 3.4% lower
  than the recent 56-day baseline.
- Its average miss (WAPE) was 69.9%, against 86.8% for the seasonal naive method. About half of the product-days had no sales.
- This is one US store and one 28-day period. It does not show accuracy for Indian shops.

**On real data in the application (M5 company, 200 products in 3 stores, newest 28 days: 25 April to 22 May 2016):** the daily
LightGBM forecast had an average miss (WAPE) of 69.5%, against 83.3% for the seasonal naive method. Profit, stock, risks and order
recommendations of this company depend on synthetic costs, stock and lead times, so do not quote them.

**On synthetic data (the demo company):** sales, profit, forecast accuracy, route costs and service levels
show that the software works. They are not evidence of real business results.

## Sources and licences

| Dataset | Source | Licence |
|---|---|---|
| M5 | https://www.kaggle.com/competitions/m5-forecasting-accuracy/data | Kaggle competition rules |
| Favorita | https://www.kaggle.com/competitions/store-sales-time-series-forecasting/data | Kaggle competition rules |
| Olist | https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce | CC BY-NC-SA 4.0 (non-commercial) |
| DataCo | https://www.kaggle.com/datasets/shashwatwork/dataco-smart-supply-chain-for-big-data-analysis | CC0, as declared on Kaggle |
| Open-Meteo | https://open-meteo.com/en/docs/historical-weather-api | CC BY 4.0 |
| `holidays` library | Python package | MIT |

The uploaded files were not checked against the original Kaggle files, so their origin is recorded as "not verified".

More detail: [dataset catalog](DATASET_CATALOG.md), [limitations](DATA_LIMITATIONS.md), [forecast baseline](FORECAST_BASELINE.md).
