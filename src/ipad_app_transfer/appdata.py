"""Read app data from an export folder or an .imazingapp package."""

import calendar
import json
import os
import plistlib
import re
import sqlite3
import stat
import zipfile
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from .errors import TransferError

METADATA_NAME = "transfer.json"
FILE, DIRECTORY, SYMLINK = 1, 2, 4
APP_PREFIX = "AppDomain-"
GROUP_PREFIX = "AppDomainGroup-"

Key = "tuple[str, str]"  # (domain, relative path)


@dataclass
class App:
    bundle_id: str
    name: str
    version: str
    groups: "list[str]" = field(default_factory=list)

    @property
    def domains(self) -> "list[str]":
        return [APP_PREFIX + self.bundle_id, *(GROUP_PREFIX + g for g in self.groups)]


@dataclass
class Entry:
    kind: int
    modified: int = 0
    read: Optional[Callable[[], bytes]] = None
    record: Optional[bytes] = None  # original manifest record, when there is one


@dataclass
class Source:
    """The data of one or more apps, keyed by (domain, relative path)."""

    apps: "list[App]"
    entries: "dict[tuple[str, str], Entry]"

    def select(self, bundle_ids: "list[str]") -> "Source":
        if not bundle_ids:
            return self
        known = {a.bundle_id for a in self.apps}
        missing = [b for b in bundle_ids if b not in known]
        if missing:
            raise TransferError(f"Not in this export: {', '.join(missing)}")
        apps = [a for a in self.apps if a.bundle_id in bundle_ids]
        domains = {d for a in apps for d in a.domains}
        return Source(apps, {k: e for k, e in self.entries.items() if k[0] in domains})

    def files(self) -> "dict[tuple[str, str], Entry]":
        return {k: e for k, e in self.entries.items() if e.kind == FILE}


def check_path(path: str) -> str:
    if path.startswith("/") or "\0" in path or ".." in path.split("/"):
        raise TransferError(f"Unsafe path in app data: {path!r}")
    return path


def file_record(blob: bytes) -> dict:
    """The MBFile dictionary inside a manifest record."""
    archive = plistlib.loads(blob)
    return archive["$objects"][archive["$top"]["root"].data]


def find_backup(path: Path) -> Path:
    """The folder holding Manifest.db: `path` itself or its only device subfolder."""
    if (path / "Manifest.db").is_file():
        return path
    found = [p.parent for p in path.glob("*/Manifest.db")] if path.is_dir() else []
    if len(found) != 1:
        raise TransferError(f"No app export found in {path}")
    return found[0]


def read_manifest_rows(backup: Path) -> "list[tuple[str, str, str, int, bytes]]":
    with closing(sqlite3.connect(backup / "Manifest.db")) as db:
        return db.execute("SELECT fileID, domain, relativePath, flags, file FROM Files").fetchall()


def payload_path(backup: Path, file_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{40}", file_id):
        raise TransferError(f"Unexpected file ID in backup: {file_id!r}")
    return backup / file_id[:2] / file_id


def load_export(path: Path) -> Source:
    backup = find_backup(path)
    metadata = next((p / METADATA_NAME for p in (path, backup.parent) if (p / METADATA_NAME).is_file()), None)
    if metadata is None:
        raise TransferError(f"{path} has no {METADATA_NAME}; it was not made by this tool")
    info = json.loads(metadata.read_text("utf-8"))
    if info.get("format") != 1:
        raise TransferError(f"{path} was made by an unsupported version of this tool")
    if plistlib.loads((backup / "Manifest.plist").read_bytes()).get("IsEncrypted"):
        raise TransferError("Encrypted exports are not supported")
    apps = [App(a["bundle_id"], a["name"], a["version"], a["groups"]) for a in info["apps"]]
    domains = {d for a in apps for d in a.domains}
    entries, missing = {}, []
    for file_id, domain, rel, flags, blob in read_manifest_rows(backup):
        if domain not in domains:
            continue
        check_path(rel)
        record, read = file_record(blob), None
        if flags == FILE:
            payload = payload_path(backup, file_id)
            if payload.is_file():
                read = payload.read_bytes
            elif record.get("Size"):
                missing.append(rel)
                continue
            else:
                read = bytes
        entries[domain, rel] = Entry(flags, record.get("LastModified", 0), read, blob)
    if missing:
        raise TransferError(f"The export is incomplete: {len(missing)} file(s) missing, such as {missing[0]}")
    return Source(apps, entries)


def load_imazing(path: Path) -> Source:
    try:
        package = zipfile.ZipFile(path)
        info = plistlib.loads(package.read("iTunesMetadata.plist"))
        bundle_id = info["softwareVersionBundleId"]
    except (zipfile.BadZipFile, KeyError, plistlib.InvalidFileException) as error:
        raise TransferError(f"{path.name} is not a readable .imazingapp package") from error
    app_domain = APP_PREFIX + bundle_id
    entries: "dict[tuple[str, str], Entry]" = {}
    groups = set()
    for item in package.infolist():
        if not item.filename.startswith("Container/"):
            continue
        rel, domain = item.filename[len("Container/") :].rstrip("/"), app_domain
        if rel == "AppGroups":
            continue
        if rel.startswith("AppGroups/"):
            group, _, rel = rel[len("AppGroups/") :].partition("/")
            groups.add(group)
            domain = GROUP_PREFIX + group
        check_path(rel)
        if stat.S_ISLNK(item.external_attr >> 16):
            raise TransferError(f"{path.name} contains a symbolic link, which is not supported: {rel}")
        modified = calendar.timegm(datetime(*item.date_time).timetuple())
        parts = rel.split("/") if rel else []
        for depth in range(len(parts)):  # packages may omit parent folders
            entries.setdefault((domain, "/".join(parts[:depth])), Entry(DIRECTORY, modified))
        if item.is_dir() or not rel:
            entries.setdefault((domain, rel), Entry(DIRECTORY, modified))
        else:
            entries[domain, rel] = Entry(FILE, modified, lambda item=item: package.read(item))
    app = App(bundle_id, info.get("itemName", bundle_id), info.get("bundleShortVersionString", ""), sorted(groups))
    return Source([app], entries)


def load(paths: "list[Path]") -> Source:
    """Read and combine several exports and packages."""
    apps: "dict[str, App]" = {}
    entries: "dict[tuple[str, str], Entry]" = {}
    for path in paths:
        if not path.exists():
            raise TransferError(f"Not found: {path}")
        source = load_imazing(path) if path.is_file() else load_export(path)
        for app in source.apps:
            if app.bundle_id in apps:
                raise TransferError(f"{app.name} is in more than one source; choose one")
            apps[app.bundle_id] = app
        entries.update(source.entries)
    return Source(list(apps.values()), entries)


def write_metadata(folder: Path, apps: "list[App]", system_version: str) -> None:
    data = {
        "format": 1,
        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
        "system_version": system_version,
        "apps": [vars(a) for a in apps],
    }
    target = folder / METADATA_NAME
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")
    os.chmod(target, 0o600)
