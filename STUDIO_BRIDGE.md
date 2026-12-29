# Studio bridge (macOS)

From this checkout, with REAPER already open, run `PYTHONPATH=src .venv/bin/python -c 'from reascript_mcp.bridge import prepare; print(prepare())'`. Run the printed Lua file once inside REAPER via Actions → Load ReaScript and Run. Do not pass a project or reload an open tab. The session defaults to read-only. A new prepare rotates the key; run Lua again after rotation. The bridge exits after 10 idle minutes or an explicit stop.

In a fresh `python -m reascript_mcp.server` MCP process use `studio_bridge` with `project_path` equal to the exact active absolute RPP path. `inspect` returns track GUIDs, names, linear gains, mute flags, transport and unsaved flag. Use the exact GUID, not the track index. Example parameters for a preview: `{"project_path":"/absolute/path/song.RPP","operation":"volume_db","track_guid":"{123E4567-E89B-12D3-A456-426614174000}","value":-6}`. Volume is absolute, not a delta. `mute` takes true/false. `stop` with `execute:true` stops the bridge, not playback.

Only in a disposable test project: use `prepare(writable=True)` before starting Lua, then `execute:true` to apply. Both required. Recheck active project before every edit. A successful edit returns before and after (linear gain or numeric mute). Use REAPER undo to reverse a changed value. On timeout or error inspect again; do not assume rollback or retry blindly. The bridge does not save the project. Recording writes media. Never arm a writable session on a live song without authorisation.

## Recover a missing reply

A `timeout` includes an `id` and an `outcome`. `cancelled` means the client removed the request before Lua claimed it. `unknown` means the edit may already have happened. Call `bridge_receipt` with `{"request_id":"<id from timeout>"}`. This consumes a matching late reply once, even after session rotation. An absent or already consumed receipt returns `unknown`, never proof of failure. Inspect the intended project before deciding what to do. Nothing automatically retries edits.

On macOS, install `.[diagnostics]` to check for a visible REAPER **Project Load Warning** on timeout. `dialog: null` is inconclusive: window names may be hidden, localised or unavailable. Check REAPER yourself; the tool never dismisses a dialog.

## Check the connection before editing

Check `tools/list` in your MCP client first. If `studio_bridge` is missing, check the client's server registration and tool filters. No Lua call can diagnose a server the client cannot see.

Call `studio_bridge` with `{"operation":"health","project_path":"/absolute/path/song.RPP"}` using an existing saved project. No track or execution flag is needed. The probe reads no track contents, does not change the project and does not extend the ten-minute idle window.

| Result | Meaning and next step |
| --- | --- |
| `ok` | The active tab matched. Check `operations` for the running Lua bridge's capabilities, `writable` for session permission and `recording` for the active tab. Permission alone does not authorize an edit or bypass recording guards. |
| `offline` | The local session key is missing or malformed. Check setup before starting a fresh read-only session. |
| `expired` | This session's Lua bridge confirmed idle shutdown. Prepare a new session and run Lua again. |
| `error`: `wrong active project` | Select the intended saved tab. Do not reopen the project or target a different tab automatically. |
| Unknown operation or operation absent | Check the installed Python and running Lua versions. Restart both from the same installation. |
| `timeout` | No verified reply. A stopped, busy or never-started host can look the same. Check REAPER directly; do not retry writes blindly. |

## Create MIDI items together

Use `studio_bridge` with `operation: "batch_midi"`. First run this preview with a real saved project path and track GUIDs from `inspect`. Omit the outer `track_guid`.

```json
{
  "project_path": "/absolute/path/example.RPP",
  "operation": "batch_midi",
  "execute": false,
  "value": [
    {"track_guid":"{123E4567-E89B-12D3-A456-426614174000}", "name":"Guide", "start_qn":0, "length_qn":7,
     "notes":[[0,1,0,60,85],[0,1,0,64,88]]},
    {"track_guid":"{123E4567-E89B-12D3-A456-426614174001}", "name":"Answer", "start_qn":7, "length_qn":3,
     "notes":[[0,1.5,0,48,90]]}
  ]
}
```

`start_qn` is absolute from project zero. Notes use **item-relative quarter notes**, not seconds or PPQ: `[start, end, channel (0–15), pitch (0–127), velocity (1–127)]`. This follows the existing tempo map; it does not set metre. Send 1–32 nonempty items, at most 2,048 notes total. Use printable take names up to 128 UTF-8 bytes. Separate notes of the same pitch on the same channel must not overlap.

Preview validates the payload offline, not the session or timeline. For a live test, stop transport in a disposable project, confirm `health`, enable writes and explicitly set `execute` to true. The bridge resolves every track and rejects overlaps with any existing item or another requested item on that track before creating anything. It creates new unlooped takes, rounds to host ticks and checks the contents. `items` returns the track GUID, take GUID, name and note count in request order. Inspect with `takes` and `notes`. One REAPER undo labelled `MCP: create MIDI batch` removes the group.

A caught creation or readback failure triggers deletion of just the new items, in reverse order. `batch rolled back` confirms successful deletion and restored track item counts, not restoration of selection, dirty state or undo history. On `rollback incomplete` or timeout inspect the project before doing anything else. Replaying into occupied space is rejected; there is no persistent request deduplication or crash recovery.

### Expression in `batch_midi`

Keep at least one ordinary note per item. Add optional `keyswitches` using the same note format for instrument-specific articulations. The 2,048-note limit includes switches. Add up to 2,048 separate `events` per batch, with item-relative quarter-note offsets before the item end and channels 0–15:

```json
{"keyswitches":[[0,0.1,0,24,90]], "events":[[0,"program",0,5],[0.25,"cc",0,11,92],[1,"bend",0,4096],[1.5,"bend",0,0]]}
```

Bends run from −8192 to 8191. Reset explicitly to zero. Program, controller and value use 0–127. Check the instrument’s mapping and bend range first. Restart Lua after upgrading. Sorted events are checked before success; expressive receipts add `keyswitch_count` and `event_count`.

## Studio operations

All arguments below use `value`. Supply `track_guid` for FX and MIDI. Explicit `execute:true` and writable session required for changes including transport. `stop` ends the bridge; `halt` stops playback. Do not treat a timeout as a failed edit. Recording blocks edits.

- `transport` reads playback, repeat, cursor and loop. `play`, `halt`, `repeat` (boolean), `cursor` (seconds), `marker` (numeric ID), `loop` ([first,last] 1-based inclusive measures; enables repeat). Cursor moves do not seek running playback. Transport is not covered by edit undo.
- `fx_list` returns FX GUIDs, host presets, counts, `enabled` (false means bypassed) and `offline`. Check both flags before diagnosing a processor.
- `params` [fxGUID,offset] reads up to 32 parameters. Each has a normalized `value` and the host's formatted `display` string. This can be empty or unitless; don't infer units.
- `set_param` [fxGUID,index,normalizedValue] returns the verified normalized `value` and `display.before` and `display.after`. Stepped controls can round and report a mismatch after changing. `set_preset` [fxGUID,exactName] applies a host preset. Re-read parameters after a preset change.
- `takes` lists active MIDI takes. `notes` [takeGUID,offset] reads up to 64. `insert_note` [takeGUID,start,end,channel,pitch,velocity]. `edit_note` [takeGUID,index,expectedStart,expectedEnd,channel,expectedPitch,expectedVelocity,newStart,newEnd,newPitch,newVelocity]. Use absolute take PPQ ticks, zero-based indexes and channels. Re-read after sorting. Avoid shared or looping items; support is for simple unlocked unlooped MIDI only.

Standalone generated Lua is not protected by the bridge. Review it before use. This server does not expose an arbitrary Lua execution tool.

Same-user local mailbox ~/.reascript-mcp (0700), serialized Python requests, short expiry, per-request receipts. Not a sandbox against other apps running as you. Remove the session file to disarm. No network listener. Run `uv run --extra dev --extra audio python -m pytest -q` for the Lua 5.4 fake-host tests as well as Python tests.

## Branch a saved song offline

Save first and stop recording. Use a trusted, self-contained project. `branch_song`
reads the **disk** version, not REAPER's open tabs. It never opens or saves a tab.

1. Call `branch_song` with `project_path` and a new `output_dir` under an existing
   parent. The default dry run hashes the RPP and each distinct relative SOURCE FILE.
   The same path listed more than once is copied once, and every reference stays in
   the project. A saved project with no FILE lines, such as MIDI only, needs no dummy
   audio and reports an empty media list.
2. Check `media` and `branch_path`. Repeat with `execute: true` and copy the exact
   `parent_revision` into `expected_revision`. Re-plan if the song or media changed.
3. Check `verified` before opening the branch. The original project filename is
   preserved. Keep `branch.json` beside it: it records the baseline, not subsequent edits.

Local POSIX folders only. The copy has independent media files. Explicit RECORD_PATH
values must be empty or Media. Verify recording and render destinations before use:
preferences, plugin libraries, routing to hardware and other external dependencies are
not isolated. No project lock is taken. A failed checksum removes that file and does
not publish the project. A failed copy may still leave an incomplete folder; never
open it or reuse it. This is not an archive, automatic merge or rollback.

## Checkpoint a saved song offline

Save first. `checkpoint_song` reads the disk project, not an open tab, and never opens REAPER.

1. Call it with `project_path` and a new `output_dir` under an existing parent. The dry run
   lists distinct relative SOURCE FILE media and `external` dependencies. Absolute paths,
   traversal, plugins (VST, VST3, AU, JS, CLAP) and a RECORD_PATH other than Media are
   reported and not opened or copied.
2. Repeat with `execute: true` only after checking that list. The archive keeps the
   original filename, relative media and `checkpoint.json` (hashes plus the same external
   list). `verified` means those checksums matched.
3. Do not reuse an existing folder. Paths that differ only by case or Unicode
   normalization are rejected and nothing is created. Symlink paths are not
   followed. On failure, cleanup removes only entries created by this copy and
   stops on substitution. If removal fails, the error says the incomplete directory
   remains; do not open or reuse it.

This is not a branch, comparison, promotion or restore. Plugin libraries and files
outside the project stay where they are.

## Compare two saved arrangements offline

`compare_versions` reads two saved `.rpp` files and reports arrangement differences.
It does not render audio, open referenced media, write a directory, or start REAPER.

Call it with `left_path` and `right_path`. `identical` is true only when the compared
arrangement matches. `differences` lists changes by file order:

- `tempo`: every project-level TEMPO line, including a later metre change
- `tempo_envelope`: whether a TEMPOENVEX chunk is present, as booleans, not its points
- `tempo_envelope_contents`: an `unlisted` change, with null sides, when both sides have a
  TEMPOENVEX chunk and their opening-line tokens or inner lines differ, not the tokens or points;
  the opening-line tokens are a header compared apart from the inner lines, so the same text in
  a header and in an inner line is contents that differ;
  a nested closer inside it does not end the envelope, and the following line is not a project
  tempo or a bpm; the envelope's own closer still ends it;
  a self-closing line inside it does not keep the envelope open, and a TEMPO line after the
  envelope's own closer remains a project tempo
- `markers[n].id`, `.position` and `.name`
- `tracks[n].name` and each item's position, length, name, first mute number, sources,
  `ppq`, `notes` and `notes_limit`

A source is its type and the FILE text. Absolute paths and traversal in that text are
reported and not opened. An added or removed track, marker or item is the whole
entry, with the other side null. Symlinks and `..` in either project path are rejected.
An unclosed project is rejected and nothing is written.

Plugins, recording paths, marker colours and media bytes are not part of
`differences`. Track fader level, mute and insert FX are reported separately
on `mix` and do not change `identical`. A TEMPOENVEX chunk present on only one side is `tempo_envelope`, booleans only. Its curve points are not compared. Embedded `SOURCE MIDI`
notes are compared: pitch, zero-based channel, note-on velocity, and start/end in
PPQ ticks accumulated from each event delta, including program changes and
channel pressure. A note-on with velocity 0 ends a note,
as does status `8n` and all-notes-off or all-sound-off on that channel. `notes` is
null and `notes_limit` names the reason, without a guessed time, when the source
offset is not zero, playback rate is not 1, including on a later take, the MIDI is an external file, timing is
missing or lacks a positive `HASDATA` PPQ in `QN`, events are only in a pool, a sysex (including a selected one) or nested source is present, the
MIDI is inside a section, two notes overlap on the same key, more than one MIDI source is present, or a note has no note-off. Other MIDI messages are ignored.
The external file is not opened. Tracks are not matched by name or GUID, so a
reorder looks like changes at each index. This does not copy, promote or restore
either version.

`mix.identical` is true when fader level, mute and insert FX match. Level is
VOLPAN field 1. Mute is MUTESOLO field 1. A missing VOLPAN is unity and a
missing MUTESOLO is unmuted. Pan and solo are ignored. Tracks pair by a unique
GUID, otherwise by a unique name. A reorder of those tracks reports `order`
and keeps each track's level. Changes to duplicate tracks without GUIDs,
including group reorders, set `limit` to `ambiguous-identity` without guessing
which copy moved. Unchanged groups compare equal.

For same-name tracks or inserts left on only one side after matching, each
copy with a unique GUID or FXID is reported as `added` or `removed` with its
zero-based `order`. Copies in that group with missing or repeated IDs are
reported together as ambiguous.

Insert FX are the plugins in the track `<FXCHAIN`. Each plugin's bypass and
offline flags are the `BYPASS` line immediately before that plugin: field 1
is bypass, field 2 is offline, and neither is a bitmask. A missing line means
not bypassed and not offline. The track `FX` value is the whole-chain bypass
(`0` bypassed, `1` or absent not bypassed). Plugins pair by a unique `FXID`,
otherwise by a unique displayed name. A change reports `display_name` (left and
right names for the same FXID), `order`, `bypass`,
`offline`, `state_changed`, or `change` `added` or `removed`. `state_changed`
means the plugin body changed after ignoring `FLOATPOS` and `FXID`. JS effects
use the label `JS` and include the script reference in the state comparison.
The body, preset blob and file name are never returned. Changes to duplicate
inserts without `FXID`, including group reorders, set `fx_limit` to
`ambiguous-identity` without pairing individual copies. `FXID` may
follow the plugin block and is that plugin's identity. `FLOATPOS` is the
window and is ignored. `PARMENV`, `COMMENT` and `WAK` after the plugin belong
to its state and are not returned. A track or plugin that exists on only one
side is `added` or `removed`; a rename without a GUID is not treated as the
same track. Input FX, take FX and item FX are not compared. An unreadable
level, mute or bypass sets a limit instead of a guessed value.

`summary` is a separate list of short sentences. It does not remove `differences`
or `mix`. Same-named items in corresponding file-order slots get before/after positions,
not a claim that one item moved. Matching source descriptions do not establish
identity. Beat positions are checked with exact rational arithmetic, and an
on-grid claim also requires the source rounding uncertainty of position and
tempo to fit inside the 1e-6 beat tolerance, so a large finite position is not
rounded onto a beat. The summary names the section, bar and beat only when both
files share one `TEMPO` line whose third field is `4`,
both positions land on a beat, and the same single named marker with a finite
numeric position covers each position. A `nan`, `inf` or `-inf` marker cannot
supply a section. A region (`MARKER` flags bit 0 set) is not a section marker, so it
neither names a section nor blocks a real marker at the same position. Bar 1 beat 1 is the start. A tempo envelope on either side, a tempo map that is missing, different on each side,
or longer than one line, and a shared bpm that is not finite, set `limit` to
`tempo-map` and state no bar. A position between beats sets `off-grid` and is
not rounded. If no single finite-position marker covers the position, `limit` is `section`. When
the item counts differ, no zipped file-order position or length lines are
emitted: the summary reports IGUID-established added/removed lines and a
length line for a same-named item those IGUIDs match, or else
`limit` `item-count` with both counts and no bar. Missing or unequal source descriptions set
`item-identity`. Limited entries report the observed positions in seconds instead. A one-sided item is described as added when that same-named track has no items on the left, and as removed when it has no items on the right; when both sides still have items, an insertion or removal is named only when IGUIDs establish it, as described below. The section, bar and beat are used only when the shared x/4 rules hold; otherwise `limit` is `tempo-map`, `off-grid` or `section` and the time is in seconds. A non-finite position uses `limit` `unreadable` and states no number or bar. The source file is not copied, and the line does not say the item moved. When both sides of a same-named track still have items and the counts differ, the summary names the inserted or removed item only when every item has a valid IGUID, each side's IGUIDs are unique, and at least one IGUID matches across the snapshots. Otherwise it states both counts and does not name which item was inserted or removed. That line is not a move and not a bar. A fader, mute, whole-chain bypass or insert bypass names the track
and sets `limit` to `no-position`, because it is not a place in the song. An unreadable fader says the level could not be read, with `limit` `unreadable`, and does not invent a number or a bar. An unreadable mute says the mute could not be read, with `limit` `unreadable`, and does not invent a number or a bar. When the fader and the mute are both unreadable, the line is named `level-mute` and still states no number and no bar. An
insert bypass also names the plugin. Offline and a state change say only what
changed. The body is not copied. An added or removed insert is named and is
not given a bar.
A chain reorder gives both zero-based slots and is not a bar. A length change is stated in seconds, with `limit` `duration`, when the same-named pair keeps the same item count and the same source description, whether or not the position changed. It is not turned into bars or beats. When the count differs, that duration sentence is also used for an IGUID-matched same-named item with the same non-empty sources. A missing, non-finite or negative length, when the sources still match, says the length could not be read, with `limit` `unreadable`, and states no number, whether or not the count matches. Unequal or empty sources are not given a duration: the line says item identity is uncertain and states no number, whether or not the count matches. A region start (a region line with a non-empty name) whose id is not on any region line on the left, including an empty-name line, is named as added, in seconds, with `limit` `region`, after any item lines and in right-side file order. A region start on the left whose id is not on any region line on the right is named as removed in the same way, in left-side file order and before the added lines. Neither line is a bar, a section or a move. A non-finite region start has `limit` `unreadable` instead and states no number. An empty name on a shared id is not added, not removed and not renamed, and the summary states nothing for it unless it is the paired end below. A region id with exactly one distinct non-empty name on each side is named as renamed when those names differ, with `from` as the left name and `limit` `region`, after the removed lines and before the added lines, in left-side file order. That line states no position and is not a bar. The same name on both sides, even at a new position, or two different non-empty names for the id on either side, gives no rename line. A region end is named, with `change` `end` and `limit` `region`, as its before and after positions in seconds only when both sides have the documented pair for that id and the same single non-empty name, and the end positions differ. The pair is exactly one region line with tokens after its flags (the start) and one region line with an empty name and nothing after its flags (the end), with no other region line for that id; the tokens after the flags are not interpreted or returned. Equal end positions state nothing: `inf` and `-inf` compare equal to themselves and state nothing. If the end positions are not equal and either is missing or non-finite, `limit` is `unreadable` and no number is stated. `nan` does not equal `nan`, so two `nan` ends are not equal, `limit` is `unreadable`, no number is stated, and the projects are not identical. End lines come after the renamed lines and before the added lines, in left-side file order, and no bar is invented. A region end is not stated when the names differ: the rename line, if any, states no position and no end, and is not a bar. A region end is not stated when the named line has no tokens after its flags, including when both sides share that single non-empty name and the empty-name line's position changed: `summary` states no end, no number and no bar, and the position change remains in `differences`. A region end is not stated when only one side has the documented pair, whether that pair is on the left or the right: `summary` states no end, no number and no bar, and the one-sided marker remains in `differences`. A `TEMPOENVEX` chunk on only one side is named first, with `change` `tempo-envelope` and `limit` `tempo-map`, as absent or present before and after, and `differences` gains a `tempo_envelope` entry holding only booleans. That line is not a bar, and envelope points are never copied. When both sides have a chunk, any tokens after the tag on its opening line are one uninterpreted header, compared apart from its non-blank stripped inner lines, in file order. The same text in a header and in an inner line is contents that differ. The opening-line tokens are not a bar or a bpm, and an opening line with none adds nothing. A nested closer inside `TEMPOENVEX` does not end the envelope, and the following line is not a project tempo or a bpm. The envelope's own closer still ends it. A self-closing line inside `TEMPOENVEX` does not keep the envelope open, and a `TEMPO` line after the envelope's own closer remains a project tempo. Equal lines add nothing. Different lines are named first, with the same `change` and `limit`, as contents that differ and as not a bar or a bpm, and `differences` gains a `tempo_envelope_contents` entry with null sides and `limit` `unlisted`. The lines are not listed or hashed, and no bar or bpm is invented. Not yet: reading a tempo envelope as bars or bpm. Tracks and equal-length items are still zipped in file order.

## Restore a checkpoint into a new folder

Save first. `restore_version` reads a `checkpoint_song` archive, not an open tab, and never opens REAPER.

1. Call it with `archive_dir` (the checkpoint folder) and a new `output_dir` under an existing parent.
   The dry run checks every `checkpoint.json` checksum against the archived project and relative media.
   It reports `media` and `external`. Absolute paths and plugins are not opened. Nothing is written.
   `verified` means those archive checksums matched.
2. Repeat with `execute: true` only after that check. The new folder receives the relative media and,
   last, the original project file. The archive, including `checkpoint.json`, is left unchanged.
3. Do not reuse an existing folder, and do not place it inside the archive under
   another spelling. Paths that differ only by case or Unicode normalization are
   rejected. Symlinks are not followed. On failure, cleanup removes only entries
   created by this restore and stops on substitution. If removal fails, the error says the
   incomplete directory remains; do not open or reuse it. A missing or tampered
   archive file creates no folder.

This does not compare, promote, or overwrite either the archive or an existing song.

## Clone a saved project offline

Call `clone_preview` with `project_path` and `output_dir` (new directory under an existing parent). Check the media list first. Repeat with `execute:true` to copy relative SOURCE FILE media and write a byte-identical `Preview.RPP` last. The tool checks chunk nesting and SHA-256 copies; it rejects misplaced items, absolute media paths, traversal, symlinks and existing outputs. A failed checksum removes that file and does not publish the project. A failed copy may still leave a partial directory.

Use trusted local projects only. This is not a sandbox: plugin dependencies and embedded recording or render paths remain unchanged. Unsaved edits are not copied. Inspect paths before using the copy. Nothing opens in REAPER automatically.

## Render and measure

Open a separate saved copy named `Preview.RPP` with its media resolved. Stop playback. `bounce` with `value: [0,28]` renders seconds 0–28 to a new 48 kHz stereo float WAV under `~/.reascript-mcp`. Omit track_guid for the mix. A GUID requests solo-in-place through the master, including routing and effects, not a dry stem. Check mutes and solo defeats first. Render settings are restored but the copy can still become dirty. Never save over the source. A timeout does not mean the render failed.

Pass the returned file to `analyze_audio` as `path`. A float peak above zero dBFS is possible. Attenuate before playback or integer export. The meter returns sample peaks, not true peaks. Use mono/stereo files up to 600 seconds and 60 million channel samples; silence or insufficient duration can return null loudness.

## Capture and transcribe

Ask before using a microphone. Choose a dedicated empty track and a safe recording folder. `inputs` lists hardware channels in zero-based order. Use `arm` with that index; monitoring is disabled. Confirm the route, check headphones and levels, turn repeat off, and position the cursor. `record` takes a maximum duration in seconds (1–600). Only one track may be armed. `finish` ends a bridge take early and saves its media. A Lua timer normally stops and disarms at the limit; it is not sample-accurate or a substitute for staying at the controls. Use REAPER Stop if the host stalls. `disarm` cancels an arm. `recorded` lists the track's file paths. Use a fresh track for the next take.

`hum_to_midi` takes `path`, a new `output` ending in `.mid`, `bpm`, `numerator` and `denominator`. Use up to 90 seconds of isolated voice. Leading rests and performance timing are retained approximately. Inspect slides and repeated pitches before importing to a separate track. MIDI velocity is fixed. The transcriber estimates one tuning offset for the whole take (`tuning_offset_cents`, positive for sharp, zero if no clear centre) and smooths vibrato separately within each voiced phrase. Check fast joined notes (especially around 120 ms), shifting tuning and melodies near the halfway point between semitones: the whole line can shift by one semitone. There is no automatic import, pitch correction of the audio, or remote listening service.
Recording requires the same session, track and mono input used for `arm`. Manually armed or output-record tracks are refused. Stop recording in every tab before rendering. MIDI edits require a single take per item.

## Plan metre before adding media

Use `studio_bridge` without a track GUID. `metre` with `value: 9` reads bar 9 (project-relative, starting at 1): seconds, start_qn, numerator, denominator and bpm. Use start_qn for `batch_midi`.

In a stopped 7/4 project at 120 BPM, preview `add_metre` with `[9,3,4]`, execute in a writable session, then repeat with `[17,7,4]`. Read those bars back: 28 and 40 seconds. Each append has one undo. Use bars 1–100000, numerator 1–32 and denominator 1, 2, 4, 8, 16 or 32. This preserves tempo. It refuses existing or later tempo markers, a final ramp and any media crossing or following the boundary. It does not rearrange existing takes.

## Compare two arrangements

1. Run `studio_bridge` operation `arrangement_sources` (read-only, up to 512 items). Check position and take offset in seconds, take GUIDs, `locked` and `shared_pool` before and after. The flag detects repeated POOLEDEVTS identifiers across all takes, not shared external files. Leave protected items alone. If linked, build independent alternatives with `batch_midi` on empty tracks in a disposable copy rather than editing either source.
2. Export one lead-in and the two alternatives separately using `bounce` on Preview.RPP or existing renders. Use matching channels and rates (mono or stereo, 16–96 kHz, up to 120 s per file). Align transitions at clean cuts; no crossfade is added.
3. With the audio extra, call `audition_ab` with `{"lead":"lead.wav","a":"one.wav","b":"two.wav","seconds":8,"a_start":0,"b_start":1,"output_dir":"comparison"}`. Use absolute paths if the server runs elsewhere. The example skips one second of B. The tool measures the chosen sections (at least 0.4 s), attenuates the louder by the integrated LUFS difference, then prepends the same lead to both. A common peak trim keeps both under 0.95 full scale. Compare A.wav and B.wav. The output directory must be new; a failed disk write can leave partial output. The tool never edits the project or inputs.

## Compare two to six arrangements

With the audio extra, call `audition_set` with `lead` (a shared audio file), `variants` (ordered file paths), a new `output_dir` and `seconds` (0.4–120 per section). Optional `starts` gives one offset in seconds per file; `gap` defaults to one second. Use matching sample rates and channel counts. Sections are trimmed to the quietest integrated LUFS, then shared attenuation keeps the sample peak at or below 0.95. No compression or true-peak limiting.

Listen to `comparison.wav` or the separate lettered WAVs. `cue_seconds` marks each identical lead-in and `variant_seconds` marks the actual changes. Temporary disk space is needed for the measured clips.

## Rehearse, then record without the guide

1. From a disposable project export two separate stems over exactly the same time range: the backing **without** the scratch instrument, and the scratch instrument alone. Include leading rests. Check for bleed from effects returns. Equal lengths cannot prove musical alignment or isolation.
2. With the audio extra, call `guide_pair` with `{"backing":"bed.wav","scratch":"idea.wav","output_dir":"take-kit","bpm":120,"numerator":7,"denominator":4,"bars":1,"scratch_db":-6}`. Use the same input limits as `audition_ab`. Supply the opening tempo in quarter notes per minute (30–300), numerator 1–32, denominator 1/2/4/8/16/32, 1–4 bars (max 60 seconds) and scratch trim from −60 to +6 dB. The click accents each bar and counts each denominator unit. It stops at the music. The stems retain later metre changes.
3. Practise to `rehearsal.wav`. For recording, play only `backing.wav` through headphones. Both have identical count-ins and common peak trim; `music_start_frame` is the precise alignment point. Use a new folder per version.
4. In a separate recording project, put the backing at zero. With the performer's consent, check `inputs`, `arm` a fresh empty track, set the cursor to zero and `record` for a bounded duration including the count. Use `finish` to end early. Check `recorded`, disarm if needed, and save the project. Keep the original take; edit a copy. `guide_pair` itself never arms an input or starts playback.
