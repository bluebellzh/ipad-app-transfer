import asyncio
from types import SimpleNamespace

import pytest

from ipad_app_transfer import cli, device
from ipad_app_transfer.appdata import App, load
from ipad_app_transfer.errors import DeviceError, TransferError, explain

UUID = "11111111-0000-0000-0000-000000000000"
GAME = device.InstalledApp("com.example.game", "Game", "2.0", ["group.x"], f"/private/var/{UUID}", ())


@pytest.mark.parametrize(
    "code, words", [(208, "locked"), (211, "Find My"), (212, "Setup Assistant"), (105, "free space")]
)
def test_known_device_errors(code, words):
    error = explain(Exception(f"{{'ErrorCode': {code}, 'ErrorDescription': 'Text (MBErrorDomain/{code})'}}"))
    assert error.code == code and words in str(error)


def test_unknown_device_error_keeps_the_original_text():
    assert "odd thing" in str(explain(Exception("odd thing")))


def test_filter_matches_domains_and_container_paths():
    keep = device.AppFilter([GAME])

    def file(name=None, domain=None):
        return SimpleNamespace(device_name=name, domain=domain, relative_path="x")

    assert keep(file("/var/mobile/Containers/com.example.game/x"))
    assert keep(file(f"/.b/7/{UUID}/Documents/save"))  # payloads named only by container
    assert not keep(file("/var/mobile/Library/SMS/sms.db"))
    assert keep(file(domain="AppDomain-com.example.game"))
    assert keep(file(domain="AppDomainGroup-group.x"))
    assert not keep(file(domain="AppDomain-com.example.game2"))


@pytest.mark.parametrize(
    "version, than, older",
    [("1.9", "1.10", True), ("1.10", "1.9", False), ("2.0", "2", False), ("beta", "1", False)],
)
def test_versions(version, than, older):
    assert cli.is_older(version, than) is older


def test_problems():
    installed = {GAME.bundle_id: GAME}
    assert cli.problems([App(GAME.bundle_id, "Game", "2.0")], installed) == []
    newer = [App(GAME.bundle_id, "Game", "3.0")]
    assert "Update it" in cli.problems(newer, installed)[0]
    assert cli.problems(newer, installed, allow_older=True) == []
    assert "App Store" in cli.problems([App("com.none", "None", "1")], installed)[0]


def test_find_apps():
    twin = device.InstalledApp("com.example.twin", "game", "1")
    assert cli.find_apps({"a": GAME}, ["game", "COM.example.game"]) == [GAME]
    with pytest.raises(TransferError, match="More than one"):
        cli.find_apps({"a": GAME, "b": twin}, ["Game"])
    with pytest.raises(TransferError, match="Not installed"):
        cli.find_apps({"a": GAME}, ["Other"])


def test_inspect(package, capsys):
    assert cli.main(["inspect", str(package)]) == 0
    assert "3 files, 14 B" in capsys.readouterr().out


def test_errors_are_short(tmp_path, capsys):
    assert cli.main(["inspect", str(tmp_path / "none")]) == 2
    assert "Error: Not found" in capsys.readouterr().err


@pytest.fixture
def fake_device(monkeypatch, tmp_path, target):
    """Stands in for a device whose backup is the `target` fixture."""
    import shutil

    calls = []

    async def installed(udid):
        return {"com.example.game": device.InstalledApp("com.example.game", "Game", "2.0", ["group.com.example.game"])}

    async def export(info, apps, out, progress, wait=0):
        calls.append("export")
        shutil.copytree(target, out)

    async def restore(info, folder, progress):
        calls.append("restore")
        shutil.rmtree(target / info.udid)
        shutil.copytree(folder / info.udid, target / info.udid)

    async def value(result):
        return result

    info = device.DeviceInfo("00000000-0000000000000000", "Test iPad", "iPad0,0", "18.0")
    monkeypatch.setattr(cli, "DATA_HOME", tmp_path / "home")
    monkeypatch.setattr(device, "choose", lambda *a: value(info))
    monkeypatch.setattr(device, "free_space", lambda *a: value(10**12))
    monkeypatch.setattr(device, "encrypts_backups", lambda *a: value(False))
    monkeypatch.setattr(device, "installed_apps", installed)
    monkeypatch.setattr(device, "export", export)
    monkeypatch.setattr(device, "restore", restore)
    return calls


def test_restore_then_verify_and_undo(fake_device, package, target, tmp_path, capsys):
    assert cli.main(["restore", str(package), "--yes"]) == 0
    assert fake_device == ["export", "restore"]  # current data is saved first
    assert cli.main(["verify", str(package)]) == 0
    assert "OK   Game: 3 files, 3 identical" in capsys.readouterr().out
    (safety,) = (tmp_path / "home/safety").iterdir()
    assert [rel for _, rel in load([safety]).files()] == ["Documents/old.dat"]
    assert cli.main(["restore", str(safety), "--yes"]) == 0


def test_verify_reports_differences(fake_device, package, capsys):
    assert cli.main(["verify", str(package)]) == 1
    assert "3 missing" in capsys.readouterr().out


def test_dry_run_writes_nothing(fake_device, package):
    assert cli.main(["restore", str(package), "--yes", "--dry-run"]) == 0
    assert "restore" not in fake_device


def test_restore_needs_confirmation(fake_device, package, monkeypatch):
    monkeypatch.setattr("sys.stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda _: "no")
    assert cli.main(["restore", str(package)]) == 2
    assert fake_device == []


def test_choose_needs_a_udid_when_two_are_connected(monkeypatch):
    async def two():
        return [device.DeviceInfo(u, u, "", "") for u in ("A", "B")]

    monkeypatch.setattr(device, "list_devices", two)
    with pytest.raises(TransferError, match="More than one"):
        asyncio.run(device.choose(None))
    assert asyncio.run(device.choose("b")).udid == "B"


def test_device_error_is_a_transfer_error():
    assert issubclass(DeviceError, TransferError)
