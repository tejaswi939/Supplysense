# Installation

Two ways: **Docker** to use the application, or **a development setup** to change it ([README](../README.md#develop)).

## With Docker

Needs Docker with Compose (on Windows and Mac: Docker Desktop), 4 GB of free memory and about 6 GB of disk space.
Run everything in the project folder.

**1. Create the secrets.** This writes random passwords into `.env`, and never changes a file that exists.

```powershell
python docker/make_env.py
# without Python on the computer:
docker run --rm -v "${PWD}:/app" -w /app python:3.13-slim python docker/make_env.py
```

Keep a copy of `.env` in a safe place. Never commit it.

**2. Start.**

```powershell
docker compose up -d --build
```

The first start takes some minutes. Then open http://localhost:8080 and register your company.

**3. Close the registration** once your company exists: set `SUPPLYSENSE_ALLOW_REGISTRATION=false` in `.env` and run
`docker compose up -d`. You add colleagues in Settings.

**Demo company** (optional, SYNTHETIC data, a year of sales):

```powershell
docker compose run --rm demo
```

Sign in as `owner@demo.supplysense.example` with `SUPPLYSENSE_DEMO_PASSWORD` from `.env`. Do this only on a computer of your own.

## Everyday commands

| Task | Command |
|---|---|
| Is everything running? | `docker compose ps` |
| Messages of the application | `docker compose logs api --tail 100` |
| Stop, keeping all data | `docker compose down` |
| Update | make a backup, `git pull`, `docker compose up -d --build` |

The database is changed to the new version automatically at the start.
**`docker compose down -v` deletes all data.**

## Backup and restore

```powershell
docker compose exec db pg_dump -U postgres -Fc -f /tmp/backup supplysense
docker compose cp db:/tmp/backup ./supplysense.backup
```

Copy the file to another computer or disk. To restore, which replaces everything in the database:

```powershell
docker compose stop web api
docker compose cp ./supplysense.backup db:/tmp/backup
docker compose exec db pg_restore -U postgres --clean --if-exists --single-transaction -d supplysense /tmp/backup
docker compose up -d
```

## Settings

In `.env`, followed by `docker compose up -d`:

| Setting | Meaning |
|---|---|
| `SUPPLYSENSE_PORT` | Port on this computer, normally 8080 |
| `SUPPLYSENSE_BIND` | `127.0.0.1`: only this computer. `0.0.0.0`: also others, see below |
| `SUPPLYSENSE_ALLOW_REGISTRATION` | Whether new companies can register |
| `SUPPLYSENSE_ALERT_MINUTES` | How often risks are checked automatically; 0 switches it off |
| `SUPPLYSENSE_OSRM_URL` | Server for road distances, see below |

The database passwords are set when the database is first created. Changing them in `.env` later does not change them there.

## Use by several people

Put a proxy with HTTPS (Caddy, nginx, Traefik) in front of the port. Over plain http nobody stays signed in, except on
`localhost`, because the session cookie is sent only over secure connections. There is no limit on sign-in attempts per network
address, only per account, so keep the application inside your own network or VPN.

## Road distances

Without this, distances are estimates from coordinates and are labelled so. With a map of your region, routes use real roads. The
map stays on your computer; no address leaves it.

1. Download the region as `.osm.pbf`, for India from https://download.geofabrik.de/asia/india.html, and save it as
   `data/external/osrm/map.osm.pbf`.
2. Prepare it. This needs a lot of memory: for a zone of India several times the size of the file.

   ```powershell
   $osrm = "run", "--rm", "-v", "${PWD}/data/external/osrm:/data", "ghcr.io/project-osrm/osrm-backend:v6.0.0"
   docker @osrm osrm-extract -p /opt/car.lua /data/map.osm.pbf
   docker @osrm osrm-partition /data/map.osrm
   docker @osrm osrm-customize /data/map.osrm
   ```
3. Set `SUPPLYSENSE_OSRM_URL=http://osrm:5000` in `.env` and start with `docker compose --profile roads up -d`.

If the server does not answer, or a place is more than 5 km from any road on its map, that plan uses estimates. Each route says
which kind it has.

"Show streets" on a route loads the background map from openstreetmap.org. That is off until a user chooses it.

## Problems

| What you see | What to do |
|---|---|
| `create .env first` | Step 1 |
| `port is already allocated` | Choose another `SUPPLYSENSE_PORT` |
| `api` is not healthy | `docker compose logs api` says why |
| `password authentication failed` | `.env` is not the one the database was created with. Put the old one back |
| Development on Windows: LightGBM does not load, `vcomp140.dll` is missing | Install the Microsoft Visual C++ Redistributable (x64) |
