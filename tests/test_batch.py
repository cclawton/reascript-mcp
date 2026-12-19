"""Batch item validation runs even when REAPER is offline."""
import pytest
from reascript_mcp import bridge

GUID = '{123E4567-E89B-12D3-A456-426614174000}'


def item(**overrides):
    return dict(dict(track_guid=GUID, name='Drums', start_qn=0, length_qn=7,
                     notes=[[0, .5, 9, 36, 100]]), **overrides)


def test_batch_preview(tmp_path):
    project = tmp_path / 'empty.RPP'
    project.touch()
    items = [item(), item(start_qn=7)]
    result = bridge.command(str(project), 'batch_midi', value=items, directory=tmp_path)
    assert result['status'] == 'dry_run' and result['value'] == items
    assert list(tmp_path.iterdir()) == [project]
    with pytest.raises(ValueError, match='inside'):
        bridge.command(str(project), 'batch_midi', GUID, items, directory=tmp_path)


@pytest.mark.parametrize('items', [
    [item(notes=[[0, 2, 0, 60, 80], [1, 3, 0, 60, 75]])],
    [], [item()] * 33, [item(), item(start_qn=6)], [item(track_guid='Bass')],
    [item(name='bad\tname')], [item(name='')], [item(start_qn=float('nan'))],
    [item(length_qn=0)], [item(notes=[])], [item(notes=[[0, 8, 0, 60, 70]])],
    [item(notes=[[0, 1, True, 60, 70]])], [item(notes=[[1, 1, 0, 60, 70]])],
    [item(notes=[[0, 1, 0, 128, 90]])], [item(notes=[[0, 1, 0, 60, 0]])],
    [item(notes=[[0, 1, 0, 60, 90]] * 2049)], [item(unknown=1)],
])
def test_bad_batch(items):
    with pytest.raises(ValueError):
        bridge._encode('batch_midi', items)
