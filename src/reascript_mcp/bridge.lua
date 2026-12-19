local DIR = os.getenv("HOME") .. "/.reascript-mcp"
local SESSION_FILE = DIR .. "/session"
local REQUEST = DIR .. "/request"
local PROCESSING = DIR .. "/processing"
local WRITABLE = DIR .. "/writable"

local POLL_INTERVAL = 0.08
local IDLE_TIMEOUT = 600

local function read_file(path)
  local f = io.open(path, "rb")
  if not f then return nil end
  local data = f:read("a")
  f:close()
  return data
end

local function is_hex32(s)
  return type(s) == "string" and #s == 32 and s:match("^[0-9a-f]+$") ~= nil
end

local session = read_file(SESSION_FILE)
if not is_hex32(session) then return end
local allow = read_file(WRITABLE) == session

-- JSON helpers -------------------------------------------------------------

local ESCAPES = { ['"'] = '\\"', ["\\"] = "\\\\", ["\n"] = "\\n", ["\r"] = "\\r", ["\t"] = "\\t" }

local function jstr(s)
  s = tostring(s):gsub('[%c"\\]', function(c)
    return ESCAPES[c] or string.format("\\u%04x", c:byte())
  end)
  return '"' .. s .. '"'
end

local function jnum(n)
  return string.format("%.17g", n)
end

local function write_reply(id, err, extra)
  local body
  if err then
    body = '{"id":' .. jstr(id) .. ',"status":"error","error":' .. jstr(err) .. "}"
  else
    body = '{"id":' .. jstr(id) .. ',"status":"ok"' .. (extra or "") .. "}"
  end
  local tmp = DIR .. "/" .. id .. ".tmp"
  local f = io.open(tmp, "wb")
  if not f then return end
  f:write(body)
  f:close()
  os.rename(tmp, DIR .. "/" .. id .. ".reply")
end

-- Operations ---------------------------------------------------------------

local function inspect(proj)
  local tracks = {}
  for i = 0, reaper.CountTracks(proj) - 1 do
    local tr = reaper.GetTrack(proj, i)
    local _, name = reaper.GetSetMediaTrackInfo_String(tr, "P_NAME", "", false)
    tracks[#tracks + 1] = string.format(
      '{"guid":%s,"name":%s,"mute":%s,"gain":%s}',
      jstr(reaper.GetTrackGUID(tr)),
      jstr(name),
      tostring(reaper.GetMediaTrackInfo_Value(tr, "B_MUTE") ~= 0),
      jnum(reaper.GetMediaTrackInfo_Value(tr, "D_VOL"))
    )
  end
  return string.format(
    ',"dirty":%s,"transport":%d,"tracks":[%s]',
    tostring(reaper.IsProjectDirty(proj) ~= 0),
    reaper.GetPlayStateEx(proj),
    table.concat(tracks, ",")
  )
end

local function find_track(proj, guid)
  if not guid:match("^{%x%x%x%x%x%x%x%x%-%x%x%x%x%-%x%x%x%x%-%x%x%x%x%-%x%x%x%x%x%x%x%x%x%x%x%x}$") then
    error("invalid GUID", 0)
  end
  local found
  for i = 0, reaper.CountTracks(proj) - 1 do
    local tr = reaper.GetTrack(proj, i)
    if reaper.GetTrackGUID(tr) == guid then
      if found then error("GUID not unique", 0) end
      found = tr
    end
  end
  if not found or not reaper.ValidatePtr2(proj, found, "MediaTrack*") then
    error("track not found", 0)
  end
  return found
end

local function parse_target(op, value)
  if op == "mute" then
    if value ~= "1" and value ~= "0" then error("mute value must be 1 or 0", 0) end
    return "B_MUTE", tonumber(value), "MCP mute track"
  end
  if not value:match("^-?%d+%.?%d*$") then error("invalid dB value", 0) end
  local db = tonumber(value)
  if not db or db < -150 or db > 12 then error("dB out of range -150..12", 0) end
  return "D_VOL", 10 ^ (db / 20), "MCP set track volume"
end

local function edit(proj, op, guid, value)
  if not allow or read_file(WRITABLE) ~= session then error("bridge is read-only", 0) end
  if reaper.GetPlayStateEx(proj) & 4 ~= 0 then error("refusing edit while recording", 0) end
  local param, target, label = parse_target(op, value)
  local tr = find_track(proj, guid)

  local before = reaper.GetMediaTrackInfo_Value(tr, param)
  if math.abs(before - target) > 1e-9 then
    reaper.Undo_BeginBlock2(proj)
    local ok, err = pcall(reaper.SetMediaTrackInfo_Value, tr, param, target)
    reaper.Undo_EndBlock2(proj, label, -1)
    if not ok then error(tostring(err), 0) end
    if not err then error("REAPER refused edit", 0) end
  end

  local after = reaper.GetMediaTrackInfo_Value(tr, param)
  if math.abs(after - target) > 1e-7 * math.max(0.000001, math.abs(target)) then
    error("readback verification failed", 0)
  end
  return string.format(',"before":%s,"after":%s', jnum(before), jnum(after))
end

-- Request handling ---------------------------------------------------------

local function split_lines(s)
  local lines, pos = {}, 1
  while true do
    local nl = s:find("\n", pos, true)
    if not nl then
      lines[#lines + 1] = s:sub(pos)
      return lines
    end
    lines[#lines + 1] = s:sub(pos, nl - 1)
    pos = nl + 1
  end
end

local function undo(proj,label,fn)
  reaper.Undo_BeginBlock2(proj)
  local ok,err=pcall(fn)
  reaper.Undo_EndBlock2(proj,label,-1)
  if not ok then error(err,0) end
end

local function transport(proj, tr, op, a)
  local function num(s, name)
    local n = tonumber(s)
    assert(n and n == n and n ~= math.huge and n ~= -math.huge, name .. " must be a finite number")
    return n
  end

  local function loop_bounds()
    local s, e = reaper.GetSet_LoopTimeRange2(proj, false, true, 0, 0, false)
    return s, e
  end

  local function state()
    local ps = reaper.GetPlayState()
    local cur = (ps & 1) ~= 0 and reaper.GetPlayPosition() or reaper.GetCursorPosition()
    local ls, le = loop_bounds()
    local rep = reaper.GetSetRepeatEx(proj, -1) == 1
    return ',"cursor":' .. jnum(reaper.GetCursorPositionEx(proj)) ..
      ',"play_position":' .. jnum(cur) ..
      ',"playing":' .. tostring((ps & 1) ~= 0) ..
      ',"repeat":' .. tostring(rep) ..
      ',"loop_start":' .. jnum(ls) ..
      ',"loop_end":' .. jnum(le)
  end

  a = a or {}

  if op == "transport" then
    return state()

  elseif op == "play" then
    reaper.OnPlayButton()
    assert((reaper.GetPlayState() & 1) ~= 0, "playback did not start")
    return state()

  elseif op == "halt" then
    reaper.OnStopButton()
    assert((reaper.GetPlayState() & 1) == 0, "playback did not stop")
    return state()

  elseif op == "repeat" then
    assert(a[1] == "0" or a[1] == "1", "repeat arg must be 0 or 1")
    local want = tonumber(a[1])
    reaper.GetSetRepeatEx(proj, want)
    assert(reaper.GetSetRepeatEx(proj, -1) == want, "repeat readback mismatch")
    return state()

  elseif op == "cursor" then
    local t = num(a[1], "cursor seconds")
    assert(t >= 0, "cursor seconds must be >= 0")
    reaper.SetEditCurPos2(proj, t, true, false)
    assert(math.abs(reaper.GetCursorPositionEx(proj) - t) < 1e-6, "cursor readback mismatch")
    return state()

  elseif op == "marker" then
    local id = num(a[1], "marker id")
    assert(id == math.floor(id), "marker id must be an integer")
    local found
    local i = 0
    while true do
      local ret, isrgn, pos, _, _, idx = reaper.EnumProjectMarkers3(proj, i)
      if ret == 0 then break end
      if not isrgn and idx == id then found = pos break end
      i = i + 1
    end
    assert(found, "marker not found: " .. tostring(id))
    reaper.SetEditCurPos2(proj, found, true, false)
    assert(math.abs(reaper.GetCursorPositionEx(proj) - found) < 1e-6, "cursor readback mismatch")
    return state()

  elseif op == "loop" then
    local b1, b2 = num(a[1], "start bar"), num(a[2], "end bar")
    assert(b1 == math.floor(b1) and b2 == math.floor(b2), "bars must be integers")
    assert(b1 >= 1 and b2 >= b1, "bars must satisfy 1 <= start <= end")
    -- 1-based inclusive: start of bar b1 to start of bar b2+1
    local s = reaper.TimeMap2_beatsToTime(proj, 0, b1 - 1)
    local e = reaper.TimeMap2_beatsToTime(proj, 0, b2)
    assert(e > s, "loop end must be after start")
    reaper.GetSet_LoopTimeRange2(proj, true, true, s, e, false)
    reaper.GetSetRepeatEx(proj, 1)
    local rs, re = loop_bounds()
    assert(math.abs(rs - s) < 1e-6 and math.abs(re - e) < 1e-6, "loop readback mismatch")
    assert(reaper.GetSetRepeatEx(proj, -1) == 1, "repeat readback mismatch")
    return state()
  end

  error("unknown transport op: " .. tostring(op))
end

local function fx(proj, tr, op, a)
  local function find(guid)
    assert(type(guid) == "string" and guid ~= "", "FX GUID required")
    for i = 0, reaper.TrackFX_GetCount(tr) - 1 do
      if reaper.TrackFX_GetFXGUID(tr, i) == guid then return i end
    end
    error("FX not found on track: " .. guid)
  end
  local function int(s, what)
    local n = tonumber(s)
    assert(n and n % 1 == 0 and n >= 0, what .. " must be a non-negative integer")
    return math.floor(n)
  end
  local function display(i, p)
    local _, text = reaper.TrackFX_GetFormattedParamValue(tr, i, p, "")
    return jstr(text or "")
  end
  local function presets(i)
    local _, n = reaper.TrackFX_GetPresetIndex(tr, i)
    return n or 0
  end

  if op == "fx_list" then
    local items = {}
    for i = 0, reaper.TrackFX_GetCount(tr) - 1 do
      local _, name = reaper.TrackFX_GetFXName(tr, i, "")
      local _, preset = reaper.TrackFX_GetPreset(tr, i, "")
      items[#items + 1] = string.format(
        '{"index":%d,"guid":%s,"name":%s,"preset":%s,"preset_count":%s,"param_count":%s,"enabled":%s,"offline":%s}',
        i, jstr(reaper.TrackFX_GetFXGUID(tr, i)), jstr(name), jstr(preset or ""),
        jnum(presets(i)), jnum(reaper.TrackFX_GetNumParams(tr, i)),
        tostring(reaper.TrackFX_GetEnabled(tr, i)), tostring(reaper.TrackFX_GetOffline(tr, i)))
    end
    return ',"fx_count":' .. #items .. ',"fx":[' .. table.concat(items, ",") .. "]"

  elseif op == "params" then
    local i = find(a[1])
    local start = int(a[2], "start")
    local total = reaper.TrackFX_GetNumParams(tr, i)
    assert(start < total or (start == 0 and total == 0), "start out of range (param_count=" .. total .. ")")
    local items = {}
    for p = start, math.min(start + 32, total) - 1 do
      local _, name = reaper.TrackFX_GetParamName(tr, i, p, "")
      items[#items + 1] = string.format('{"index":%d,"name":%s,"value":%s,"display":%s}',
        p, jstr(name), jnum(reaper.TrackFX_GetParamNormalized(tr, i, p)), display(i, p))
    end
    return string.format(',"param_count":%d,"start":%d,"params":[%s]',
      total, start, table.concat(items, ","))

  elseif op == "set_param" then
    local i = find(a[1])
    local p = int(a[2], "param index")
    local v = tonumber(a[3])
    assert(v and v >= 0 and v <= 1, "value must be a number in [0,1]")
    assert(p < reaper.TrackFX_GetNumParams(tr, i), "param index out of range")
    local before = display(i, p)
    local got
    undo(proj, "MCP: set FX param", function()
      assert(reaper.TrackFX_SetParamNormalized(tr, i, p, v), "SetParamNormalized failed")
      got = reaper.TrackFX_GetParamNormalized(tr, i, p)
    end)
    assert(got and math.abs(got - v) <= 0.00001, "readback mismatch: wanted " .. v .. " got " .. tostring(got))
    local _, name = reaper.TrackFX_GetParamName(tr, i, p, "")
    return string.format(',"param":%d,"name":%s,"value":%s,"display":{"before":%s,"after":%s}',
      p, jstr(name), jnum(got), before, display(i, p))

  elseif op == "set_preset" then
    local i = find(a[1])
    local name = a[2]
    assert(type(name) == "string" and name ~= "", "preset name required")
    local got
    undo(proj, "MCP: set FX preset", function()
      assert(reaper.TrackFX_SetPreset(tr, i, name), "preset not found: " .. name)
      local _, cur = reaper.TrackFX_GetPreset(tr, i, "")
      got = cur
    end)
    assert(got == name, "readback mismatch: wanted " .. name .. " got " .. tostring(got))
    return ',"preset":' .. jstr(got)
  end

  error("unknown fx op: " .. tostring(op))
end

local function midi(proj,tr,op,a)
  local function int(i,lo,hi,name)
    local v=math.tointeger(tonumber(a[i]))
    assert(v and v>=lo and v<=hi,name.." invalid")
    return v
  end
  local function find(g)
    for i=0,reaper.CountTrackMediaItems(tr)-1 do
      local it=reaper.GetTrackMediaItem(tr,i)
      local tk=reaper.GetActiveTake(it)
      if tk and reaper.TakeIsMIDI(tk) then
        local _,id=reaper.GetSetMediaItemTakeInfo_String(tk,"GUID","",false)
        if id==g then return tk,it end
      end
    end
    error("active MIDI take not found")
  end
  local function editable(tk,it,s,e)
    assert(s<e,"start must be < end")
    assert(reaper.GetMediaItemInfo_Value(it,"B_LOOPSRC")==0,"loop-source item not editable")
    local ok,ch=reaper.GetItemStateChunk(it,"",false)
    assert(ok and reaper.GetMediaItemInfo_Value(it,"C_LOCK")==0,"locked or unreadable item")
    assert(reaper.CountTakes(it)==1,"multi-take MIDI not editable")
    local pool=ch:match("POOLEDEVTS%s+({[%x%-]+})")
    if pool then
      local hits=0
      for i=0,reaper.CountMediaItems(proj)-1 do
        local valid,chunk=reaper.GetItemStateChunk(reaper.GetMediaItem(proj,i),"",false)
        assert(valid,"cannot verify MIDI pool")
        for id in chunk:gmatch("POOLEDEVTS%s+({[%x%-]+})") do
          if id==pool then hits=hits+1 end
        end
      end
      assert(hits==1,"pooled MIDI not editable")
    end
    local p=reaper.GetMediaItemInfo_Value(it,"D_POSITION")
    local l=reaper.GetMediaItemInfo_Value(it,"D_LENGTH")
    local ts=reaper.MIDI_GetProjTimeFromPPQPos(tk,s)
    local te=reaper.MIDI_GetProjTimeFromPPQPos(tk,e)
    assert(ts>=p-1e-6 and te<=p+l+1e-6,"note outside item bounds")
  end
  local function find_note(tk,s,e,c,p,v,sel,mut)
    for i=0,select(2,reaper.MIDI_CountEvts(tk))-1 do
      local ok,sl,mu,ns,ne,nc,np,nv=reaper.MIDI_GetNote(tk,i)
      if ok and ns==s and ne==e and nc==c and np==p and nv==v
        and (sel==nil or sl==sel) and (mut==nil or mu==mut) then return i end
    end
  end
  local function jnote(i,tk)
    local _,sl,mu,s,e,c,p,v=reaper.MIDI_GetNote(tk,i)
    return string.format('{"index":%d,"start":%s,"end":%s,"channel":%d,"pitch":%d,"velocity":%d,"selected":%s,"muted":%s}',
      i,jnum(s),jnum(e),c,p,v,tostring(sl),tostring(mu))
  end
  if op=="takes" then
    local out={}
    for i=0,reaper.CountTrackMediaItems(tr)-1 do
      local it=reaper.GetTrackMediaItem(tr,i)
      local tk=reaper.GetActiveTake(it)
      if tk and reaper.TakeIsMIDI(tk) then
        local _,g=reaper.GetSetMediaItemTakeInfo_String(tk,"GUID","",false)
        local _,n=reaper.MIDI_CountEvts(tk)
        out[#out+1]='{"take":'..jstr(g)..',"notes":'..n..',"position":'..jnum(reaper.GetMediaItemInfo_Value(it,"D_POSITION"))..'}'
      end
    end
    return ',"takes":['..table.concat(out,",")..']'
  elseif op=="notes" then
    local tk=find(a[1])
    local off=int(2,0,2^31,"offset")
    local n=select(2,reaper.MIDI_CountEvts(tk))
    local out={}
    for i=off,math.min(off+64,n)-1 do out[#out+1]=jnote(i,tk) end
    return ',"total":'..n..',"offset":'..off..',"notes":['..table.concat(out,",")..']'
  elseif op=="insert_note" then
    local tk,it=find(a[1])
    local s,e=int(2,0,2^40,"start"),int(3,0,2^40,"end")
    local c,p,v=int(4,0,15,"channel"),int(5,0,127,"pitch"),int(6,1,127,"velocity")
    editable(tk,it,s,e)
    local before=select(2,reaper.MIDI_CountEvts(tk))
    local idx
    undo(proj,"Insert MIDI note",function()
      assert(reaper.MIDI_InsertNote(tk,false,false,s,e,c,p,v,true),"insert failed")
      reaper.MIDI_Sort(tk)
      assert(select(2,reaper.MIDI_CountEvts(tk))==before+1,"note count mismatch")
      idx=find_note(tk,s,e,c,p,v,false,false)
      assert(idx,"inserted note readback failed")
      reaper.UpdateItemInProject(it)
    end)
    return ',"note":'..jnote(idx,tk)
  elseif op=="edit_note" then
    local tk,it=find(a[1])
    local i=int(2,0,2^31,"index")
    local s,e,c,p,v=int(3,0,2^40,"start"),int(4,0,2^40,"end"),int(5,0,15,"channel"),int(6,0,127,"pitch"),int(7,1,127,"velocity")
    local ns,ne,np,nv=int(8,0,2^40,"newStart"),int(9,0,2^40,"newEnd"),int(10,0,127,"newPitch"),int(11,1,127,"newVelocity")
    local before=select(2,reaper.MIDI_CountEvts(tk))
    assert(i<before,"index out of range")
    local ok,sl,mu,cs,ce,cc,cp,cv=reaper.MIDI_GetNote(tk,i)
    assert(ok and cs==s and ce==e and cc==c and cp==p and cv==v,"stale note: current values differ from expected")
    editable(tk,it,ns,ne)
    local idx
    undo(proj,"Edit MIDI note",function()
      assert(reaper.MIDI_SetNote(tk,i,nil,nil,ns,ne,nil,np,nv,true),"edit failed")
      reaper.MIDI_Sort(tk)
      assert(select(2,reaper.MIDI_CountEvts(tk))==before,"note count mismatch")
      idx=find_note(tk,ns,ne,c,np,nv,sl,mu)
      assert(idx,"edited note readback failed")
      reaper.UpdateItemInProject(it)
    end)
    return ',"note":'..jnote(idx,tk)
  end
  error("unknown midi op: "..tostring(op))
end

local function bounce(proj,tr,op,a)
  local ok0,fn=false,nil
  local i=0
  while true do
    local p,f=reaper.EnumProjects(i,"")
    if not p then break end
    if p==proj then ok0,fn=true,f end
    i=i+1
  end
  if not ok0 or not fn or not fn:gsub("\\","/"):match("/Preview%.RPP$") then
    error("bounce only allowed on scratch Preview.RPP project")
  end
  if reaper.GetPlayStateEx(proj)~=0 then error("project must be stopped") end
  local s,e=tonumber(a and a[1]),tonumber(a and a[2])
  if not s or not e or s<0 or e<=s or e-s>600 then error("invalid render range") end
  if tr and not reaper.ValidatePtr2(proj,tr,"MediaTrack*") then error("invalid track") end

  local nums={"RENDER_SETTINGS","RENDER_BOUNDSFLAG","RENDER_STARTPOS","RENDER_ENDPOS",
    "RENDER_CHANNELS","RENDER_SRATE","RENDER_ADDTOPROJ","RENDER_NORMALIZE","RENDER_TAILFLAG","RENDER_DITHER"}
  local strs={"RENDER_FILE","RENDER_PATTERN","RENDER_FORMAT","RENDER_FORMAT2"}
  local savedN,savedS,solos={}, {}, {}
  for _,k in ipairs(nums) do savedN[k]=reaper.GetSetProjectInfo(proj,k,0,false) end
  for _,k in ipairs(strs) do
    local _,v=reaper.GetSetProjectInfo_String(proj,k,"",false)
    savedS[k]=v or ""
  end
  for n=0,reaper.CountTracks(proj)-1 do
    local t=reaper.GetTrack(proj,n)
    solos[t]=reaper.GetMediaTrackInfo_Value(t,"I_SOLO")
  end

  local guid=reaper.genGuid(""):gsub("[^%w]","")
  local pattern="bounce_"..guid
  local path=DIR.."/"..pattern..".wav"
  local pre=io.open(path,"rb")
  if pre then pre:close() error("output file already exists") end

  local ok,err=pcall(function()
    local function setN(k,v) reaper.GetSetProjectInfo(proj,k,v,true) end
    local function setS(k,v) reaper.GetSetProjectInfo_String(proj,k,v,true) end
    setN("RENDER_SETTINGS",0)
    setN("RENDER_BOUNDSFLAG",0)
    setN("RENDER_STARTPOS",s)
    setN("RENDER_ENDPOS",e)
    setN("RENDER_CHANNELS",2)
    setN("RENDER_SRATE",48000)
    setN("RENDER_ADDTOPROJ",0)
    setN("RENDER_NORMALIZE",0)
    setN("RENDER_TAILFLAG",0)
    setN("RENDER_DITHER",0)
    setS("RENDER_FILE",DIR)
    setS("RENDER_PATTERN",pattern)
    setS("RENDER_FORMAT","ZXZhdyAAAAA=")
    setS("RENDER_FORMAT2","")
    if tr then
      for t in pairs(solos) do reaper.SetMediaTrackInfo_Value(t,"I_SOLO",0) end
      reaper.SetMediaTrackInfo_Value(tr,"I_SOLO",2)
    end
    local valid,targets=reaper.GetSetProjectInfo_String(proj,"RENDER_TARGETS","",false)
    assert(valid and targets==path,"render target mismatch: "..tostring(targets))
    reaper.Main_OnCommandEx(42230,0,proj)
  end)

  for t,v in pairs(solos) do
    if reaper.ValidatePtr2(proj,t,"MediaTrack*") then reaper.SetMediaTrackInfo_Value(t,"I_SOLO",v) end
  end
  for _,k in ipairs(nums) do reaper.GetSetProjectInfo(proj,k,savedN[k],true) end
  for _,k in ipairs(strs) do reaper.GetSetProjectInfo_String(proj,k,savedS[k],true) end

  if not ok then error(err) end
  local f=io.open(path,"rb")
  if not f then error("rendered file missing") end
  local size=f:seek("end")
  f:close()
  if not size or size<=44 then error("rendered file empty") end
  return ',"file":'..jstr(path)
end

local armed
local rec -- bridge-owned bounded recording: {proj, tr, deadline, stopped}

local function projok(p)
  return p ~= nil and reaper.ValidatePtr(p, "ReaProject*")
end

local function trackok(p, t)
  return t ~= nil and reaper.ValidatePtr2(p, t, "MediaTrack*")
end

local function armed_count(proj)
  local n = 0
  for i = 0, reaper.CountTracks(proj) - 1 do
    if reaper.GetMediaTrackInfo_Value(reaper.GetTrack(proj, i), "I_RECARM") ~= 0 then n = n + 1 end
  end
  return n
end

local function external_recording()
  local i = 0
  while true do
    local p = reaper.EnumProjects(i, "")
    if not p then return false end
    if (reaper.GetPlayStateEx(p) & 4) ~= 0 then return true end
    i = i + 1
  end
end

-- called from the outer tick (watchdog(false)) and atexit (watchdog(true))
local function watchdog(force)
  local r = rec
  if not r then return end
  if not projok(r.proj) then rec = nil return end
  if force or r.stopped or reaper.time_precise() >= r.deadline or (reaper.GetPlayStateEx(r.proj) & 4)==0 then
    if not r.stopped then
      if (reaper.GetPlayStateEx(r.proj) & 4) ~= 0 then reaper.Main_OnCommandEx(40667, 0, r.proj) end
      if (reaper.GetPlayStateEx(r.proj) & 4) ~= 0 then return end
      r.stopped = true
    end
    if trackok(r.proj, r.tr) then
      reaper.SetMediaTrackInfo_Value(r.tr, "I_RECARM", 0)
      if reaper.GetMediaTrackInfo_Value(r.tr, "I_RECARM") ~= 0 then return end
    end
    rec = nil
  end
end

local function recording(proj, tr, op, a)
  a = a or {}
  local function fail(m) error(m,0) end
  if not projok(proj) then return fail("invalid project") end
  if op == "inputs" then
    local t = {}
    for i = 0, reaper.GetNumAudioInputs() - 1 do
      t[#t + 1] = jstr(reaper.GetInputChannelName(i) or "")
    end
    return ',"ok":true,"inputs":[' .. table.concat(t, ",") .. "]"
  end
  if not trackok(proj, tr) then return fail("invalid track") end
  local function info(k) return reaper.GetMediaTrackInfo_Value(tr, k) end
  local function set(k, v) reaper.SetMediaTrackInfo_Value(tr, k, v) end
  local mine = rec and rec.tr == tr and rec.proj == proj
  if op=="arm" and reaper.GetPlayStateEx(proj)~=0 then error("stop first") end

  if op == "arm" then
    local idx = math.tointeger(a[1])
    if not idx or idx < 0 or idx >= reaper.GetNumAudioInputs() then return fail("bad input index") end
    if rec then return fail("recording pending") end
    if reaper.CountTrackMediaItems(tr) > 0 then return fail("track not empty") end
    if info("I_RECARM") ~= 0 then return fail("track already armed") end
    if armed_count(proj) > 0 then return fail("other tracks armed") end
    set("I_RECINPUT", idx) -- mono hardware input (no 1024 stereo flag)
    set("I_RECMODE", 0)
    set("I_RECMON", 0)
    assert(info("I_RECINPUT")==idx and info("I_RECMODE")==0 and info("I_RECMON")==0,"input setup failed")
    set("I_RECARM", 1)
    assert(info("I_RECARM")==1,"arm failed")
    armed = {proj=proj,tr=tr,guid=reaper.GetTrackGUID(tr),input=idx}
    return ',"ok":true,"armed":true,"input":' .. idx

  elseif op == "disarm" then
    if mine then return fail("recording in progress") end
    set("I_RECARM", 0)
    assert(info("I_RECARM")==0,"disarm failed")
    if armed and armed.tr==tr then armed=nil end
    return ',"ok":true,"armed":false'

  elseif op == "record" then
    local secs = tonumber(a[1])
    if not secs or secs < 1 or secs > 600 then return fail("seconds must be 1..600") end
    if rec then return fail("recording pending") end
    if info("I_RECARM") == 0 or armed_count(proj) ~= 1 then return fail("track must be the only armed track") end
    local m = info("I_RECMODE")
    if info("I_RECMON")~=0 then error("disable monitoring first") end
    if not armed or armed.proj~=proj or armed.tr~=tr or armed.guid~=reaper.GetTrackGUID(tr)
      or m~=0 or info("I_RECINPUT")~=armed.input or armed.input>=reaper.GetNumAudioInputs() then
      return fail("arm this mono input through the bridge first")
    end
    if reaper.GetPlayStateEx(proj) ~= 0 or external_recording() then return fail("transport not stopped") end
    if reaper.GetSetRepeatEx(proj, -1) ~= 0 then return fail("loop enabled") end
    if reaper.CountTrackMediaItems(tr) > 0 then return fail("track has items") end
    armed = nil
    rec = { proj = proj, tr = tr, deadline = reaper.time_precise() + secs }
    reaper.Main_OnCommandEx(1013, 0, proj)
    if (reaper.GetPlayStateEx(proj) & 4) == 0 then
      rec = nil
      set("I_RECARM", 0)
      return fail("recording did not start")
    end
    return ',"ok":true,"recording":true,"max_seconds":' .. secs

  elseif op == "finish" then
    if not rec or rec.proj ~= proj or not mine then return fail("no bridge recording") end
    rec.deadline = 0
    watchdog(true)
    assert(not rec,"stop or disarm pending")
    return ',"ok":true,"recording":false'

  elseif op == "recorded" then
    if mine then return fail("recording pending") end
    local t = {}
    for i = 0, reaper.CountTrackMediaItems(tr) - 1 do
      local it = reaper.GetTrackMediaItem(tr, i)
      for k = 0, reaper.CountTakes(it) - 1 do
        local take = reaper.GetTake(it, k)
        local src = take and reaper.GetMediaItemTake_Source(take)
        local p = src and reaper.GetMediaSourceFileName(src)
        if p and p ~= "" then t[#t + 1] = jstr(p) end
      end
    end
    return ',"ok":true,"paths":[' .. table.concat(t, ",") .. "]"
  end
  return fail("unknown op")
end

-- Items use absolute project quarter notes and relative note offsets.
local function plan_batch(proj, args)
  local pos, total, eventTotal = 0, 0, 0
  local function next_field()
    pos = pos + 1
    assert(args[pos], "missing batch field")
    return args[pos]
  end
  local function number(lo, hi, integer)
    local n = tonumber(next_field())
    assert(n and n >= lo and n <= hi and (not integer or math.tointeger(n)), "bad batch number")
    return n
  end
  local specs, counts = {}, {}
  local count = number(1, 32, true)
  for i = 1, count do
    local guid, name = next_field(), next_field()
    local track = find_track(proj, guid)
    assert(#name <= 128 and name:find("%S") and not name:find("%c"), "bad take name")
    local start, length = number(0, 1e6), number(0, 1e6)
    local left = reaper.TimeMap2_QNToTime(proj, start)
    local right = reaper.TimeMap2_QNToTime(proj, start + length)
    assert(right > left, "empty MIDI item")
    local function check(a, b)
      assert(left >= b - 1e-9 or right <= a + 1e-9, "item overlap on target track")
    end
    counts[track] = counts[track] or reaper.CountTrackMediaItems(track)
    for j = 0, counts[track] - 1 do
      local item = reaper.GetTrackMediaItem(track, j)
      local a = reaper.GetMediaItemInfo_Value(item, "D_POSITION")
      check(a, a + reaper.GetMediaItemInfo_Value(item, "D_LENGTH"))
    end
    for _, prev in ipairs(specs) do
      if prev.track == track then check(prev.left, prev.right) end
    end
    local notes, events = {}, {}
    local switches, eventCount = 0, 0
    if args[pos+1] == "expr" then
      next_field()
      switches = number(0, 2048 - total, true)
      eventCount = number(0, 2048 - eventTotal, true)
      eventTotal = eventTotal + eventCount
    end
    local size = number(1, 2048 - total - switches, true) + switches
    total = total + size
    for j = 1, size do
      local a, b = number(0, length), number(0, length)
      assert(a < b, "bad note range")
      notes[j] = {a, b, number(0, 15, true), number(0, 127, true), number(1, 127, true)}
    end
    table.sort(notes, function(a,b) return a[1] < b[1] end)
    local ends = {}
    for _, n in ipairs(notes) do
      local key = n[3]*128 + n[4]
      assert(not ends[key] or ends[key] <= n[1], "same pitch overlap")
      ends[key] = n[2]
    end
    for j = 1, eventCount do
      local qn, kind, ch = number(0, length), next_field(), number(0, 15, true)
      assert(qn < length, "event outside item")
      if kind == "bend" then
        local bend = number(-8192, 8191, true) + 8192
        events[j] = {qn, 0xE0, ch, bend % 128, bend // 128}
      elseif kind == "cc" then
        events[j] = {qn, 0xB0, ch, number(0, 127, true), number(0, 127, true)}
      elseif kind == "program" then
        events[j] = {qn, 0xC0, ch, number(0, 127, true), 0}
      else
        error("bad MIDI event type")
      end
    end
    specs[i] = {track=track, guid=guid, name=name, start=start, length=length,
                left=left, right=right, notes=notes, switches=switches, events=events}
  end
  assert(pos == #args, "unexpected batch data")
  return specs, counts
end

local function populate(take, itemSpec)
  local notes, len = itemSpec.notes, itemSpec.length
  assert(take and type(notes) == "table" and type(len) == "number" and len > 0, "bad itemSpec")
  local function ppq(qn)
    return math.floor(reaper.MIDI_GetPPQPosFromProjQN(take, itemSpec.start + qn) + 0.5)
  end
  local lo, hi = ppq(0), ppq(len)
  local list, byKey = {}, {}
  for i, n in ipairs(notes) do
    local s, e = ppq(n[1]), ppq(n[2])
    assert(s >= lo and e <= hi and e > s, "note collapsed or outside item at host resolution")
    list[i] = {s=s, e=e, ch=n[3], p=n[4], v=n[5]}
  end
  local function key(s, e, ch, p, v) return string.format("%d:%d:%d:%d:%d", s, e, ch, p, v) end
  for _, n in ipairs(list) do
    assert(reaper.MIDI_InsertNote(take, false, false, n.s, n.e, n.ch, n.p, n.v, true), "insert failed")
    local k = key(n.s, n.e, n.ch, n.p, n.v)
    byKey[k] = (byKey[k] or 0) + 1
  end
  local eventKeys = {}
  for _, ev in ipairs(itemSpec.events) do
    local tick = ppq(ev[1])
    assert(tick >= lo and tick < hi, "event outside item at host resolution")
    assert(reaper.MIDI_InsertCC(take, false, false, tick, ev[2], ev[3], ev[4], ev[5]), "event insert failed")
    local k = key(tick, ev[2], ev[3], ev[4], ev[5])
    eventKeys[k] = (eventKeys[k] or 0) + 1
  end
  reaper.MIDI_Sort(take)
  local _, count, eventCount = reaper.MIDI_CountEvts(take)
  assert(eventCount == #itemSpec.events, "event count mismatch")
  for i = 0, eventCount - 1 do
    local ok, _, muted, tick, msg, ch, a, b = reaper.MIDI_GetCC(take, i)
    assert(ok and not muted, "event " .. i .. " unreadable or muted")
    -- Program change has only one data byte.
    local k = key(tick, msg, ch, a, msg == 0xC0 and 0 or b)
    assert((eventKeys[k] or 0) > 0, "unexpected event " .. k)
    eventKeys[k] = eventKeys[k] - 1
  end
  assert(count == #list, ("note count %d, expected %d"):format(count, #list))
  for i = 0, count - 1 do
    local ok, _, muted, s, e, ch, p, v = reaper.MIDI_GetNote(take, i)
    assert(ok and not muted, "note " .. i .. " unreadable or muted")
    local k = key(s, e, ch, p, v)
    assert((byKey[k] or 0) > 0, "unexpected note " .. k)
    byKey[k] = byKey[k] - 1
  end
end

local function batch_midi(proj, _, op, args)
  assert(not rec and reaper.GetPlayStateEx(proj)==0 and not external_recording(), "transport must be stopped")
  local specs, counts = plan_batch(proj, args)
  local created, receipts = {}, {}
  local function apply()
    for i, s in ipairs(specs) do
      local item = assert(reaper.CreateNewMIDIItemInProj(s.track, s.start, s.start+s.length, true), "create failed")
      created[i] = item
      local take = assert(reaper.GetActiveTake(item), "missing take")
      assert(reaper.TakeIsMIDI(take), "not MIDI")
      assert(reaper.SetMediaItemInfo_Value(item, "B_LOOPSRC", 0), "cannot disable looping")
      assert(reaper.GetSetMediaItemTakeInfo_String(take, "P_NAME", s.name, true))
      populate(take, s)
      local ok, name = reaper.GetSetMediaItemTakeInfo_String(take, "P_NAME", "", false)
      local valid, id = reaper.GetSetMediaItemTakeInfo_String(take, "GUID", "", false)
      assert(ok and name==s.name and valid and id~="", "take readback failed")
      assert(reaper.GetMediaItemInfo_Value(item, "B_LOOPSRC")==0 and
             math.abs(reaper.GetMediaItemInfo_Value(item, "D_POSITION")-s.left)<1e-6 and
             math.abs(reaper.GetMediaItemInfo_Value(item, "D_LENGTH")-(s.right-s.left))<1e-6,
             "item bounds or loop readback failed")
      local extra = ""
      if s.switches > 0 or #s.events > 0 then
        extra = string.format(',"keyswitch_count":%d,"event_count":%d', s.switches, #s.events)
      end
      receipts[i] = string.format('{"track_guid":%s,"take_guid":%s,"name":%s,"note_count":%d%s}',
                                  jstr(s.guid), jstr(id), jstr(name), #s.notes, extra)
    end
  end
  undo(proj, "MCP: create MIDI batch", function()
    local ok, err = pcall(apply)
    if not ok then
      -- Only remove items created here. Never undo another user's last action.
      local restored = true
      for i = #created, 1, -1 do
        local called, deleted = pcall(reaper.DeleteTrackMediaItem, specs[i].track, created[i])
        if not called or not deleted then restored = false end
      end
      for track, count in pairs(counts) do
        if reaper.CountTrackMediaItems(track) ~= count then restored = false end
      end
      error((restored and "batch rolled back: " or "rollback incomplete; inspect before retry: ") .. tostring(err), 0)
    end
  end)
  reaper.UpdateArrange()
  return ',"items":[' .. table.concat(receipts, ',') .. ']'
end

local OPS = { inspect = true, mute = true, volume_db = true, stop = true }
local function metre(proj, _, op, args)
  local r = reaper
  local bar = math.tointeger(args[1])
  assert(bar and bar >= 1 and bar <= 100000, 'invalid bar')
  local t, q, _, n, d, bpm = r.TimeMap_GetMeasureInfo(proj, bar-1)
  if op == 'add_metre' then
    local num, den = math.tointeger(args[2]), math.tointeger(args[3])
    assert(num and num >= 1 and num <= 32 and den and den >= 1 and den <= 32
           and den & (den-1) == 0, 'invalid metre')
    assert(not rec and r.GetPlayStateEx(proj)==0 and not external_recording(), 'transport must be stopped')
    local count = r.CountTempoTimeSigMarkers(proj)
    if count > 0 then
      local ok, last, _, _, _, _, _, ramp = r.GetTempoTimeSigMarker(proj, count-1)
      assert(ok and last < t-1e-7 and not ramp, 'append after last static marker only')
    end
    for i=0,r.CountMediaItems(proj)-1 do
      local it = r.GetMediaItem(proj,i)
      assert(r.GetMediaItemInfo_Value(it,'D_POSITION') + r.GetMediaItemInfo_Value(it,'D_LENGTH') <= t+1e-8,
             'metre boundary must follow all media')
    end
    undo(proj, 'MCP: append metre', function()
      assert(r.SetTempoTimeSigMarker(proj,-1,t,-1,-1,bpm,num,den,false), 'marker refused')
      local start, qn, _, a, b, tempo = r.TimeMap_GetMeasureInfo(proj,bar-1)
      if a ~= num or b ~= den or math.abs(start-t)>1e-7 or math.abs(qn-q)>1e-7 or math.abs(tempo-bpm)>1e-6 then
        -- A first insertion can also create a project-start marker.
        for i=r.CountTempoTimeSigMarkers(proj)-1,count,-1 do
          assert(r.DeleteTempoTimeSigMarker(proj,i), 'marker rollback failed; check project')
        end
        error('metre verification failed')
      end
      n,d = a,b
    end)
  end
  return string.format(',"bar":%d,"seconds":%s,"start_qn":%s,"numerator":%d,"denominator":%d,"bpm":%s',
                       bar,jnum(t),jnum(q),n,d,jnum(bpm))
end

local function arrangement_sources(proj)
  local r, rows, counts = reaper, {}, {}
  local size = r.CountMediaItems(proj)
  assert(size <= 512, 'audit supports up to 512 items')
  for i=0,size-1 do
    local it = r.GetMediaItem(proj,i)
    local ok, chunk = r.GetItemStateChunk(it,'',false)
    assert(ok, 'cannot verify item pools')
    local ids, takes = {}, {}
    for id in chunk:gmatch('POOLEDEVTS%s+({[%x%-]+})') do
      local key = id:upper()
      ids[key] = true
      counts[key] = (counts[key] or 0)+1
    end
    for j=0,r.CountTakes(it)-1 do
      local tk = assert(r.GetTake(it,j), 'missing take')
      local valid, guid = r.GetSetMediaItemTakeInfo_String(tk,'GUID','',false)
      assert(valid,'missing take GUID')
      takes[#takes+1] = string.format('{"guid":%s,"offset":%s}',jstr(guid),
                                     jnum(r.GetMediaItemTakeInfo_Value(tk,'D_STARTOFFS')))
    end
    rows[i+1] = {ids=ids, takes=table.concat(takes,','),
                 locked=r.GetMediaItemInfo_Value(it,'C_LOCK')~=0,
                 position=r.GetMediaItemInfo_Value(it,'D_POSITION')}
  end
  local result = {}
  for i,row in ipairs(rows) do
    local shared = false
    for id in pairs(row.ids) do if counts[id]>1 then shared=true end end
    result[i] = string.format('{"position":%s,"locked":%s,"shared_pool":%s,"takes":[%s]}',
                              jnum(row.position),tostring(row.locked),tostring(shared),row.takes)
  end
  return ',"items":['..table.concat(result,',')..']'
end

local handlers = {}
local function health(proj)
  local names = {}
  for _, registry in ipairs({OPS, handlers}) do
    for name in pairs(registry) do names[#names+1] = jstr(name) end
  end
  table.sort(names)
  local writable = allow and read_file(WRITABLE) == session
  return string.format(',"operations":[%s],"writable":%s,"recording":%s',
    table.concat(names, ","), tostring(writable), tostring(reaper.GetPlayStateEx(proj) & 4 ~= 0))
end

handlers={arrangement_sources=arrangement_sources,metre=metre,add_metre=metre,batch_midi=batch_midi,health=health,bounce=bounce,inputs=recording,arm=recording,disarm=recording,record=recording,finish=recording,recorded=recording,
  transport=transport,play=transport,halt=transport,loop=transport,
  cursor=transport,marker=transport,["repeat"]=transport,fx_list=fx,params=fx,
  set_param=fx,set_preset=fx,takes=midi,notes=midi,insert_note=midi,edit_note=midi}
local reads={arrangement_sources=true,metre=true,health=true,inputs=true,recorded=true,transport=true,fx_list=true,params=true,takes=true,notes=true}
local function perform(proj,op,guid,value)
  local fn=handlers[op]
  if op=="bounce" then assert(not rec and not external_recording(),"recording in a project tab") end
  if not reads[op] then
    assert(allow and read_file(WRITABLE)==session,"bridge is read-only")
    assert(op=="finish" or reaper.GetPlayStateEx(proj) & 4 == 0,"refusing edit while recording")
  end
  local args={}
  for arg in (value.."\t"):gmatch("([^\t]*)\t") do args[#args+1]=arg end
  local track
  if fn~=arrangement_sources and fn~=metre and fn~=batch_midi and fn~=health and fn~=transport and op~="inputs" and not (op=="bounce" and guid=="-") then track=find_track(proj,guid) end
  return fn(proj,track,op,args)
end

local last_activity = reaper.time_precise()
-- Returns true when the bridge should exit.
local function handle(content, now)
  local lines = split_lines(content)
  if #lines ~= 7 then return false end
  local req_session, id, expiry, op, path, guid, value = table.unpack(lines)
  if req_session ~= session or not is_hex32(id) then return false end

  local function fail(msg)
    write_reply(id, msg)
    return false
  end

  if not expiry:match("^%d+$") or os.time() > tonumber(expiry) then return fail("request expired or invalid expiry") end
  if not OPS[op] and not handlers[op] then return fail("unknown operation") end
  if not (path:match("^/") or path:match("^%a:[/\\]")) then return fail("path must be absolute") end

  if op == "stop" then
    if rec then return fail("finish recording first") end
    write_reply(id)
    return true
  end

  local proj, active_path = reaper.EnumProjects(-1, "")
  if not proj or active_path ~= path then return fail("wrong active project") end

  if op ~= "health" then last_activity = now end
  local ok, result
  if op == "inspect" then
    ok, result = pcall(inspect, proj)
  elseif handlers[op] then
    ok, result = pcall(perform,proj,op,guid,value)
  else
    ok, result = pcall(edit, proj, op, guid, value)
  end
  if ok then write_reply(id, nil, result) else write_reply(id, tostring(result)) end
  return false
end

-- Main loop ----------------------------------------------------------------

local last_poll = 0

if reaper.atexit then reaper.atexit(function() watchdog(true) end) end
local function tick()
  watchdog(false)
  local now = reaper.time_precise()
  if now - last_poll < POLL_INTERVAL then
    reaper.defer(tick)
    return
  end
  last_poll = now

  local current = read_file(SESSION_FILE) == session
  if not current or now - last_activity > IDLE_TIMEOUT then
    watchdog(true)
    if rec then
      reaper.defer(tick)
    elseif current then
      -- Bind the diagnostic to this session so it cannot expire a newer one.
      local f = io.open(DIR .. "/expired.tmp", "wb")
      if f then
        f:write(session)
        f:close()
        os.rename(DIR .. "/expired.tmp", DIR .. "/expired")
      end
    end
    return
  end

  if os.rename(REQUEST, PROCESSING) then
    local content = read_file(PROCESSING)
    os.remove(PROCESSING)
    if content and handle(content, now) then return end
  end

  reaper.defer(tick)
end

tick()