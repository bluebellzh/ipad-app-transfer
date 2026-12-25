"""A made-up device backup and package, in the format real devices use."""

import hashlib
import plistlib
import sqlite3
import zipfile

import pytest

from ipad_app_transfer.appdata import App, write_metadata

UID = plistlib.UID
BUNDLE = "com.example.game"
GROUP = "group.com.example.game"
UDID = "00000000-0000000000000000"


def record(rel, mode, size=0, attributes=None):
    root = {
        "$class": UID(4 if attributes else 3), "RelativePath": UID(2), "Size": size, "Mode": mode, "Flags": 0,
        "UserID": 501, "GroupID": 501, "InodeNumber": 7, "ProtectionClass": 0,
        "Birth": 1, "LastModified": 1, "LastStatusChange": 1,
    }
    objects = ["$null", root, rel]
    if attributes:
        root["ExtendedAttributes"] = UID(3)
        objects.append(attributes)
    objects.append({"$classname": "MBFile", "$classes": ["MBFile", "NSObject"]})
    archive = {"$version": 100000, "$archiver": "NSKeyedArchiver", "$top": {"root": UID(1)}, "$objects": objects}
    return plistlib.dumps(archive, fmt=plistlib.FMT_BINARY)


def make_backup(root, files, apps=(BUNDLE, "com.example.other"), groups=(GROUP,), metadata=True):
    backup = root / UDID
    backup.mkdir(parents=True)
    containers = {f"{i}-1": {"CFBundleIdentifier": i} for i in (*apps, *groups)}
    manifest = {
        "IsEncrypted": False, "Version": "10.0", "Containers": containers,
        "Applications": {a: {"CFBundleIdentifier": a} for a in apps},
    }
    (backup / "Manifest.plist").write_bytes(plistlib.dumps(manifest))
    for name in ("Info.plist", "Status.plist"):
        (backup / name).write_bytes(plistlib.dumps({}))
    db = sqlite3.connect(backup / "Manifest.db")
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA user_version = 3")
    db.execute("CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)")
    db.execute("CREATE TABLE Properties (key TEXT PRIMARY KEY, value BLOB)")
    domains = [*(f"AppDomain-{a}" for a in apps), *(f"AppDomainGroup-{g}" for g in groups)]
    rows = [(d, "", 2, record("", 0o40755, attributes=b"identity of " + d.encode()), None) for d in domains]
    for (domain, rel), data in files.items():
        rows.append((domain, rel, 1, record(rel, 0o100600, len(data)), data))
    for domain, rel, flags, blob, data in rows:
        file_id = hashlib.sha1(f"{domain}-{rel}".encode()).hexdigest()
        db.execute("INSERT INTO Files VALUES (?, ?, ?, ?, ?)", (file_id, domain, rel, flags, blob))
        if data is not None:
            (backup / file_id[:2]).mkdir(exist_ok=True)
            (backup / file_id[:2] / file_id).write_bytes(data)
    db.commit()
    db.close()
    if metadata:
        write_metadata(root, [App(BUNDLE, "Game", "2.0", list(groups))], "18.0")
    return root


PACKAGE_FILES = {
    "Container/Documents/save/slot 1.dat": b"level 9",
    "Container/Documents/empty": b"",
    f"Container/AppGroups/{GROUP}/shared|name.jpg": b"picture",
}


def make_package(path, files=PACKAGE_FILES):
    info = {"softwareVersionBundleId": BUNDLE, "itemName": "Game", "bundleShortVersionString": "2.0"}
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("iTunesMetadata.plist", plistlib.dumps(info))
        package.writestr("Payload/Game.app/Info.plist", b"")
        for name, data in files.items():
            package.writestr(name, data)
    return path


@pytest.fixture
def package(tmp_path):
    return make_package(tmp_path / "Game.imazingapp")


@pytest.fixture
def target(tmp_path):
    old_save = {(f"AppDomain-{BUNDLE}", "Documents/old.dat"): b"old", ("AppDomain-com.example.other", "x"): b"other"}
    return make_backup(tmp_path / "target", old_save)
