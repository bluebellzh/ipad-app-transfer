"""Everything that talks to a device, through pymobiledevice3."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .appdata import App, write_metadata
from .errors import LOCKED, TransferError, explain

Progress = Callable[[float], None]


@dataclass
class DeviceInfo:
    udid: str
    name: str
    model: str
    version: str


@dataclass
class InstalledApp(App):
    container: str = ""
    group_containers: "tuple[str, ...]" = ()


class AppFilter:
    """Keeps only the data of the given apps while a backup is streamed.

    The device names a file by domain or by container path depending on the file, so both
    must be recognised. Manifest rows are then matched by exact domain.
    """

    def __init__(self, apps: "list[InstalledApp]"):
        self.domains = {d for a in apps for d in a.domains}
        ids = [i for a in apps for i in (a.bundle_id, *a.groups)]
        paths = [Path(c).name for a in apps for c in (a.container, *a.group_containers) if c]
        self.needles = tuple(n.lower() for n in ids + paths)

    def __call__(self, file) -> bool:
        if file.domain is not None:
            return file.domain in self.domains
        name = (file.device_name or "").lower()
        return any(n in name for n in self.needles)


async def list_devices() -> "list[DeviceInfo]":
    from pymobiledevice3.usbmux import list_devices as mux_devices

    found = {}
    for device in await mux_devices():
        if device.is_usb and device.serial not in found:
            async with connect(device.serial) as lockdown:
                found[device.serial] = await _info(lockdown)
    return list(found.values())


async def _info(lockdown) -> DeviceInfo:
    values = lockdown.all_values
    return DeviceInfo(
        lockdown.udid, values.get("DeviceName", ""), values.get("ProductType", ""), values.get("ProductVersion", "")
    )


@asynccontextmanager
async def connect(udid: Optional[str]):
    from pymobiledevice3.exceptions import PyMobileDevice3Exception
    from pymobiledevice3.lockdown import create_using_usbmux

    try:
        lockdown = await create_using_usbmux(serial=udid, connection_type="USB")
    except (PyMobileDevice3Exception, OSError) as error:
        detail = str(error) or type(error).__name__
        raise TransferError(
            f"Could not connect to the device ({detail}).\nUnlock it, connect it by USB, and tap Trust if asked."
        ) from error
    try:
        yield lockdown
    finally:
        await lockdown.close()


async def choose(udid: Optional[str], role: str = "device") -> DeviceInfo:
    devices = await list_devices()
    if udid:
        match = [d for d in devices if d.udid.lower() == udid.lower()]
        if not match:
            raise TransferError(f"The {role} {udid} is not connected by USB")
        return match[0]
    if not devices:
        raise TransferError("No device is connected by USB")
    if len(devices) > 1:
        listing = "\n".join(f"  {d.udid}  {d.name} ({d.model}, {d.version})" for d in devices)
        raise TransferError(f"More than one device is connected. Name the {role} by its UDID:\n{listing}")
    return devices[0]


async def installed_apps(udid: str) -> "dict[str, InstalledApp]":
    from pymobiledevice3.services.installation_proxy import InstallationProxyService

    async with connect(udid) as lockdown, InstallationProxyService(lockdown) as proxy:
        apps = await proxy.get_apps(application_type="User")
    result = {}
    for bundle_id, info in apps.items():
        groups = info.get("GroupContainers") or {}
        result[bundle_id] = InstalledApp(
            bundle_id,
            info.get("CFBundleDisplayName") or info.get("CFBundleName") or bundle_id,
            info.get("CFBundleShortVersionString") or info.get("CFBundleVersion") or "",
            sorted(groups),
            info.get("Container") or "",
            tuple(groups[g] for g in sorted(groups)),
        )
    return result


async def free_space(udid: str) -> Optional[int]:
    from pymobiledevice3.exceptions import PyMobileDevice3Exception

    async with connect(udid) as lockdown:
        try:
            return await lockdown.get_value("com.apple.disk_usage", "AmountDataAvailable")
        except PyMobileDevice3Exception:
            return None


async def encrypts_backups(udid: str) -> bool:
    from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service

    async with connect(udid) as lockdown, Mobilebackup2Service(lockdown) as service:
        return await service.get_will_encrypt()


async def export(
    device: DeviceInfo, apps: "list[InstalledApp]", out: Path, progress: Progress, wait_unlocked: float = 0
) -> None:
    """Back up only `apps` into the new folder `out`. Retries while the device is locked."""
    from pymobiledevice3.exceptions import PyMobileDevice3Exception
    from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service

    if await encrypts_backups(device.udid):
        raise TransferError(
            f"{device.name} encrypts its backups, which this tool does not support.\n"
            "Turn off 'Encrypt local backup' for it in Finder (this needs the backup password)."
        )
    out.mkdir(parents=True, mode=0o700)
    deadline = asyncio.get_running_loop().time() + wait_unlocked
    while True:
        try:
            async with connect(device.udid) as lockdown, Mobilebackup2Service(lockdown) as service:
                await service.backup(
                    full=True,
                    backup_directory=out,
                    progress_callback=progress,
                    filter_callback=AppFilter(apps),
                    patch_manifest=True,
                )
            break
        except (PyMobileDevice3Exception, OSError) as error:
            problem = explain(error)
            if problem.code != LOCKED or asyncio.get_running_loop().time() >= deadline:
                raise problem from error
            await asyncio.sleep(8)
    write_metadata(out, [App(a.bundle_id, a.name, a.version, a.groups) for a in apps], device.version)


async def restore(device: DeviceInfo, folder: Path, progress: Progress) -> None:
    """Write a restore set. Never deletes other data and never asks for app downloads."""
    from pymobiledevice3.exceptions import PyMobileDevice3Exception
    from pymobiledevice3.services.mobilebackup2 import Mobilebackup2Service

    try:
        async with connect(device.udid) as lockdown, Mobilebackup2Service(lockdown) as service:
            await service.restore(
                backup_directory=folder,
                system=False,
                reboot=True,
                copy=False,
                settings=True,
                remove=False,
                skip_apps=True,
                progress_callback=progress,
            )
    except (PyMobileDevice3Exception, OSError) as error:
        raise explain(error) from error


