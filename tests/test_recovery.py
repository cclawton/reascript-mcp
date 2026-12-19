import json
import sys
from types import SimpleNamespace

import pytest
from reascript_mcp import bridge


@pytest.mark.parametrize('claimed', [True, False])
def test_timeout_does_not_replay(tmp_path, monkeypatch, claimed):
    project = tmp_path / 'test.rpp'
    project.touch()
    bridge.prepare(directory=tmp_path)
    request = tmp_path / 'request'
    clock = iter([0, 1, 6])
    monkeypatch.setattr(bridge, 'time', SimpleNamespace(monotonic=lambda: next(clock), time=lambda: 30))
    monkeypatch.setattr(bridge, '_pause', lambda: request.unlink() if claimed else None)
    monkeypatch.setitem(sys.modules, 'Quartz', SimpleNamespace(
        kCGWindowListOptionOnScreenOnly=1, kCGNullWindowID=0,
        CGWindowListCopyWindowInfo=lambda *_: [
            {'kCGWindowOwnerName': 'REAPER', 'kCGWindowName': 'private title'},
            {'kCGWindowOwnerName': 'REAPER', 'kCGWindowName': 'Project Load Warning'}]))
    result = bridge.command(str(project), 'play', execute=True, directory=tmp_path)
    assert result['status'] == 'timeout'
    assert result['outcome'] == ('unknown' if claimed else 'cancelled')
    assert result['dialog'] == 'Project Load Warning' and 'private' not in str(result)
    uid = result['id']
    assert bridge.receipt(uid, directory=tmp_path)['status'] == 'unknown'
    if claimed:
        late = tmp_path / (uid + '.reply')
        late.write_text(json.dumps({'id': uid, 'status': 'error', 'error': 'late'}))
        assert bridge.receipt(uid, directory=tmp_path)['error'] == 'late'
        assert not late.exists()
    assert not request.exists()


def test_bad_receipt(tmp_path):
    with pytest.raises(ValueError):
        bridge.receipt('../file', directory=tmp_path)
    uid = 'a' * 32
    (tmp_path / (uid + '.reply')).write_text(json.dumps({'id': 'wrong', 'status': 'ok'}))
    with pytest.raises(ValueError):
        bridge.receipt(uid, directory=tmp_path)
