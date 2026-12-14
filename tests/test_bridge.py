import pytest
from reascript_mcp import bridge

GUID = "{123e4567-e89b-12d3-a456-426614174000}"


@pytest.fixture
def rpp(tmp_path):
    p = tmp_path / "song.RPP"
    p.write_text("<REAPER_PROJECT\n>")
    return str(p)


def test_inspect_ok(rpp, tmp_path):
    assert bridge.command(rpp, directory=tmp_path)["status"] == "offline"


@pytest.mark.parametrize("op,val", [("mute", True), ("volume_db", -6.0), ("stop", None)])
def test_write_defaults_to_dry_run(rpp, tmp_path, op, val):
    r = bridge.command(rpp, op, GUID, val, directory=tmp_path)
    assert r["status"] == "dry_run"
    assert list(tmp_path.iterdir()) == [tmp_path / "song.RPP"]


@pytest.mark.parametrize("kw", [
    {"operation": "delete"},
    {"operation": "mute", "track_guid": "abc", "value": True},
    {"operation": "mute", "track_guid": "", "value": True},
    {"operation": "mute", "track_guid": GUID, "value": 1},
    {"operation": "volume_db", "track_guid": GUID, "value": 13},
    {"operation": "volume_db", "track_guid": GUID, "value": -151},
    {"operation": "volume_db", "track_guid": GUID, "value": "loud"},
    {"operation": "volume_db", "track_guid": GUID, "value": True},
])
def test_invalid_values_raise(rpp, tmp_path, kw):
    with pytest.raises(ValueError):
        bridge.command(rpp, directory=tmp_path, **kw)


@pytest.mark.parametrize("path", ["rel.RPP", "/nonexistent/x.RPP", "song.txt", 5])
def test_invalid_project_path(tmp_path, path):
    with pytest.raises(ValueError):
        bridge.command(path, directory=tmp_path)
