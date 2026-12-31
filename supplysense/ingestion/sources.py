"""Where rows come from. Every source yields DataFrames of text; typing happens in one place, the pipeline."""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import pandas as pd
import requests


class SourceError(RuntimeError):
    pass


class CsvSource:
    def __init__(self, path, chunk_rows: int = 100_000, encoding: str = "utf-8-sig", sep: str = ","):
        self.path, self.kw = Path(path), dict(chunksize=chunk_rows, encoding=encoding, sep=sep)
        self.name = f"csv:{self.path.name}"

    def frames(self):
        with pd.read_csv(self.path, dtype=str, keep_default_na=False, **self.kw) as reader:
            yield from reader


class ExcelSource:
    def __init__(self, path, sheet: str | int = 0):
        self.path, self.sheet = Path(path), sheet
        self.name = f"excel:{self.path.name}"

    def frames(self):
        yield pd.read_excel(self.path, sheet_name=self.sheet, dtype=str, keep_default_na=False)


class RecordSource:
    """Manual entry, or any list of dictionaries."""

    def __init__(self, records: list[dict], name: str = "manual_entry"):
        self.records, self.name = records, name

    def frames(self):
        yield pd.DataFrame([{k: "" if v is None else str(v) for k, v in r.items()} for r in self.records])


class RestSource:
    """Paged JSON API. The token is read from an environment variable and never stored or logged."""

    def __init__(self, url: str, records_path: str = "", next_path: str = "", token_env: str | None = None,
                 max_pages: int = 10_000):
        u = urlsplit(url)
        if u.scheme != "https" and u.hostname not in ("localhost", "127.0.0.1"):
            raise SourceError("REST sources must use https")
        self.url, self.records_path, self.next_path = url, records_path, next_path
        self.token_env, self.max_pages = token_env, max_pages
        self.name = f"rest:{u.hostname}{u.path}"

    @staticmethod
    def _dig(node, path: str):
        for part in filter(None, path.split(".")):
            node = node.get(part) if isinstance(node, dict) else None
        return node

    def frames(self):
        headers = {}
        if self.token_env:
            if not os.environ.get(self.token_env):
                raise SourceError(f"environment variable {self.token_env} is not set")
            headers["Authorization"] = f"Bearer {os.environ[self.token_env]}"
        url, origin = self.url, urlsplit(self.url)[:2]
        for _ in range(self.max_pages):
            r = requests.get(url, headers=headers, timeout=60, allow_redirects=False)
            if r.status_code != 200:
                raise SourceError(f"API answered {r.status_code}")
            body = r.json()
            records = self._dig(body, self.records_path)
            if not isinstance(records, list):
                raise SourceError(f"no list of records at '{self.records_path}'")
            if records:
                yield from RecordSource(records).frames()
            following = self._dig(body, self.next_path) if self.next_path else None
            if not following:
                return
            url = urljoin(url, following)
            if urlsplit(url)[:2] != origin:      # do not send the token to another host
                raise SourceError("next page points to a different host")
        raise SourceError("too many pages")
