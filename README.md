# SupplySense

Demand forecasting, inventory and logistics for FMCG distributors. Author: [tejaswi939](https://github.com/tejaswi939).

- [docs/INSTALL.md](docs/INSTALL.md): installation, updates, backups, road distances
- [DEVELOPMENT_PROGRESS.md](DEVELOPMENT_PROGRESS.md): what works, what was tested, known limitations
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how it is put together

## Use it

With Docker running, in this folder:

```powershell
python docker/make_env.py                          # random passwords in .env
docker compose up -d --build                       # then open http://localhost:8080
docker compose run --rm demo                       # optional: a demo company with synthetic data
```

## Develop

First time only (Python 3.13, Node 22, PostgreSQL as described below):

```powershell
py -3.13 -m venv $HOME\.venvs\supplysense
& $HOME\.venvs\supplysense\Scripts\Activate.ps1
pip install -r requirements.txt -r backend/requirements-dev.txt
npm --prefix frontend install
python backend/scripts/dev_db.py start             # creates databases, and secrets in ~/.supplysense/backend.env
cd backend; alembic upgrade head; cd ..
# optional demo company with a year of sales; choose a start date one year ago
python scripts/generate_synthetic_data.py --name app_demo --set period.start=2026-01-01
python backend/scripts/seed_demo.py                # sign-in details in ~/.supplysense/demo_login
```

Every time, with the environment activated:

```powershell
python backend/scripts/dev_db.py start             # stop | status
cd backend; alembic upgrade head; cd ..            # after updating the code
cd backend; uvicorn app.main:app --port 8000       # terminal 1
npm --prefix frontend run dev                      # terminal 2, then open http://localhost:5173
```

API documentation: http://127.0.0.1:8000/api/docs

Tests: `cd backend; pytest` (needs the database), `npm --prefix frontend test`, `npm --prefix frontend run e2e` (a real
browser on the test database; needs Chrome or Edge), and `pytest` in this folder for the data pipeline.

CSV and Excel imports: open "Import data" in the application. It lists the columns and offers a template for each kind.

On a fresh Windows, LightGBM also needs the Microsoft Visual C++ Redistributable (x64). Without it: `vcomp140.dll` is missing.

Settings are environment variables or lines in `~/.supplysense/backend.env`; `backend/app/core/config.py` lists them.

## PostgreSQL

`dev_db.py` uses portable PostgreSQL 17.12 on port 5433, so no administrator rights are needed. To set it up on another
Windows computer:

1. Download
   https://repo1.maven.org/maven2/io/zonky/test/postgres/embedded-postgres-binaries-windows-amd64/17.12.0/embedded-postgres-binaries-windows-amd64-17.12.0.jar
2. Check it with `Get-FileHash`. SHA-256: `bebadbe868ed53adb1c12033a381e41005915205ea9fedaa2349f5467fa7016b`
3. It is a zip that contains one `.txz` file. Unpack that with `tar -xf` into `~/.supplysense/pgsql`, so that
   `~/.supplysense/pgsql/bin/postgres.exe` exists.

To use another PostgreSQL server (version 15 or newer), set `SUPPLYSENSE_DATABASE_URL`
(`postgresql+pg8000://user:password@host:port/name`) and `SUPPLYSENSE_JWT_SECRET` (32 or more characters) as environment
variables, and run `alembic upgrade head`.

## Data pipeline

Setup (Python 3.13; the environment is kept outside the project):

```powershell
py -3.13 -m venv $HOME\.venvs\supplysense
& $HOME\.venvs\supplysense\Scripts\Activate.ps1
pip install -r requirements.txt
```

Run in order:

```powershell
python scripts/download_datasets.py            # M5 and Favorita need a Kaggle login; the script says how
# or, for zips you downloaded yourself:  python scripts/download_datasets.py --archives <folder>
python scripts/validate_datasets.py
python scripts/clean_datasets.py
python scripts/preprocess_datasets.py          # while developing: m5 --m5-stores CA_1 --m5-max-items 200
python scripts/generate_synthetic_data.py      # sizes: --set counts.retailers=200 --set counts.vehicles=30
python scripts/import_business_data.py --synthetic demo
python scripts/validate_datasets.py            # now also checks the loaded demo
python scripts/train_baseline.py                # P10/P50/P90 on one M5 store, about a minute
python scripts/build_docs.py
pytest
```

Company data: see `python scripts/import_business_data.py --help`. Column mappings are in `config/import_profiles`.

Set `SUPPLYSENSE_DATA_DIR` to keep the data in another folder. Raw DataCo files contain customer names and
addresses: do not share `data/raw`.

Docs: [catalog](docs/DATASET_CATALOG.md), [dictionary](docs/DATA_DICTIONARY.md),
[quality](docs/DATA_QUALITY_REPORT.md), [limitations](docs/DATA_LIMITATIONS.md), [pipeline](docs/DATA_PIPELINE.md),
[forecast baseline](docs/FORECAST_BASELINE.md)
