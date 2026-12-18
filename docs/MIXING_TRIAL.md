# Trying a second REAPER bridge

Keep this server for performance capture, unquantized MIDI guides and explicit project/track targeting. Try [mthines/reaper-mcp](https://github.com/mthines/reaper-mcp) for live metering and mixer snapshots before writing equivalent tools. Neither server supplies the musical brief. This is an optional workflow, not an automatic handoff.

## A safe comparison

1. Use an empty disposable REAPER profile and project. Do not open a song in this instance. Disable hardware output, monitoring and recording. Create two tracks. Put a 12-second 440 Hz sine on the second track, identical left and right, 48 kHz, peak amplitude 0.1. Use unity gain and no FX on that track. Keep it unmuted but disconnected from the master. The master can stay muted.
2. Follow [the local setup](TRY_IT.md). Start this bridge read-only. Inspect the project, check the track GUIDs, then call `analyze_audio` on the WAV. End the bridge with `stop` and `execute: true`. Confirm it has stopped. Never run two writers or retry a timed-out write blindly.
3. For the other server, use a separate OS account or disposable environment. Set these variables **before** installation and in the MCP client's server environment. The web dashboard has separate privacy settings; leave it off. Do not use an automatic startup installer against your production profile.

```sh
export REAPER_MCP_TELEMETRY=0 DO_NOT_TRACK=1 OTEL_SDK_DISABLED=true
npm install --ignore-scripts --no-audit --no-fund @mthines/reaper-mcp@0.113.0
```

4. In that disposable REAPER resource folder only, copy the package's `reaper/*.lua` into `Scripts/` and the JSFX meters into `Effects/reaper-mcp/`. Set `REAPER_RESOURCE_PATH` for Node to this exact resource folder. This variable alone does **not** isolate a running DAW. Run `Scripts/mcp_bridge.lua` in that instance and use `node node_modules/@mthines/reaper-mcp/main.js serve` as a stdio server. Use the full profile for the snapshot test. Check `get_project_info` and `list_tracks` before every write. Stop if the tab, track order or transport changed.
5. `snapshot_save` with a unique name, `trackIndices: [1]` and `fullChunk: true`; `set_track_property` on index 1 with `property: "volume"`, `value: -6`. Confirm −6 dB with `list_tracks`. Restore by name using `snapshot_restore`. Confirm 0 dB and that the item is still present. Snapshots are not project backups.
6. Run `measure_tracks` with `trackIndices: [1]`, `metrics: ["lufs", "correlation", "crest"]`, `startPosition: 0`, `durationSeconds: 5`, `stopWhenDone: true`, `keepMeters: false`. This **plays transport and inserts FX**, even though the goal is measurement. Verify playback stopped and the meter FX are gone. Close the disposable instance before returning to the other bridge.

## Trial results, not performance guarantees

On macOS, we used a temporary project, private mailbox and a test wrapper that stopped the upstream bridge on tab change or timeout. The wrapper is not a feature of the upstream server. We did not enable the dashboard, auto-start or a personal plugin library.

- The file analyzer and live meter both returned about −20.73 LUFS and correlation 1.0. Live crest factor was 3.01 dB. This is a steady calibration tone, not a validation of a mix or of true peak accuracy.
- The scoped snapshot restored the fader from −6 to 0 dB. No meter remained on the test track. This does not establish that all vendor plugins restore correctly.
- Ten warm sequential stdio reads on a two-track project: median 179.3 ms for `studio_bridge` inspect versus 28.8 ms for `list_tracks`. Different payloads and polling intervals; no model call included.
- Compact JSON bytes for the tool names, descriptions and input schemas: 3,263 here (6 tools), 45,838 for upstream minimal (57), 91,032 for analysis (83), 223,786 for full with Helix (200). These are not token counts or a billing estimate. Prefer a small profile and check `tools/list` for the operations you need.
- The optional [Helix extension](https://github.com/mthines/reaper-mcp/blob/3dff0828ca4eb7ac9709ed5d15388f53165c463f/docs/EXTENSIONS.md) needs a separate build from the matching source checkout. We inspected its synthetic donor and dry-ran a two-snapshot build. Nothing was imported into Helix Native. A live import requires a calibrated driver and separate permission.

Next local priorities: bridge health reporting, then validated multi-item MIDI edits with one undo. Keep the meter trial separate from songwriting until a musician approves a listening comparison.
