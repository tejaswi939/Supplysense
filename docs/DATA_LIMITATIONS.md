# Data limitations

Read this before quoting any number from SupplySense.

## What the data cannot tell you

| Topic | Limit | What we do |
|---|---|---|
| Stockouts | M5 and Favorita have no stock levels. A zero may be no demand, no stock or not listed. | Zeros are kept. M5 rows get `is_listed` (a price exists that week). No stockout is inferred. |
| Lead time | No public dataset here has supplier lead times. DataCo shipping days run from warehouse to customer. | Supplier lead times exist only in synthetic or company data. |
| Indian demand | M5 is from the US, Favorita from Ecuador, DataCo from a global seller. | Used to test methods only. Festival uplifts in the demo are assumptions. |
| Price effect | Price moves together with promotions and seasons. | The notebooks call it an association, not elasticity. |
| Elasticity from M5 | Item-level price slopes are very noisy: the middle half runs from about -3.2 to +1.3. | Do not use single-item slopes for decisions; pool items and control for season. |
| Favorita promotions | Recorded only from 1 April 2014, while sales grew every year. | Use rows with `promotion_recorded`; compare within the same store, family and month. |
| Delay prediction | In DataCo, lateness is almost fully set by shipping mode. | Compare any model with a shipping-mode lookup before claiming value. |
| DataCo after October 2017 | Orders change from about 3 lines to 1. | Report validation and test scores separately. |
| Road distance | Great-circle distance x 1.3. | Every value carries `distance_method` ending in `ESTIMATE`. |
| Festival dates | Lunar dates can shift by a day. Ramadan start is approximated. | `is_estimated` flag; check the state gazette. |

## Synthetic data

Everything in `data/synthetic` and in workspaces of class `synthetic` is invented, including names, prices, GST
rates, fuel prices, costs, lead times and demand. Good results on it show that the software works. They do not show
business benefit, savings or forecast accuracy.

The default run covers one year, so it cannot teach a model yearly seasonality. Raise `period.days` for that.

## Rules for reported results

- Split by date only. Test on the last period, once.
- Fit encoders, scalers, demand classes and thresholds on training days only.
- State the dataset, split and baseline beside every metric.
- Never join two companies' data. Each has its own workspace.
