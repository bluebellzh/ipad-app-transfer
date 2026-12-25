import sqlite3

from ipad_app_transfer.appdata import FILE, App, Entry, Source
from ipad_app_transfer.compare import compare, same_database

APP = App("a", "A", "1")


def source(files):
    return Source([APP], {("AppDomain-a", k): Entry(FILE, read=lambda v=v: v) for k, v in files.items()})


def database(path, values, mode="DELETE", collation=""):
    db = sqlite3.connect(path)
    db.create_collation("IDBKEY", lambda a, b: (a > b) - (a < b))
    db.execute(f"PRAGMA journal_mode = {mode}")
    db.execute(f"CREATE TABLE t (k TEXT {collation} PRIMARY KEY, v BLOB) WITHOUT ROWID")
    db.executemany("INSERT INTO t VALUES (?, ?)", values)
    db.commit()
    db.close()
    return path.read_bytes()


ROWS = [("a", b"1"), ("b", b"2")]


def test_identical_changed_and_missing():
    (r,) = compare(source({"x": b"1", "y": b"2", "z": b"3"}), source({"x": b"1", "y": b"9", "extra": b""}))
    assert (r.identical, r.changed, r.missing, r.ok) == (1, ["y"], ["z"], False)


def test_database_rewritten_by_the_system(tmp_path):
    a, b = database(tmp_path / "a", ROWS, "WAL"), database(tmp_path / "b", ROWS[::-1])
    assert a != b
    (r,) = compare(source({"d": a}), source({"d": b}))
    assert r.ok and r.same_content == ["d"]


def test_database_with_different_rows(tmp_path):
    assert not same_database(database(tmp_path / "a", ROWS), database(tmp_path / "b", [("a", b"1"), ("b", b"3")]))
    assert not same_database(database(tmp_path / "c", ROWS), database(tmp_path / "d", ROWS[:1]))


def test_database_with_a_private_sort_order(tmp_path):
    a = database(tmp_path / "a", ROWS, "WAL", "COLLATE IDBKEY")
    b = database(tmp_path / "b", ROWS, "DELETE", "COLLATE IDBKEY")
    assert a != b and same_database(a, b)


def test_damaged_database_is_changed(tmp_path):
    good = database(tmp_path / "a", ROWS)
    assert not same_database(good, good[:100] + b"\xff" * (len(good) - 100))


def test_wal_file_folded_into_its_database(tmp_path):
    writer = sqlite3.connect(tmp_path / "a")
    writer.execute("PRAGMA journal_mode = WAL")
    writer.execute("CREATE TABLE t (k)")
    writer.execute("INSERT INTO t VALUES (1)")
    writer.commit()
    files = {"d": (tmp_path / "a").read_bytes(), "d-wal": (tmp_path / "a-wal").read_bytes()}
    writer.close()
    folded = (tmp_path / "a").read_bytes()
    (r,) = compare(source(files), source({"d": folded}))
    assert r.ok and r.same_content == ["d"]
    (r,) = compare(source({"lonely-wal": b"x"}), source({}))
    assert r.missing == ["lonely-wal"]
