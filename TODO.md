# Studio backlog

For working commands see [the bridge reference](STUDIO_BRIDGE.md). For setup issues start with [the sample](docs/TRY_IT.md). These are development ideas, not available operations.

## Song version management

- [x] `branch_song`: copy saved projects with a parent revision and verified relative media.
- [x] `checkpoint_song`: create verified archives and report external dependencies.
- [x] `compare_versions`: report arrangement differences between two saved projects. No audio render.
- [ ] `compare_versions` excerpts: render matched audio for the reported differences.
- [ ] `promote_changes`: preview approved sections and refuse stale or protected changes.
- [ ] `restore_version`: verify a checkpoint and restore into a fresh folder only.

## Offline project reading

- [ ] Handle unquoted names, full tempo maps, markers, regions and routing.
- [ ] Read MIDI note timing across event types, item offsets and playback rates. Distinguish item ends from note-offs.
- [ ] Report item positions, lengths and ambiguous or unsupported sources.

## Integration and testing

- [ ] Extend fixture coverage for track creation, naming, markers, regions and plugin insertion before adding live commands.
- [ ] Document tested client configurations without machine-specific paths.
- [ ] Add a repeatable disposable-host test for recording, render restoration and undo. Fake-host success does not prove the audio hardware works.
- [ ] Test linked versus embedded MIDI sources and document how external edits affect each.

## Implemented

- [x] Export count-in, scratch rehearsal and backing-only WAVs with `guide_pair`.

- [x] Compare two to six level-matched arrangements with `audition_set`.

- [x] Audit arrangement sources and export matched A/B WAVs with a shared lead-in.

- [x] Read bars and append metre changes. Checked 7/4 → 3/4 → 7/4 and two undos with a prior MIDI item in a muted sandbox.

- [x] Verify pitch bend, CC, program and keyswitch batches against the simulated Lua host.

- [x] Create named MIDI items together with `batch_midi`. Verified in a disposable two-track project: bad second target rejected, mid-batch failure rolled back, successful batch removed by one native undo.

- [x] Recover a late reply without resending a command.

- [x] Document client registration checks and add read-only `health` for supported operations, session expiry and active project checks.

- [x] Expose bypass, offline and formatted FX values. Tested in a disposable project with ReaEQ, Analog Lab V and Helix Native. ReaEQ gain readback and restoration passed; visually comparing the native windows is still pending.

- [x] Validate saved project structure and copy relative media with `clone_preview`.

- [x] Hum-to-MIDI: compensate for tuning and smooth vibrato within voiced runs. Six synthetic cases pass. Before merging, check 5–10 real solo hums, including a fast joined phrase.

## Done when

A repeatable example works through the client, not only through a one-off script. Include failure cases, actual readback, undo where relevant and setup instructions. [Report a missing workflow](https://github.com/cclawton/reascript-mcp/issues/new?template=studio-test.md).