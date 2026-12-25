"""Build a partial backup that holds only the chosen apps, ready to be restored.

The target device's own (filtered) backup is the template. Its metadata and the
records of folders that already exist on the target are kept as they are.
"""

import copy
import hashlib
import plistlib
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from .appdata import DIRECTORY, FILE, GROUP_PREFIX, Source, find_backup, payload_path, read_manifest_rows
from .errors import TransferError


def file_id(domain: str, rel: str) -> str:
    return hashlib.sha1(f"{domain}-{rel}".encode()).hexdigest()


def _record(template: bytes, rel: str, kind: int, size: int, modified: int, inode: int) -> bytes:
    archive = copy.deepcopy(plistlib.loads(template))
    objects = archive["$objects"]
    record = objects[archive["$top"]["root"].data]
    record.pop("Digest", None)
    # Extended attributes of a container folder identify the container it came from.
    attributes = record.pop("ExtendedAttributes", None)
    if isinstance(attributes, plistlib.UID):
        objects[attributes.data] = "$null"
    objects[record["RelativePath"].data] = rel
    is_file = kind == FILE
    record.update(
        Size=size,
        InodeNumber=inode,
        UserID=501,
        GroupID=501,
        Mode=0o100644 if is_file else 0o40755,
        ProtectionClass=3 if is_file else 0,
        LastModified=modified,
        LastStatusChange=modified,
        Birth=modified,
    )
    return plistlib.dumps(archive, fmt=plistlib.FMT_BINARY)


def build(template: Path, out: Path, source: Source, udid: str) -> "tuple[Path, list[str]]":
    """Write the restore set to out/udid. Returns its path and the group IDs skipped."""
    backup = find_backup(template)
    manifest = plistlib.loads((backup / "Manifest.plist").read_bytes())
    if manifest.get("IsEncrypted"):
        raise TransferError("The target device encrypts its backups, which is not supported")
    available = {c["CFBundleIdentifier"] for c in manifest["Containers"].values()}
    absent = [a.name for a in source.apps if a.bundle_id not in manifest["Applications"]]
    if absent:
        raise TransferError(f"Not installed on the target device: {', '.join(absent)}")

    skipped = sorted({g for a in source.apps for g in a.groups} - available)
    skipped_domains = {GROUP_PREFIX + g for g in skipped}
    entries = {k: e for k, e in source.entries.items() if k[0] not in skipped_domains}
    domains = {d for a in source.apps for d in a.domains} - skipped_domains
    identifiers = {d.split("-", 1)[1] for d in domains}

    result = out / udid
    result.mkdir(parents=True, mode=0o700)
    for name in ("Info.plist", "Status.plist"):
        shutil.copyfile(backup / name, result / name)
    manifest["Applications"] = {a.bundle_id: manifest["Applications"][a.bundle_id] for a in source.apps}
    manifest["Containers"] = {
        k: c for k, c in manifest["Containers"].items() if c["CFBundleIdentifier"] in identifiers
    }
    (result / "Manifest.plist").write_bytes(plistlib.dumps(manifest, fmt=plistlib.FMT_BINARY))

    rows = read_manifest_rows(backup)
    sample = next((r[4] for r in rows if r[3] == DIRECTORY), None)
    if sample is None:
        raise TransferError("The target device's backup has no folder to use as a template")
    existing = {(r[1], r[2]): r for r in rows if r[3] == DIRECTORY and r[1] in domains}

    with closing(sqlite3.connect(backup / "Manifest.db")) as old, closing(
        sqlite3.connect(result / "Manifest.db")
    ) as db:
        old.backup(db)  # keeps the schema and header exactly as the device wrote them
        db.execute("DELETE FROM Files")
        insert = "INSERT INTO Files (fileID, domain, relativePath, flags, file) VALUES (?, ?, ?, ?, ?)"
        db.executemany(insert, existing.values())
        for number, ((domain, rel), entry) in enumerate(sorted(entries.items(), key=lambda i: i[0])):
            if (domain, rel) in existing:
                if entry.kind != DIRECTORY:
                    raise TransferError(f"{rel} is a folder on the target but not in the source")
                continue
            identity, size = file_id(domain, rel), 0
            if entry.kind == FILE:
                data = entry.read()
                size = len(data)
                payload = payload_path(result, identity)
                payload.parent.mkdir(exist_ok=True, mode=0o700)
                payload.write_bytes(data)
            blob = entry.record if entry.record and rel else None
            if blob is None:
                blob = _record(sample, rel, entry.kind, size, entry.modified, 900_000 + number)
            db.execute(insert, (identity, domain, rel, entry.kind, blob))
        db.commit()
        # The device reads only the main file, so nothing may be left in a -wal file.
        mode = db.execute("PRAGMA journal_mode = DELETE").fetchone()[0]
        if mode != "delete" or db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise TransferError("Could not finish the restore index")
    return result, skipped
