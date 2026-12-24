"""Import a single OBS credential row on explicit local selection, without logging fields."""
import csv
import io
from pathlib import Path


def read_pair(path):
    with Path(path).open("rb") as f:
        raw = f.read(16385)
    if not 0 < len(raw) <= 16384:
        raise ValueError("Invalid credentials file size")
    try:
        rows = [row for row in csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
                if any(field.strip() for field in row)]
    except (csv.Error, UnicodeError):
        raise ValueError("Invalid credentials CSV") from None
    if len(rows) != 2 or len(rows[0]) != len(rows[1]):
        raise ValueError("Expected exactly one credential pair")
    kinds = {"accesskeyid": "id", "accesskey": "id", "ak": "id",
             "secretaccesskey": "secret", "secretkey": "secret", "sk": "secret",
             "accesskeysecret": "secret"}
    columns = [kinds.get("".join(c for c in value.lower() if c not in " _-"))
               for value in rows[0]]
    if columns.count("id") != 1 or columns.count("secret") != 1:
        raise ValueError("Invalid header")
    pair = tuple(rows[1][columns.index(name)].strip() for name in ("id", "secret"))
    if not all(12 <= len(value) <= 128 and all("!" <= c <= "~" for c in value) for value in pair):
        raise ValueError("Invalid credential format")
    return pair
