import pytest
from reascript_mcp.bridge import command

G = '{123E4567-E89B-12D3-A456-426614174000}'

@pytest.mark.parametrize('op,v', [('play',None),('halt',None),('cursor',1.5),('marker',2),('loop',[1,8]),('repeat',False),('set_param',[G,0,.3]),('set_preset',[G,'Clean']),('insert_note',[G,0,480,0,60,96]),('edit_note',[G,0,0,480,0,60,96,120,600,62,90])])
def test_preview(tmp_path,op,v):
    p=tmp_path/'test.RPP'; p.touch()
    assert command(str(p),op,G,v,directory=tmp_path)['status']=='dry_run'

@pytest.mark.parametrize('op,v', [('cursor',-1),('loop',[3,2]),('set_param',[G,0,2]),('set_preset',[G,'x\n']),('insert_note',[G,0,480,0,128,90]),('edit_note',[G,0,0,480,0,60,96,120,600,62,0])])
def test_invalid(tmp_path,op,v):
    p=tmp_path/'test.RPP'; p.touch()
    with pytest.raises(ValueError): command(str(p),op,G,v,directory=tmp_path)
