import plistlib
import shutil
import sqlite3

import pytest
from conftest import BUNDLE, GROUP, UDID, make_backup

from ipad_app_transfer.appdata import file_record, load
from ipad_app_transfer.builder import build, file_id
from ipad_app_transfer.compare import compare
from ipad_app_transfer.errors import TransferError

DOMAIN = f"AppDomain-{BUNDLE}"


def rows(folder):
    with sqlite3.connect(folder / "Manifest.db") as db:
        found = db.execute("SELECT fileID, domain, relativePath, flags, file FROM Files").fetchall()
    return {(d, r): (i, k, b) for i, d, r, k, b in found}


def test_build_from_package(tmp_path, package, target):
    result, skipped = build(target, tmp_path / "out", load([package]), UDID)
    assert result.name == UDID and skipped == []
    # Only the main database file may exist: the device ignores a -wal file.
    assert [p.name for p in result.glob("Manifest.db*")] == ["Manifest.db"]
    shutil.copy(result / "Manifest.db", tmp_path / "Manifest.db")
    found = rows(tmp_path)
    assert {d for d, _ in found} == {DOMAIN, f"AppDomainGroup-{GROUP}"}
    assert (DOMAIN, "Documents/old.dat") not in found  # the target's own files are not in the set

    identity, kind, blob = found[DOMAIN, "Documents/save/slot 1.dat"]
    assert kind == 1 and identity == file_id(DOMAIN, "Documents/save/slot 1.dat")
    assert (result / identity[:2] / identity).read_bytes() == b"level 9"
    record = file_record(blob)
    assert (record["Size"], record["Mode"], record["ProtectionClass"]) == (7, 0o100644, 3)
    assert plistlib.loads(blob)["$objects"][record["RelativePath"].data] == "Documents/save/slot 1.dat"
    with sqlite3.connect(tmp_path / "Manifest.db") as db:
        assert db.execute("PRAGMA user_version").fetchone() == (3,)

    manifest = plistlib.loads((result / "Manifest.plist").read_bytes())
    assert list(manifest["Applications"]) == [BUNDLE]
    assert {c["CFBundleIdentifier"] for c in manifest["Containers"].values()} == {BUNDLE, GROUP}


def test_container_identity_stays_the_targets(tmp_path, package, target):
    before = rows(target / UDID)
    result, _ = build(target, tmp_path / "out", load([package]), UDID)
    after = rows(result)
    assert after[DOMAIN, ""] == before[DOMAIN, ""]
    assert b"identity of" not in after[DOMAIN, "Documents"][2]


def test_build_from_export_keeps_original_records(tmp_path, target):
    data = {(DOMAIN, "a.db"): b"content"}
    source = load([make_backup(tmp_path / "source", data)])
    result, _ = build(target, tmp_path / "out", source, UDID)
    assert rows(result)[DOMAIN, "a.db"] == rows(tmp_path / "source" / UDID)[DOMAIN, "a.db"]


def test_round_trip(tmp_path, package, target):
    source = load([package])
    build(target, tmp_path / "out", source, UDID)
    shutil.copy(target / "transfer.json", tmp_path / "out")
    (result,) = compare(source, load([tmp_path / "out"]))
    assert result.ok and result.identical == 3


def test_app_not_installed(tmp_path, package):
    target = make_backup(tmp_path / "t", {}, apps=("com.example.other",))
    with pytest.raises(TransferError, match="Not installed.*Game"):
        build(target, tmp_path / "out", load([package]), UDID)


def test_group_the_target_lacks_is_skipped(tmp_path, package):
    target = make_backup(tmp_path / "t", {}, groups=())
    result, skipped = build(target, tmp_path / "out", load([package]), UDID)
    assert skipped == [GROUP]
    assert {d for d, _ in rows(result)} == {DOMAIN}
