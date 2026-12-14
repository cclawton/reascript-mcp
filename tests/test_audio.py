import pytest
from reascript_mcp import bridge

@pytest.mark.parametrize('op,value', [('arm',0),('disarm',None),('record',4),('finish',None),('bounce',[0,28])])
def test_preview(tmp_path,op,value):
    p=tmp_path/'s.RPP';p.touch()
    guid='{123E4567-E89B-12D3-A456-426614174000}'
    assert bridge.command(str(p),op,guid,value,directory=tmp_path)['status']=='dry_run'

@pytest.mark.parametrize('op,value', [('record',0),('record',601),('arm',-1),('bounce',[4,1])])
def test_bad(tmp_path,op,value):
    p=tmp_path/'s.RPP';p.touch()
    with pytest.raises(ValueError):
        bridge.command(str(p),op,'{123E4567-E89B-12D3-A456-426614174000}',value,directory=tmp_path)


def test_audio(tmp_path):
    from reascript_mcp.audio import analyze, transcribe
    np=pytest.importorskip('numpy'); sf=pytest.importorskip('soundfile'); mido=pytest.importorskip('mido')
    p=tmp_path/'hum.wav'; out=tmp_path/'guide.mid'
    t=np.arange(22050)/22050
    sf.write(p,np.concatenate([np.sin(2*np.pi*f*t)*.25 for f in (220,0,330)]),22050)
    stats=analyze(str(p)); assert stats['peak_dbfs']==pytest.approx(-12.04,abs=.05)
    assert stats['seconds']==3 and stats['lufs']<0
    transcribe(str(p),str(out),120,7,4)
    events=mido.MidiFile(out).tracks[0]
    assert [e.note for e in events if e.type=='note_on']==[57,64]
    assert any(e.type=='time_signature' and e.numerator==7 for e in events)
    with pytest.raises(FileExistsError): transcribe(str(p),str(out),120,7,4)
