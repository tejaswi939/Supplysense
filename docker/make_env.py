"""Create .env with random secrets. An existing file is never changed."""
import secrets
from pathlib import Path

path = Path(__file__).resolve().parents[1] / ".env"
lines = []
for line in (path.parent / ".env.example").read_text(encoding="utf-8").splitlines():
    lines.append(line + secrets.token_hex(32) if line.endswith(("_PASSWORD=", "_SECRET=")) else line)
try:
    with path.open("x", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
except FileExistsError:
    raise SystemExit(".env exists already and was not changed")
print(".env created. Keep a copy in a safe place: without it the database cannot be opened.")
