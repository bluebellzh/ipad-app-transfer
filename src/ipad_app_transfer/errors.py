"""Errors shown to the user, and plain explanations of device error codes."""

import re


class TransferError(Exception):
    """A problem the user can act on. The message is shown without a traceback."""


class DeviceError(TransferError):
    """The device refused a backup or restore."""

    def __init__(self, message: str, code: "int | None" = None):
        super().__init__(message)
        self.code = code


LOCKED = 208
FIND_MY_ON = 211
SETUP_UNFINISHED = 212

EXPLANATIONS = {
    105: "The device does not have enough free space.",
    LOCKED: "The device is locked. Unlock it, keep the screen on, and try again.",
    FIND_MY_ON: (
        "Find My is on, so the device refuses the restore. Nothing was written.\n"
        "Turn it off in Settings > your name > Find My, then try again.\n"
        "It can turn itself back on after Setup Assistant, so check before every restore."
    ),
    SETUP_UNFINISHED: (
        "Setup Assistant is not finished. Go through it to the Home Screen, then try again.\n"
        "Do not choose to restore from iCloud or to erase the device."
    ),
}


def explain(error: BaseException) -> DeviceError:
    """Turn an error raised by the device library into one with a useful message."""
    text = str(error) or type(error).__name__
    match = re.search(r"MBErrorDomain/(\d+)", text) or re.search(r"'ErrorCode': (\d+)", text)
    code = int(match.group(1)) if match else None
    return DeviceError(EXPLANATIONS.get(code, f"The device reported a problem: {text}"), code)
