"""Download, extract, verify and register datasets.

    python scripts/download_datasets.py                     # mandatory datasets
    python scripts/download_datasets.py --include olist     # also an optional one
    python scripts/download_datasets.py --only dataco
    python scripts/download_datasets.py --archives DIR      # use zips you downloaded yourself; originals are kept
    python scripts/download_datasets.py --check             # environment and auth only
"""
from __future__ import annotations

import argparse
import csv
import os
import shutil
import subprocess
import sys
import sysconfig
import time
import zipfile
from pathlib import Path, PurePosixPath

import _bootstrap  # noqa: F401
import requests

from supplysense.common import (CONFIG, METADATA, RAW, base_metadata, environment, free_gb, load_yaml, now_iso,
                                read_metadata, registry, sha256, write_metadata)

KAGGLE_API = "https://www.kaggle.com/api/v1/datasets/download/"
AUTH_HELP = """\
Kaggle login is needed for: {names}
  1. Sign in at https://www.kaggle.com (verify your phone if Kaggle asks).
  2. Open each page, choose "Late Submission" or the Data tab, and accept the rules:
{links}
  3. Log in with ONE of these. Do not paste the token into chat or into project files.
     a. {kaggle} auth login
     b. Kaggle > Settings > API > create a token, then save it as the file Kaggle names
        (%USERPROFILE%\\.kaggle\\access_token or %USERPROFILE%\\.kaggle\\kaggle.json)
  4. Run again: python scripts/download_datasets.py"""


class Blocked(Exception):
    """Needs the user: authentication, competition rules or disk space."""


def kaggle_exe() -> str:
    exe = Path(sysconfig.get_path("scripts")) / ("kaggle.exe" if os.name == "nt" else "kaggle")
    return str(exe) if exe.exists() else (shutil.which("kaggle") or "kaggle")


def kaggle_auth() -> str | None:
    """Name of the configured credential source. Values are never read or printed."""
    if os.environ.get("KAGGLE_API_TOKEN"):
        return "KAGGLE_API_TOKEN"
    if os.environ.get("KAGGLE_USERNAME") and os.environ.get("KAGGLE_KEY"):
        return "KAGGLE_USERNAME/KAGGLE_KEY"
    folders = [Path(os.environ["KAGGLE_CONFIG_DIR"])] if os.environ.get("KAGGLE_CONFIG_DIR") else []
    folders.append(Path.home() / ".kaggle")
    for folder in folders:
        for f in ("access_token", "credentials.json", "kaggle.json"):
            if (folder / f).exists():
                return f"file {f}"
    return None


def online(url: str) -> bool:
    try:
        return requests.head(url, timeout=10, allow_redirects=True).status_code < 500
    except requests.RequestException:
        return False


def fetch(url: str, dest: Path, attempts: int = 4) -> None:
    """Stream to dest.part, resuming after interruptions, then rename."""
    part = dest.with_name(dest.name + ".part")
    for attempt in range(1, attempts + 1):
        have = part.stat().st_size if part.exists() else 0
        try:
            with requests.get(url, stream=True, timeout=(10, 60),
                              headers={"Range": f"bytes={have}-"} if have else {}) as r:
                if r.status_code in (401, 403):
                    raise Blocked(f"server answered {r.status_code}")
                if r.status_code == 416:      # stale .part: start over
                    part.unlink()
                    raise requests.RequestException("range not satisfiable")
                r.raise_for_status()
                resumed = r.status_code == 206
                expected = int(r.headers.get("Content-Length", 0)) + (have if resumed else 0)
                with open(part, "ab" if resumed else "wb") as f:
                    for chunk in r.iter_content(1 << 16):      # small, so a break loses little
                        f.write(chunk)
            if r.headers.get("Content-Length") and part.stat().st_size != expected:
                raise requests.RequestException("incomplete download")
            part.replace(dest)
            return
        except requests.RequestException as e:
            if attempt == attempts:
                raise
            print(f"    attempt {attempt} failed ({type(e).__name__}); resuming")
            time.sleep(2 ** attempt)


def fetch_competition(ref: str, folder: Path) -> Path:
    if not kaggle_auth():
        raise Blocked("Kaggle login is not configured")
    p = subprocess.run([kaggle_exe(), "competitions", "download", "-c", ref, "-p", str(folder)],
                       capture_output=True, text=True, timeout=3600)
    out = (p.stdout + p.stderr).lower()
    archive = folder / f"{ref}.zip"
    if p.returncode or not archive.exists():
        if "403" in out or "rules" in out:
            raise Blocked("competition rules are not accepted for this account")
        if "401" in out or "unauthor" in out or "authenticate" in out:
            raise Blocked("Kaggle rejected the login")
        raise RuntimeError(f"kaggle CLI failed with exit code {p.returncode}")
    return archive


def safe_extract(archive: Path, folder: Path, wanted: set[str]) -> list[str]:
    """Extract only expected files, flattened to basenames, so archive paths cannot escape the folder."""
    done = []
    with zipfile.ZipFile(archive) as z:
        bad = z.testzip()
        if bad:
            raise zipfile.BadZipFile(f"CRC error in {bad}")
        for info in z.infolist():
            name = PurePosixPath(info.filename.replace("\\", "/")).name
            if info.is_dir() or name not in wanted:
                continue
            if info.file_size / 1e9 > free_gb(folder) - 1:
                raise Blocked(f"not enough disk space to extract {name}")
            tmp = folder / (name + ".part")
            with z.open(info) as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            tmp.replace(folder / name)
            done.append(name)
    return done


def check_files(folder: Path, spec: dict) -> list[str]:
    """Problems with expected filenames or header columns."""
    problems = []
    for name, columns in spec["files"].items():
        path = folder / name
        if not path.exists():
            problems.append(f"missing {name}")
            continue
        if not columns:
            continue
        with open(path, encoding="latin-1", newline="") as f:
            header = [h.strip().lstrip("\ufeffï»¿") for h in next(csv.reader(f), [])]
        absent = [c for c in columns if c not in header]
        if absent:
            problems.append(f"{name} lacks columns {absent}")
    return problems


def intact(name: str, folder: Path, spec: dict) -> bool:
    """Already downloaded: files present, headers right, checksums equal to those recorded."""
    recorded = read_metadata(name).get("files", {})
    if check_files(folder, spec) or not recorded:
        return False
    return all((folder / f).exists() and sha256(folder / f) == m["sha256"] for f, m in recorded.items())


def fetch_weather(folder: Path, spec: dict) -> None:
    cfg = load_yaml(CONFIG / "synthetic.yaml")
    start = cfg["period"]["start"]
    variables = spec["files"]["weather_daily.csv"][2:]
    end = cfg["weather"]["end"]
    with open(folder / "weather_daily.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["location", "date", *variables])
        for c in cfg["geography"]["cities"]:
            r = requests.get(spec["ref"], timeout=60, params={
                "latitude": c["lat"], "longitude": c["lon"], "start_date": start, "end_date": end,
                "daily": ",".join(variables), "timezone": "Asia/Kolkata"})
            r.raise_for_status()
            d = r.json()["daily"]
            w.writerows([c["name"], *row] for row in zip(d["time"], *(d[v] for v in variables)))


def find_archive(folder: Path, spec: dict) -> Path | None:
    """A complete zip in `folder` holding every expected file, recognised by content, not by name."""
    for z in sorted(folder.glob("*.zip")):
        if zipfile.is_zipfile(z):
            with zipfile.ZipFile(z) as f:
                inside = {PurePosixPath(n.replace("\\", "/")).name for n in f.namelist()}
            if spec["files"] and set(spec["files"]) <= inside:
                return z
    return None


def process(name: str, spec: dict, folder: Path, min_free: float, supplied: Path | None = None) -> str:
    if spec["kind"] == "deferred":
        return "deferred: " + spec["limitations"][0]
    folder.mkdir(parents=True, exist_ok=True)
    if intact(name, folder, spec):
        return "already present, checksums verified"
    if free_gb(folder) - 2 * spec["approx_unpacked_gb"] < min_free:
        raise Blocked(f"needs about {2 * spec['approx_unpacked_gb']:.1f} GB plus {min_free} GB reserve; "
                      f"{free_gb(folder):.1f} GB free")
    archive = None
    if supplied:
        archive = supplied
        safe_extract(archive, folder, set(spec["files"]))
    elif spec["kind"] == "open_meteo":
        fetch_weather(folder, spec)
    else:
        manual = folder / (spec["ref"].split("/")[-1] + ".zip")
        if manual.exists() and zipfile.is_zipfile(manual):
            archive = manual                      # finished earlier, or downloaded in a browser
        elif spec["kind"] == "kaggle_competition":
            if check_files(folder, spec):         # unless the CSVs were placed here by hand
                archive = fetch_competition(spec["ref"], folder)
        else:
            url = KAGGLE_API + spec["ref"] if spec["kind"] == "kaggle_dataset" else spec["ref"]
            archive = manual
            fetch(url, archive)
        if archive:
            try:
                safe_extract(archive, folder, set(spec["files"]))
            except zipfile.BadZipFile:
                archive.unlink()
                raise RuntimeError("archive was corrupt and has been deleted; run again")
    problems = check_files(folder, spec)
    if problems:
        raise RuntimeError("; ".join(problems))
    meta = base_metadata(name) | {
        "download_date": now_iso(),
        "dataset_version": f"supplied by the user as '{supplied.name}'; origin not verified" if supplied else
                           "Kaggle current version at download date" if "kaggle" in spec["kind"] else "as served",
        "original_archive": archive and {"name": archive.name, "bytes": archive.stat().st_size,
                                         "sha256": sha256(archive)},
        "files": {f: {"bytes": (folder / f).stat().st_size, "sha256": sha256(folder / f)} for f in spec["files"]},
    }
    write_metadata(name, **meta)
    if archive and not supplied:
        archive.unlink()  # contents are extracted and checksummed; frees disk on a small laptop
    return f"extracted from {supplied.name} and checked" if supplied else "downloaded and verified"


def main() -> int:
    reg = registry()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    names = list(reg["datasets"])
    ap.add_argument("--only", nargs="+", choices=names)
    ap.add_argument("--include", nargs="+", choices=names, default=[])
    ap.add_argument("--archives", type=Path, metavar="DIR")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()

    env = environment()
    write_metadata("environment", checked=now_iso(), **env)
    print("Environment:", ", ".join(f"{k}={v}" for k, v in env.items()))
    if env["data_on_onedrive"]:
        print("NOTE: the data folder is inside OneDrive and will be uploaded. "
              "Set SUPPLYSENSE_DATA_DIR to a local folder to avoid that.")
    print("Kaggle login:", kaggle_auth() or "not configured")
    is_online = online("https://www.kaggle.com")
    print("Kaggle reachable:", is_online)
    if a.check:
        return 0

    supplied = {n: z for n in names if a.archives and (z := find_archive(a.archives, reg["datasets"][n]))}
    chosen = list(supplied) if a.archives and not a.only else a.only or [n for n in names if reg["datasets"][n]["mandatory"]] + a.include
    chosen = sorted(dict.fromkeys(chosen), key=lambda n: not reg["datasets"][n]["mandatory"])
    results, need_auth = {}, []
    for name in chosen:
        spec = reg["datasets"][name]
        print(f"\n[{name}] {spec['title']}")
        try:
            results[name] = ("OK", process(name, spec, RAW / name, reg["resources"]["min_free_disk_gb"],
                                             supplied.get(name)))
        except Blocked as e:
            results[name] = ("BLOCKED", str(e))
            if spec["kind"] == "kaggle_competition" and "GB" not in str(e):
                need_auth.append(name)
        except Exception as e:  # keep going with independent datasets
            results[name] = ("FAILED", f"{type(e).__name__}: {e}")
        print("   ", *results[name])

    print("\nSummary")
    for n, (status, detail) in results.items():
        print(f"  {status:8} {n:14} {detail}")
    write_metadata("download_summary", run_at=now_iso(),
                   results={n: {"status": s, "detail": d} for n, (s, d) in results.items()})
    if need_auth:
        print("\n" + AUTH_HELP.format(
            names=", ".join(need_auth), kaggle=kaggle_exe(),
            links="\n".join("     " + reg["datasets"][n]["source_url"] for n in need_auth)))
    return 0 if all(s == "OK" for s, _ in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
