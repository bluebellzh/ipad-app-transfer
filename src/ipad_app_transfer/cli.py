"""Command line interface."""

import argparse
import asyncio
import logging
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from . import __version__, device
from .appdata import FILE, App, Source, load
from .builder import build
from .compare import compare
from .errors import TransferError

DATA_HOME = Path.home() / "Library/Application Support/ipad-app-transfer"

AFTER_RESTORE = """
Written. The device is restarting. Now:
  1. Unlock it and go through Setup Assistant to the Home Screen.
     Do not choose to restore from iCloud or to erase the device.
  2. Do not open the restored apps until you have verified them.
  3. Make sure Find My is on again: Settings > your name > Find My."""


def progress_bar(label: str):
    shown = -1

    def update(percent: float) -> None:
        nonlocal shown
        if int(percent) != shown:
            shown = int(percent)
            end = "\n" if shown >= 100 else ""
            print(f"\r{label}: {shown:3d}%", end=end, file=sys.stderr, flush=True)

    return update


def new_folder(kind: str) -> Path:
    """An unused path for a new export, named by date and time."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path, number = DATA_HOME / kind / stamp, 2
    while path.exists():
        path, number = DATA_HOME / kind / f"{stamp}-{number}", number + 1
    return path


def size_text(size: float) -> str:
    for unit in ("B", "KB", "MB"):
        if size < 1000:
            return f"{size:.0f} {unit}"
        size /= 1000
    return f"{size:.1f} GB"


def version_key(version: str) -> "tuple[int, ...] | None":
    if not re.fullmatch(r"\d+(\.\d+)*", version):
        return None
    parts = [int(p) for p in version.split(".")]
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_older(version: str, than: str) -> bool:
    a, b = version_key(version), version_key(than)
    return a is not None and b is not None and a < b


def find_apps(installed: dict, wanted: "list[str]") -> list:
    """Match apps by bundle ID or by exact name, ignoring case."""
    result = []
    for text in wanted:
        match = [a for a in installed.values() if text.lower() in (a.bundle_id.lower(), a.name.lower())]
        if len(match) != 1:
            problem = "More than one app is called" if match else "Not installed:"
            raise TransferError(f"{problem} {text}. Run 'list' to see bundle IDs.")
        if match[0] not in result:
            result.append(match[0])
    return result


def problems(apps: "list[App]", installed: dict, allow_older: bool = False) -> "list[str]":
    found = []
    for app in apps:
        target = installed.get(app.bundle_id)
        if target is None:
            found.append(f"{app.name} ({app.bundle_id}) is not installed. Install it from the App Store first.")
        elif is_older(target.version, app.version) and not allow_older:
            found.append(
                f"{app.name} is older on the target ({target.version}) than in the source ({app.version}). Update it."
            )
    return found


def confirm(question: str, assume_yes: bool) -> None:
    if assume_yes:
        return
    if not sys.stdin.isatty():
        raise TransferError("Confirmation needed. Run in a terminal, or add --yes.")
    if input(f"{question} Type 'yes' to continue: ").strip().lower() != "yes":
        raise TransferError("Cancelled. Nothing was written.")


def describe(source: Source) -> None:
    for app in source.apps:
        files = [e for (domain, _), e in source.entries.items() if domain in app.domains and e.kind == FILE]
        print(f"{app.name}  {app.version}  {app.bundle_id}")
        print(f"    {len(files)} files, {size_text(sum(len(e.read()) for e in files))}")


async def cmd_list(args) -> int:
    devices = await device.list_devices()
    if args.udid:
        devices = [await device.choose(args.udid)]
    if not devices:
        raise TransferError("No device is connected by USB")
    for info in devices:
        print(f"{info.name}  {info.model}  {info.version}  {info.udid}")
        for app in sorted((await device.installed_apps(info.udid)).values(), key=lambda a: a.name.lower()):
            print(f"    {app.name}  {app.version}  {app.bundle_id}")
    return 0


async def cmd_inspect(args) -> int:
    describe(load(args.source))
    return 0


async def preflight(info, source: Source, installed: dict, allow_older: bool) -> None:
    found = problems(source.apps, installed, allow_older)
    needed = sum(len(e.read()) for e in source.files().values())
    free = await device.free_space(info.udid)
    # The restore keeps a second copy on the device until it finishes.
    if free is not None and free < needed * 2 + 500_000_000:
        found.append(f"Not enough free space: {size_text(free)} free, about {size_text(needed * 2 + 5e8)} needed.")
    if await device.encrypts_backups(info.udid):
        found.append("Encrypted local backups are on. Turn them off for this device in Finder.")
    if found:
        raise TransferError("Not ready:\n" + "\n".join(f"  - {p}" for p in found))


async def cmd_check(args) -> int:
    source = load(args.source).select(args.app)
    info = await device.choose(args.udid)
    await preflight(info, source, await device.installed_apps(info.udid), args.allow_older)
    print(f"{info.name} is ready for: {', '.join(a.name for a in source.apps)}")
    print("Find My cannot be checked from here. Turn it off before restoring.")
    return 0


async def cmd_export(args) -> int:
    info = await device.choose(args.udid)
    apps = find_apps(await device.installed_apps(info.udid), args.app)
    if args.output.exists():
        raise TransferError(f"{args.output} already exists")
    print("Enter the passcode on the device if it asks.", file=sys.stderr)
    await device.export(info, apps, args.output, progress_bar("Exporting"), args.wait)
    describe(load([args.output]))
    print(f"Saved to {args.output}. It is not encrypted and may contain logins, so keep it private.")
    return 0


async def write(info, source: Source, args) -> None:
    installed = await device.installed_apps(info.udid)
    await preflight(info, source, installed, args.allow_older)
    print(f"Target: {info.name} ({info.model}, {info.version})")
    for app in source.apps:
        print(f"  {app.name}  {app.version} -> installed {installed[app.bundle_id].version}")
    print("The data of these apps on the target will be overwritten, and the device will restart.")
    print("Before continuing: close the apps, turn off Find My, and keep the device unlocked.")
    confirm("Restore?", args.yes)

    # Doubles as the format template and as a copy to go back to.
    safety = new_folder("safety")
    targets = [installed[a.bundle_id] for a in source.apps]
    print("Enter the passcode on the device if it asks.", file=sys.stderr)
    await device.export(info, targets, safety, progress_bar("Saving current data"), args.wait)
    load([safety])  # stops here if the copy is incomplete
    print(f"Current data saved to {safety}")

    with tempfile.TemporaryDirectory(prefix="ipad-app-transfer-") as work:
        folder = Path(work)
        _, skipped = build(safety, folder, source, info.udid)
        if skipped:
            print(f"Skipped shared data the target does not have: {', '.join(skipped)}")
        if args.dry_run:
            print("Dry run: the restore set was built and nothing was written.")
            return
        await device.restore(info, folder, progress_bar("Restoring"))
    print(AFTER_RESTORE)


async def cmd_restore(args) -> int:
    source = load(args.source).select(args.app)
    await write(await device.choose(args.udid), source, args)
    return 0


async def check_written(info, source: Source, wait: float) -> int:
    installed = await device.installed_apps(info.udid)
    apps = find_apps(installed, [a.bundle_id for a in source.apps])
    with tempfile.TemporaryDirectory(prefix="ipad-app-transfer-") as work:
        out = Path(work) / "readback"
        print("Enter the passcode on the device if it asks.", file=sys.stderr)
        await device.export(info, apps, out, progress_bar("Reading back"), wait)
        results = compare(source, load([out]))
    for r in results:
        total = r.identical + len(r.same_content) + len(r.changed) + len(r.missing)
        print(f"{'OK  ' if r.ok else 'DIFF'} {r.app.name}: {total} files, {r.identical} identical", end="")
        print(f", {len(r.same_content)} databases with the same content" if r.same_content else "", end="")
        print(f", {len(r.changed)} changed, {len(r.missing)} missing" if not r.ok else "")
        for label, names in (("changed", r.changed), ("missing", r.missing)):
            for name in names[:10]:
                print(f"       {label}: {name}")
            if len(names) > 10:
                print(f"       and {len(names) - 10} more {label}")
    if not all(r.ok for r in results):
        print("Differences are normal if an app was opened after the restore.")
        return 1
    return 0


async def cmd_verify(args) -> int:
    source = load(args.source).select(args.app)
    return await check_written(await device.choose(args.udid), source, args.wait)


async def cmd_transfer(args) -> int:
    old = await device.choose(args.from_udid, "source device")
    new = await device.choose(args.to_udid, "target device")
    if old.udid == new.udid:
        raise TransferError("The source and the target are the same device")
    apps = find_apps(await device.installed_apps(old.udid), args.app)
    found = problems(apps, await device.installed_apps(new.udid), args.allow_older)
    if found:  # before the slow export
        raise TransferError("Not ready:\n" + "\n".join(f"  - {p}" for p in found))
    out = new_folder("exports")
    print(f"Source: {old.name} ({old.model}, {old.version})")
    print("Enter the passcode on the source device if it asks.", file=sys.stderr)
    await device.export(old, apps, out, progress_bar("Exporting"), args.wait)
    source = load([out])
    print(f"Export saved to {out}")
    await write(new, source, args)
    if args.dry_run:
        return 0
    later = f"To verify later: ipad-app-transfer verify '{out}' --udid {new.udid}"
    if args.yes or not sys.stdin.isatty():
        print(later)
        return 0
    if input("Press Return at the Home Screen to verify, or type 'later': ").strip():
        print(later)
        return 0
    return await check_written(new, source, max(args.wait, 120))


def parser() -> argparse.ArgumentParser:
    main_parser = argparse.ArgumentParser(
        prog="ipad-app-transfer", description="Move the data of individual apps from one iPad or iPhone to another."
    )
    main_parser.add_argument("--version", action="version", version=__version__)
    main_parser.add_argument("--debug", action="store_true", help="show details from the device library")
    commands = main_parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name, function, text):
        command = commands.add_parser(name, help=text, description=text)
        command.set_defaults(function=function)
        return command

    def sources(command, choose_apps=True):
        command.add_argument("source", nargs="+", type=Path, help="export folder or .imazingapp package")
        if choose_apps:
            command.add_argument("--app", action="append", default=[], metavar="BUNDLE_ID", help="only this app")

    def target(command):
        command.add_argument("--udid", help="device to use when several are connected")

    def wait(command):
        command.add_argument(
            "--wait", type=float, default=0, metavar="SECONDS", help="keep retrying while the device is locked"
        )

    def older(command):
        command.add_argument(
            "--allow-older", action="store_true", help="allow an app that is older on the target than in the source"
        )

    def writing(command):
        older(command)
        wait(command)
        command.add_argument("--yes", action="store_true", help="do not ask for confirmation")
        command.add_argument("--dry-run", action="store_true", help="do everything except write to the device")

    target(add("list", cmd_list, "List connected devices and their apps"))
    sources(add("inspect", cmd_inspect, "Show what an export or package contains"), choose_apps=False)

    command = add("check", cmd_check, "Check that a device is ready to receive app data")
    sources(command), target(command), older(command)

    command = add("export", cmd_export, "Save the data of chosen apps from a device")
    command.add_argument("--app", action="append", required=True, metavar="APP", help="bundle ID or exact name")
    command.add_argument("-o", "--output", type=Path, required=True, help="new folder to create")
    target(command), wait(command)

    command = add("restore", cmd_restore, "Write app data to a device")
    sources(command), target(command), writing(command)

    command = add("verify", cmd_verify, "Read app data back and compare it with the source")
    sources(command), target(command), wait(command)

    command = add("transfer", cmd_transfer, "Copy app data directly between two connected devices")
    command.add_argument("--app", action="append", required=True, metavar="APP", help="bundle ID or exact name")
    command.add_argument("--from", dest="from_udid", required=True, metavar="UDID", help="source device")
    command.add_argument("--to", dest="to_udid", required=True, metavar="UDID", help="target device")
    writing(command)
    return main_parser


def main(argv: "list[str] | None" = None) -> int:
    args = parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.ERROR, format="%(name)s: %(message)s")
    os.umask(0o077)  # exports hold private data
    try:
        return asyncio.run(args.function(args))
    except TransferError as error:
        print(f"\nError: {error}", file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.", file=sys.stderr)
        return 130
