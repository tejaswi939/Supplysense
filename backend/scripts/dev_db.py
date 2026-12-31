"""Local PostgreSQL without administrator rights. Everything lives in ~/.supplysense, outside OneDrive.

    python backend/scripts/dev_db.py start     # first run also creates the cluster, databases and secrets
    python backend/scripts/dev_db.py stop | status
"""
import os
import secrets
import subprocess
import sys
from pathlib import Path

import pg8000.dbapi as pg

HOME = Path(os.environ.get("SUPPLYSENSE_HOME", Path.home() / ".supplysense"))
BIN, DATA, LOG = HOME / "pgsql" / "bin", HOME / "pgdata", HOME / "postgres.log"
ENV, ADMIN = HOME / "backend.env", HOME / "postgres_admin_password"
PORT = int(os.environ.get("SUPPLYSENSE_PG_PORT", "5433"))
QUIET = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def exe(name: str) -> str:
    path = BIN / (name + (".exe" if os.name == "nt" else ""))
    if not path.exists():
        sys.exit(f"PostgreSQL binaries are missing at {BIN}. See README, section 'PostgreSQL'.")
    return str(path)


def running() -> bool:
    return DATA.exists() and subprocess.run([exe("pg_ctl"), "-D", str(DATA), "status"], **QUIET).returncode == 0


def init() -> None:
    if ENV.exists():
        sys.exit(f"{ENV} exists but {DATA} does not. Move the old env file away first.")
    HOME.mkdir(parents=True, exist_ok=True)
    ADMIN.write_text(secrets.token_urlsafe(24))
    r = subprocess.run([exe("initdb"), "-D", str(DATA), "-U", "postgres", "--pwfile", str(ADMIN), "-A", "scram-sha-256",
                        "-E", "UTF8", "--locale-provider=builtin",
                        "--builtin-locale=C.UTF-8", "--locale=C"], capture_output=True, text=True)
    if r.returncode:
        sys.exit("initdb failed:\n" + r.stderr)
    with open(DATA / "postgresql.conf", "a") as f:
        f.write(f"\n# SupplySense\nlisten_addresses = 'localhost'\nport = {PORT}\nshared_buffers = 128MB\ntimezone = 'UTC'\n")


def create_databases() -> None:
    password = secrets.token_urlsafe(24)
    con = pg.connect("postgres", host="localhost", port=PORT, database="postgres", password=ADMIN.read_text())
    con.autocommit = True
    cur = con.cursor()
    cur.execute(f"CREATE ROLE supplysense LOGIN PASSWORD '{password}' NOSUPERUSER NOCREATEDB NOCREATEROLE")
    con.close()
    url = f"postgresql+pg8000://supplysense:{password}@localhost:{PORT}/supplysense"
    ENV.write_text(f"SUPPLYSENSE_DATABASE_URL={url}\nSUPPLYSENSE_TEST_DATABASE_URL={url}_test\n"
                   f"SUPPLYSENSE_JWT_SECRET={secrets.token_urlsafe(48)}\n")
    print(f"Databases created. Settings and secrets: {ENV}")


def add_missing_databases() -> None:
    """The application database, and one test database per parallel test worker."""
    con = pg.connect("postgres", host="localhost", port=PORT, database="postgres", password=ADMIN.read_text())
    con.autocommit = True
    cur = con.cursor()
    cur.execute("SELECT datname FROM pg_database")
    have = {r[0] for r in cur.fetchall()}
    for name in ("supplysense", "supplysense_test", *(f"supplysense_test_gw{n}" for n in range(4))):
        if name not in have:
            cur.execute(f"CREATE DATABASE {name} OWNER supplysense")
            cur.execute(f"REVOKE CONNECT ON DATABASE {name} FROM PUBLIC")
    con.close()


def start() -> None:
    fresh = not DATA.exists()
    if fresh:
        init()
    if not running():
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        r = subprocess.run([exe("pg_ctl"), "-D", str(DATA), "-l", str(LOG), "-w", "-t", "30", "start"],
                           creationflags=flags, **QUIET)
        if r.returncode:
            sys.exit(f"PostgreSQL did not start. See {LOG}")
    if fresh or not ENV.exists():
        create_databases()
    add_missing_databases()
    print(f"PostgreSQL is running on localhost:{PORT}")


def stop() -> None:
    if running():
        subprocess.run([exe("pg_ctl"), "-D", str(DATA), "-m", "fast", "-w", "stop"], check=True, **QUIET)
    print("PostgreSQL is stopped")


if __name__ == "__main__":
    actions = {"start": start, "stop": stop, "status": lambda: print("running" if running() else "stopped")}
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        sys.exit(__doc__)
    actions[sys.argv[1]]()
