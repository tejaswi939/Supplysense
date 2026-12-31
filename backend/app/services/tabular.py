"""Read an uploaded CSV or Excel file into rows of trimmed text. Nothing is guessed: unclear dates are refused."""
import csv
import io
import re
import zipfile
from datetime import date, datetime, time

from openpyxl import load_workbook

from ..core.errors import ApiError

MAX_BYTES, MAX_ROWS, MAX_UNPACKED = 10 * 2**20, 20_000, 200 * 2**20


def bad(message: str) -> ApiError:
    return ApiError(422, "unreadable_file", message)


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == time() else v.isoformat(sep=" ")
    if isinstance(v, (date, time)):
        return v.isoformat()
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else repr(v)
    return str(v).strip()


def _excel(data: bytes):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise bad("This Excel file is too large when unpacked.")
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        for row in book.worksheets[0].iter_rows(values_only=True):
            yield [_cell(v) for v in row]
    except ApiError:
        raise
    except Exception:
        raise bad("This Excel file cannot be read. Save it again as .xlsx or CSV.") from None


def _csv(data: bytes):
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise bad("The text encoding is not recognised. Save the file as CSV UTF-8.")
    if "\0" in text:
        raise bad("This is not a CSV file.")
    first = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=first.count)
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            yield [v.strip() for v in row]
    except csv.Error:
        raise bad("This CSV file is damaged.") from None


def read(filename: str, data: bytes) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    """Headers, and (line number, {column: text}) with empty cells left out."""
    if len(data) > MAX_BYTES:
        raise bad("The file is larger than 10 MB. Split it into parts.")
    name = filename.lower()
    if name.endswith(".xlsx"):
        lines = _excel(data)
    elif name.endswith(".csv"):
        lines = _csv(data)
    else:
        raise bad("Use a .csv or .xlsx file.")
    head = [re.sub(r"\W+", "_", h.lower()).strip("_") for h in next(lines, [])]
    if not any(head):
        raise bad("The first row must contain the column names.")
    named = [h for h in head if h]
    if len(set(named)) != len(named):
        raise bad("A column name appears twice.")
    rows = []
    for n, line in enumerate(lines, 2):
        if not any(line):
            continue
        if len(rows) >= MAX_ROWS:
            raise bad(f"The file has more than {MAX_ROWS:,} rows. Split it into parts.")
        rows.append((n, {h: v for h, v in zip(head, line) if h and v}))
    if not rows:
        raise bad("The file has no data rows.")
    return named, rows


def day(text: str) -> str:
    """ISO, or day first as written in India. Two-digit years and month-first dates are refused."""
    if m := re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", text):
        text = f"{m[3]}-{int(m[2]):02}-{int(m[1]):02}"
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValueError("Use DD-MM-YYYY or YYYY-MM-DD") from None


def number(text: str) -> str:
    return re.sub(r"[,\s₹]", "", text)


def rate(text: str) -> str:
    """0.05 or 5%. A bare 5 is refused later, because it could mean either."""
    from decimal import Decimal, InvalidOperation
    text = number(text)
    try:
        return str((Decimal(text[:-1]) / 100).normalize()) if text.endswith("%") else text
    except InvalidOperation:
        return text
