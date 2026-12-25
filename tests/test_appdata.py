import pytest
from conftest import BUNDLE, GROUP, UDID, make_backup, make_package

from ipad_app_transfer.appdata import DIRECTORY, FILE, load
from ipad_app_transfer.errors import TransferError

DOMAIN = f"AppDomain-{BUNDLE}"


def test_package(package):
    source = load([package])
    assert (source.apps[0].bundle_id, source.apps[0].name, source.apps[0].groups) == (BUNDLE, "Game", [GROUP])
    assert source.entries[DOMAIN, "Documents/save/slot 1.dat"].read() == b"level 9"
    assert source.entries[DOMAIN, "Documents/save"].kind == DIRECTORY  # not listed in the package
    assert source.entries[f"AppDomainGroup-{GROUP}", "shared|name.jpg"].kind == FILE
    assert not any(rel.startswith("Payload") for _, rel in source.entries)


@pytest.mark.parametrize("name", ["Container/../evil", "Container//etc/passwd", "Container/Documents/../../x"])
def test_package_with_unsafe_path(tmp_path, name):
    with pytest.raises(TransferError, match="Unsafe"):
        load([make_package(tmp_path / "bad.imazingapp", {name: b""})])


def test_not_a_package(tmp_path):
    (tmp_path / "x.imazingapp").write_bytes(b"nope")
    with pytest.raises(TransferError, match="not a readable"):
        load([tmp_path / "x.imazingapp"])


def test_export_keeps_only_listed_apps(target):
    source = load([target])
    assert [rel for _, rel in source.files()] == ["Documents/old.dat"]
    assert source.entries[DOMAIN, "Documents/old.dat"].read() == b"old"


def test_export_missing_a_payload_is_refused(target):
    for payload in (target / UDID).glob("??/*"):
        payload.unlink()
    with pytest.raises(TransferError, match="incomplete: 1 file"):
        load([target])


def test_export_not_made_by_this_tool(tmp_path):
    with pytest.raises(TransferError, match="transfer.json"):
        load([make_backup(tmp_path / "b", {}, metadata=False)])


def test_same_app_twice(package, target):
    with pytest.raises(TransferError, match="more than one source"):
        load([package, target])


def test_select(package):
    source = load([package])
    assert source.select([]) is source
    assert source.select([BUNDLE]).entries == source.entries
    with pytest.raises(TransferError, match="com.nope"):
        source.select(["com.nope"])
