import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

import download_datasets as dd
import pytest


def test_archive_paths_cannot_escape(tmp_path):
    z = tmp_path / "a.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("../../train.csv", "id\n1\n")
        f.writestr("extra.exe", "x")
    out = tmp_path / "x" / "y"
    out.mkdir(parents=True)
    assert dd.safe_extract(z, out, {"train.csv"}) == ["train.csv"]
    assert [p.name for p in out.iterdir()] == ["train.csv"] and not (tmp_path / "train.csv").exists()


def test_missing_files_and_columns_are_found(tmp_path):
    (tmp_path / "a.csv").write_text("x,y\n")
    assert dd.check_files(tmp_path, {"files": {"a.csv": ["x", "z"], "b.csv": ["q"]}}) == ["a.csv lacks columns ['z']", "missing b.csv"]


def test_interrupted_download_resumes(tmp_path):
    body, ranges = bytes(range(256)) * 2500, []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            rng = self.headers.get("Range")
            ranges.append(rng)
            start = int(rng[6:-1]) if rng else 0
            self.send_response(206 if rng else 200)
            self.send_header("Content-Length", str(len(body) - start))
            self.end_headers()
            self.wfile.write(body[start:] if rng else body[:200_000])      # first reply breaks off

        def log_message(self, *a):
            pass

    s = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        dd.fetch(f"http://127.0.0.1:{s.server_port}/f", tmp_path / "f.bin")
    finally:
        s.shutdown()
    assert (tmp_path / "f.bin").read_bytes() == body
    assert ranges[0] is None and ranges[1] == "bytes=196608-"


def test_missing_login_is_reported_not_guessed(tmp_path, monkeypatch):
    for v in ("KAGGLE_API_TOKEN", "KAGGLE_USERNAME", "KAGGLE_KEY", "KAGGLE_CONFIG_DIR"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(dd.Path, "home", lambda: tmp_path)
    assert dd.kaggle_auth() is None
    with pytest.raises(dd.Blocked):
        dd.fetch_competition("m5-forecasting-accuracy", tmp_path)
