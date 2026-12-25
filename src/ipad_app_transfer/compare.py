"""Compare app data read back from a device with what was written."""

import hashlib
import re
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from .appdata import App, Source

SQLITE_MAGIC = b"SQLite format 3\0"


@dataclass
class Result:
    app: App
    identical: int = 0
    same_content: "list[str]" = field(default_factory=list)  # databases rewritten by the system
    changed: "list[str]" = field(default_factory=list)
    missing: "list[str]" = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.changed and not self.missing


def _byte_order(a: str, b: str) -> int:
    return (a > b) - (a < b)


def database_content(data: bytes, wal: "bytes | None", folder: Path) -> dict:
    """Schema plus an order-independent digest of every table."""
    path = folder / "copy.db"
    path.write_bytes(data)
    if wal is not None:
        Path(f"{path}-wal").write_bytes(wal)
    with closing(sqlite3.connect(path)) as db:
        db.text_factory = bytes
        schema = db.execute("SELECT type, name, sql FROM sqlite_master").fetchall()
    # Apps can define their own sort orders. SQLite needs a stand-in before it opens such a table.
    orders = {o.decode() for _, _, sql in schema for o in re.findall(rb"""(?i)\bCOLLATE\s+["'`\[]?(\w+)""", sql or b"")}
    content = {}
    with closing(sqlite3.connect(path)) as db:
        db.text_factory = bytes
        for order in orders - {"BINARY", "NOCASE", "RTRIM"}:
            db.create_collation(order, _byte_order)
        for kind, name, sql in schema:
            content[kind, name] = sql
            if kind != b"table" or (sql or b"").upper().startswith(b"CREATE VIRTUAL"):
                continue  # a virtual table's data is in ordinary tables, compared on their own
            quoted = name.decode().replace('"', '""')
            count = total = 0
            for row in db.execute(f'SELECT * FROM "{quoted}"'):
                count += 1
                total += int.from_bytes(hashlib.sha256(repr(row).encode()).digest(), "big")
            content[b"rows", name] = (count, total % (1 << 256))
    return content


def same_database(a: bytes, b: bytes, a_wal: "bytes | None" = None, b_wal: "bytes | None" = None) -> bool:
    if not (a.startswith(SQLITE_MAGIC) and b.startswith(SQLITE_MAGIC)):
        return False
    try:
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            return database_content(a, a_wal, Path(one)) == database_content(b, b_wal, Path(two))
    except (sqlite3.Error, UnicodeDecodeError):
        return False


def compare(expected: Source, actual: Source) -> "list[Result]":
    want, have = expected.files(), actual.files()

    def wal(files: dict, domain: str, rel: str) -> "bytes | None":
        entry = files.get((domain, rel + "-wal"))
        return entry.read() if entry else None

    results = []
    for app in expected.apps:
        result = Result(app)
        for (domain, rel), entry in sorted(want.items(), key=lambda i: i[0]):
            if domain not in app.domains:
                continue
            found = have.get((domain, rel))
            if found is None:
                # The system folds a database's -wal file into the database when it backs up.
                base = next((rel[: -len(s)] for s in ("-wal", "-shm") if rel.endswith(s)), None)
                if base is None or (domain, base) not in want:
                    result.missing.append(rel)
                continue
            a, b = entry.read(), found.read()
            if a == b:
                result.identical += 1
            elif same_database(a, b, wal(want, domain, rel), wal(have, domain, rel)):
                result.same_content.append(rel)
            else:
                result.changed.append(rel)
        results.append(result)
    return results
