"""Exercise the shipped Lua against a fake host, never the running DAW."""
from pathlib import Path
import pytest
from reascript_mcp import bridge


@pytest.fixture
def host(tmp_path, monkeypatch):
    LuaRuntime = pytest.importorskip("lupa.lua54").LuaRuntime
    vm = LuaRuntime()
    vm.globals().home = str(tmp_path)
    directory = tmp_path / ".reascript-mcp"
    directory.mkdir(mode=0o700)
    project = tmp_path / "song.RPP"
    project.touch()
    vm.globals().project = str(project)
    session = "a" * 32
    (directory / "session").write_text(session)
    vm.execute(r'''
    os.getenv = function() return home end
    now, state, depth = 0, 0, 0
    track = {B_MUTE=0,D_VOL=1}
    reaper = {
      defer=function(fn) tick=fn end,
      time_precise=function() now=now+1; return now end,
      EnumProjects=function() return 1,project end,
      CountTracks=function() return 1 end, GetTrack=function() return track end,
      GetTrackGUID=function() return "{123E4567-E89B-12D3-A456-426614174000}" end,
      GetSetMediaTrackInfo_String=function() return true, 'A"B' end,
      GetPlayStateEx=function() return state end, IsProjectDirty=function() return 0 end,
      ValidatePtr2=function() return true end,
      GetMediaTrackInfo_Value=function(t,k) return t[k] end,
      SetMediaTrackInfo_Value=function(t,k,v) if not failed then t[k]=v end; return true end,
      Undo_BeginBlock2=function() depth=depth+1 end,
      Undo_EndBlock2=function() depth=depth-1 end
    }
    ''')
    vm.execute(Path(bridge.__file__).with_suffix(".lua").read_text())
    monkeypatch.setattr(bridge, "_pause", lambda: vm.globals().tick())
    def send(*args):
        return bridge.command(str(project), *args, execute=True, directory=directory)
    vm.execute("""
      reaper.GetPlayState=function() return state end
      reaper.GetCursorPosition=function() return 0 end
      reaper.GetCursorPositionEx=function() return 0 end
      reaper.GetSet_LoopTimeRange2=function() return 0,0 end
      reaper.GetSetRepeatEx=function() return 0 end
      reaper.TrackFX_GetCount=function() return 0 end
      reaper.CountTrackMediaItems=function() return 0 end
    """)
    def enable_writes():
        (directory / "writable").write_text(session)
        vm.execute(Path(bridge.__file__).with_suffix(".lua").read_text())
    return vm, send, enable_writes, project


@pytest.fixture
def batch_host(host):
    vm, send, enable, _ = host
    g = send()["tracks"][0]["guid"]
    items = [dict(track_guid=g, name='A "guide"', start_qn=start, length_qn=3,
                  notes=[[0, .5, 0, 60, 96], [0, 1, 0, 64, 88]]) for start in (0, 3)]
    vm.execute("""
      local r=reaper
      items,blocks={},0
      r.EnumProjects=function(i) if i<=0 then return 1,project end end
      r.TimeMap2_QNToTime=function(_,qn) return qn/2 end
      r.Undo_BeginBlock2=function() blocks=blocks+1;depth=depth+1 end
      r.CountTrackMediaItems=function() return #items end
      r.GetTrackMediaItem=function(_,i) return items[i+1] end
      r.GetMediaItemInfo_Value=function(it,k) return it[k] end
      r.SetMediaItemInfo_Value=function(it,k,v) it[k]=v;return true end
      r.CreateNewMIDIItemInProj=function(t,s,e,qn)
        assert(t==track and qn)
        local it={D_POSITION=s/2,D_LENGTH=(e-s)/2,notes={},events={},GUID='id'..#items}
        table.insert(items,it);return it
      end
      r.DeleteTrackMediaItem=function(t,it)
        if refuse or items[#items]~=it then return false end
        table.remove(items);return true
      end
      r.GetActiveTake=function(it) return it end
      r.TakeIsMIDI=function() return true end
      r.GetSetMediaItemTakeInfo_String=function(t,k,s,set)
        if set then t[k]=s end;return true,t[k]
      end
      r.MIDI_GetPPQPosFromProjQN=function(t,q) return (q-2*t.D_POSITION)*480 end
      r.MIDI_InsertNote=function(t,sel,mute,s,e,c,p,v)
        if fail_insert and #items==2 then return false end
        table.insert(t.notes,{sel,mute,s,e,c,p,v});return true
      end
      r.MIDI_InsertCC=function(t,sel,mute,ppq,msg,ch,a,b)
        if fail_cc then return false end
        table.insert(t.events,{sel,mute,ppq,msg,ch,a,b});return true
      end
      r.MIDI_Sort=function(t)
        table.sort(t.notes,function(a,b) return a[6]>b[6] end)
        table.sort(t.events,function(a,b) return a[3]<b[3] end)
        if drop_cc then table.remove(t.events) end
        t.sorted=true
      end
      r.MIDI_CountEvts=function(t) return 1,#t.notes,#t.events end
      r.MIDI_GetCC=function(t,i)
        assert(t.sorted)
        if corrupt_cc then t.events[i+1][7]=42 end
        if mute_cc then t.events[i+1][2]=true end
        if unreadable_cc then return false end
        return true,table.unpack(t.events[i+1])
      end
      r.MIDI_GetNote=function(t,i)
        if corrupt and #items==2 then t.notes[i+1][7]=1 end
        return true,table.unpack(t.notes[i+1])
      end
      r.UpdateArrange=function() end
    """)
    return vm.globals(), lambda: send('batch_midi', '', items), enable, items


def test_expressive_batch(batch_host):
    state, apply, enable, items = batch_host
    enable()
    items[1].update(keyswitches=[[0, .25, 15, 12, 1]], events=[
        [2, 'bend', 15, 8191], [0, 'program', 3, 127], [.25, 'cc', 1, 11, 0],
        [.5, 'bend', 0, -8192], [1, 'bend', 0, 0], [1.5, 'bend', 0, -1]])
    result = apply()
    assert result['status'] == 'ok', result
    receipt = result['items'][1]
    assert (receipt['note_count'], receipt['keyswitch_count'], receipt['event_count']) == (3, 1, 6)
    take = state['items'][2]
    assert list(take.notes[3].values()) == [False, False, 0, 120, 15, 12, 1]
    assert [list(e.values()) for e in take.events.values()] == [
        [False, False, 0, 0xC0, 3, 127, 0], [False, False, 120, 0xB0, 1, 11, 0],
        [False, False, 240, 0xE0, 0, 0, 0], [False, False, 480, 0xE0, 0, 0, 64],
        [False, False, 720, 0xE0, 0, 127, 63], [False, False, 960, 0xE0, 15, 127, 127]]
    assert state.blocks == 1 and state.depth == 0


@pytest.mark.parametrize('failure', ['drop_cc', 'corrupt_cc', 'mute_cc', 'unreadable_cc', 'fail_cc', 'edge'])
def test_expressive_rollback(batch_host, failure):
    state, apply, enable, items = batch_host
    enable()
    state[failure] = True
    items[1]['events'] = [[2.9999 if failure == 'edge' else 1, 'cc', 15, 127, 3]]
    assert 'rolled back' in apply()['error']
    assert state.blocks == 1 and state.depth == 0 and len(state['items']) == 0


def test_expressive_legacy_wire(batch_host):
    item = batch_host[-1][0]
    expected = f'1\t{item["track_guid"]}\tA "guide"\t0\t3\t2\t0\t0.5\t0\t60\t96\t0\t1\t0\t64\t88'
    assert bridge._encode_batch([item]) == expected
    assert bridge._encode_batch([dict(item, events=[], keyswitches=[])]) == expected


@pytest.mark.parametrize('event', [
    [-1, 'program', 0, 2], [3, 'program', 0, 2], [float('nan'), 'program', 0, 2],
    [0, 'program', 16, 0], [0, 'program', 0, 128], [0, 'program', 0, 0, 0],
    [0, 'cc', True, 11, 5], [0, 'cc', 0, -1, 2], [0, 'cc', 0, 1, 128], [0, 'cc', 0, 1],
    [0, 'bend', 0, -8193], [0, 'bend', 0, 8192], [0, 'bend', 0, 1.0], [0, 'other', 1, 0], None,
])
def test_expressive_invalid_event(batch_host, event):
    items = batch_host[-1]
    items[1]['events'] = [event]
    with pytest.raises(ValueError):
        bridge._encode_batch(items)


def test_expressive_limits_and_overlap(batch_host):
    items = batch_host[-1]
    for extra in (dict(keyswitches=[[.25, 1, 0, 60, 1]]), dict(keyswitches=None), dict(events={}),
                  dict(keyswitches=[[i/1000, (i+1)/1000, 1, 12, 1] for i in range(2045)])):
        with pytest.raises(ValueError):
            bridge._encode_batch([items[0], dict(items[1], **extra)])
    items[0]['events'] = [[0, 'program', 0, 1]] * 2048
    bridge._encode_batch(items)
    items[1]['events'] = [[0, 'program', 0, 2]]
    with pytest.raises(ValueError):
        bridge._encode_batch(items)


@pytest.mark.parametrize('bad', ['3\tcc\t0\t1\t2', '0\tcc\t0\t1\t128', '0\tbend\t0\t8192',
                                 '0\tprogram\t16\t1', '0\tother\t0\t1'])
def test_expressive_lua_preflight(batch_host, monkeypatch, bad):
    state, apply, enable, items = batch_host
    enable()
    items[1]['events'] = [[0, 'program', 0, 1]]
    wire = bridge._encode_batch(items).removesuffix('0\tprogram\t0\t1') + bad
    monkeypatch.setattr(bridge, '_encode_batch', lambda _: wire)
    assert 'error' in apply()
    assert state.blocks == 0 and len(state['items']) == 0


def test_batch_preflight(batch_host):
    state, apply, enable, items = batch_host
    assert 'read-only' in apply()['error']
    enable()
    state.state = 1
    assert 'stopped' in apply()['error']
    state.state = 0
    items[1]['track_guid'] = '{00000000-0000-0000-0000-000000000000}'
    assert 'track not found' in apply()['error']
    assert state.blocks == 0 and len(state['items']) == 0


def test_batch_one_block_and_replay_refusal(batch_host):
    state, apply, enable, items = batch_host
    enable()
    result = apply()
    assert result['status'] == 'ok', result
    assert [i['note_count'] for i in result['items']] == [2, 2]
    assert result['items'][0]['name'] == items[0]['name']
    assert state['items'][2].notes[2][4] == 240
    assert 'overlap' in apply()['error']
    assert state.blocks == 1 and state.depth == 0 and len(state['items']) == 2


@pytest.mark.parametrize('failure', ['fail_insert', 'corrupt'])
def test_batch_rollback(batch_host, failure):
    state, apply, enable, _ = batch_host
    enable()
    state[failure] = True
    assert 'rolled back' in apply()['error']
    assert len(state['items']) == 0 and state.depth == 0
    state.refuse = True
    assert 'rollback incomplete' in apply()['error']
    assert state.depth == 0


def test_health_is_read_only_and_reports_capabilities(host):
    vm, send, enable_writes, project = host
    directory = project.parent / '.reascript-mcp'
    result = bridge.command(str(project), 'health', directory=directory)
    assert result['status'] == 'ok' and result['writable'] is False
    assert set(result['operations']) == set(bridge.SCHEMA) | {'inspect', 'mute', 'volume_db', 'stop'}
    assert 'tracks' not in result and 'session' not in result
    enable_writes()
    assert send('health')['writable'] is True
    vm.globals().state = 5
    assert send('health')['recording'] is True
    assert vm.globals().depth == 0 and vm.globals().track.D_VOL == 1
    (directory / 'writable').unlink()
    assert send('health')['writable'] is False
    vm.globals().project = 'other.RPP'
    assert send('health')['error'] == 'wrong active project'


def test_health_cannot_keep_writable_session_alive(host):
    vm, send, enable_writes, _ = host
    enable_writes()
    vm.globals().now += 400
    assert send('health')['writable'] is True
    vm.globals().now += 250
    vm.globals().tick()
    assert send('health')['status'] == 'expired'


def test_idle_health_and_session_rotation(host, monkeypatch):
    vm, send, _, project = host
    directory = project.parent / '.reascript-mcp'
    vm.globals().now = 601
    vm.globals().tick()
    assert send('health')['status'] == 'expired'
    bridge.prepare(directory=directory)
    # A newly prepared but not yet started bridge is not proven expired.
    clock = iter([0, 5])
    monkeypatch.setattr(bridge.time, 'monotonic', lambda: next(clock))
    assert send('health')['status'] == 'timeout'


def test_fx_state_and_display(host):
    vm, send, enable_writes, _ = host
    guid = send()["tracks"][0]["guid"]
    vm.execute("""
      local r = reaper
      local value = .43
      r.TrackFX_GetCount=function() return 3 end
      r.TrackFX_GetFXGUID=function(_,i) return '{123E4567-E89B-12D3-A456-42661417401'..i..'}' end
      r.TrackFX_GetFXName=function() return true,'Test FX' end
      r.TrackFX_GetPreset=function() return false,'' end
      r.TrackFX_GetPresetIndex=function() return -1,0 end
      r.TrackFX_GetNumParams=function() return 2 end
      r.TrackFX_GetEnabled=function(_,i) return i~=1 end
      r.TrackFX_GetOffline=function(_,i) return i==2 end
      r.TrackFX_GetParamName=function(_,i,p) return true,'Control '..p end
      r.TrackFX_GetParamNormalized=function() return value end
      r.TrackFX_GetFormattedParamValue=function(_,i,p,buf)
        assert(buf=='')
        if p==1 then return false,'' end
        return true,value==.43 and '2.4 kHz' or '"wide"'
      end
      r.TrackFX_SetParamNormalized=function(_,i,p,v) value=v; return true end
    """)
    fx = send("fx_list", guid)["fx"]
    assert [(f["enabled"], f["offline"]) for f in fx] == [
        (True, False), (False, False), (True, True)]
    target = fx[0]["guid"]
    params = send("params", guid, [target, 0])["params"]
    assert [p["display"] for p in params] == ["2.4 kHz", ""]
    assert params[0]["value"] == .43
    change = [target, 0, .5]
    assert "read-only" in send("set_param", guid, change)["error"]
    enable_writes()
    result = send("set_param", guid, change)
    assert result["value"] == .5
    assert result["display"] == {"before": "2.4 kHz", "after": '"wide"'}
    assert send("params", guid, [target, 0])["params"][0]["display"] == '"wide"'
    assert vm.globals().depth == 0


def test_round_trip(host):
    vm, send, enable_writes, project = host
    info = send()
    assert info["tracks"][0]["name"] == 'A"B'
    guid = info["tracks"][0]["guid"]
    assert send("mute", guid, True)["status"] == "error"
    assert send("transport")["playing"] is False
    assert send("fx_list",guid)["fx"] == []
    assert send("takes",guid)["takes"] == []
    assert "read-only" in send("play")["error"]
    enable_writes()
    vm.globals().state = 4
    assert "recording" in send("mute", guid, True)["error"]
    vm.globals().state = 0
    vm.globals().project = "other"
    assert "wrong" in send("mute", guid, True)["error"]
    vm.globals().project = str(project)
    assert send("mute", guid, True)["before"] == 0
    assert send()["tracks"][0]["mute"] is True
    assert send("volume_db", guid, -6)["after"] == pytest.approx(10**(-6/20))
    vm.globals().failed = True
    assert "verification" in send("mute", guid, False)["error"]
    assert vm.globals().depth == 0
    vm.execute("""
      reaper.ValidatePtr=function() return true end
      reaper.EnumProjects=function(i) if i==-1 or i==0 then return 1,project elseif i==1 then return 2,'other' end end
      reaper.GetPlayStateEx=function(p) if p==2 then return other end return state end
      reaper.GetNumAudioInputs=function() return 2 end
      other=4; stops=0; failed=false
      track.I_RECARM=1; track.I_RECMODE=1; track.I_RECMON=0; track.I_RECINPUT=-1
      reaper.Main_OnCommandEx=function(op)
        if op==1013 then state=4 else stops=stops+1; if stops>1 then state=0 end end
      end
    """)
    assert 'recording' in send('bounce','',[0,1])['error']
    vm.globals().other = 0
    assert send('record',guid,30)['status']=='error'
    vm.globals().track.I_RECARM = 0
    assert send('arm',guid,0)['status']=='ok'
    vm.globals().track.I_RECINPUT = 1
    assert send('record',guid,30)['status']=='error'
    vm.globals().track.I_RECINPUT = 0
    assert send('record',guid,30)['status']=='ok'
    vm.globals().now += 40
    vm.globals().tick()
    assert vm.globals().state == 4 and vm.globals().stops == 1
    vm.globals().failed = True
    vm.globals().tick()
    assert vm.globals().state == 0 and vm.globals().track.I_RECARM == 1
    vm.globals().failed = False
    vm.globals().tick()
    assert vm.globals().track.I_RECARM == 0
    assert send("stop")["status"] == "ok"

def test_metre(host):
    vm, send, enable, project = host
    vm.execute("""
      local r=reaper
      marks={{0,7,4}}
      r.EnumProjects=function(i) if i<=0 then return 1,project end end
      r.CountTempoTimeSigMarkers=function() return #marks end
      r.GetTempoTimeSigMarker=function(_,i) return true,marks[i+1][1],0,0,120,0,0,false end
      r.CountMediaItems=function() return 1 end
      r.GetMediaItem=function() return {D_POSITION=0,D_LENGTH=length or 3} end
      r.GetMediaItemInfo_Value=function(it,k) return it[k] end
      r.TimeMap_GetMeasureInfo=function(_,i)
        local t,n,d=0,7,4
        for b=0,i do
          for _,m in ipairs(marks) do if m[1]==t then n,d=m[2],m[3] end end
          if b<i then t=t+n*2/d end
        end
        return t,t*2,t*2+n*4/d,n,d,120
      end
      r.SetTempoTimeSigMarker=function(_,idx,t,_,_,bpm,n,d)
        marks[#marks+1]={t,wrong and 5 or n,d};return true
      end
      r.DeleteTempoTimeSigMarker=function(_,i) table.remove(marks,i+1);return true end
    """)
    def add(bar, n):
        return send('add_metre', '', [bar, n, 4])
    assert send('metre', '', 1)['numerator'] == 7
    assert add(9, 3)['status'] == 'error'
    for value in ([0, 3, 4], [1, 0, 4], [2, 3, 5]):
        with pytest.raises(ValueError):
            bridge.command(str(project), 'add_metre', '', value)
    enable()
    assert add(1, 3)['status'] == 'error'
    vm.globals().length = 29
    assert add(9, 3)['status'] == 'error'
    vm.globals().length = 28
    vm.globals().wrong = True
    assert add(9, 3)['status'] == 'error' and len(vm.globals().marks) == 1
    vm.globals().wrong = False
    assert add(9, 3)['seconds'] == 28
    assert add(17, 7)['seconds'] == 40
    assert [send('metre', '', i)['numerator'] for i in (8, 9, 17)] == [7, 3, 7]
    assert send('metre', '', 18)['start_qn'] == 87
    assert vm.globals().depth == 0

def test_arrangement_sources(host):
    vm, send, _, _ = host
    vm.execute("""
      local r=reaper
      r.CountMediaItems=function() return 2 end
      r.GetMediaItem=function(_,i) return i end
      r.GetMediaItemInfo_Value=function(i,k) return k=='C_LOCK' and i or 2 end
      r.GetItemStateChunk=function(i) return true,'POOLEDEVTS {'..(shared and 0 or i)..'}' end
      r.CountTakes=function() return 1 end
      r.GetTake=function(i) return i end
      r.GetMediaItemTakeInfo_Value=function(i,k) return i+.25 end
      r.GetSetMediaItemTakeInfo_String=function(i) return true,tostring(i) end
    """)
    items = send('arrangement_sources')['items']
    assert not items[0]['shared_pool'] and items[1]['locked']
    assert items[1]['takes'][0]['offset'] == 1.25
    vm.globals().shared = True
    assert all(it['shared_pool'] for it in send('arrangement_sources')['items'])
