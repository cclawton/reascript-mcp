# Studio backlog

For working commands see [the bridge reference](STUDIO_BRIDGE.md). For setup issues start with [the sample](docs/TRY_IT.md). These are development ideas, not available operations.

## From recent sessions

- [ ] Audition two arrangements against the same lead-in. Check independent MIDI pools, media offsets, level matching and protected items.
- [ ] Make a repeatable guide-track workflow: audition a scratch instrument, export a count-in and backing without it, preserve the real performance.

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

- [x] Read bars and append metre changes. Checked 7/4 → 3/4 → 7/4 and two undos with a prior MIDI item in a muted sandbox.

- [x] Create named MIDI items together with `batch_midi`. Verified in a disposable two-track project: bad second target rejected, mid-batch failure rolled back, successful batch removed by one native undo.

- [x] Document client registration checks and add read-only `health` for supported operations, session expiry and active project checks.

- [x] Expose bypass, offline and formatted FX values. Tested in a disposable project with ReaEQ, Analog Lab V and Helix Native. ReaEQ gain readback and restoration passed; visually comparing the native windows is still pending.

- [x] Hum-to-MIDI: compensate for tuning and smooth vibrato within voiced runs. Six synthetic cases pass. Before merging, check 5–10 real solo hums, including a fast joined phrase.

## Done when

A repeatable example works through the client, not only through a one-off script. Include failure cases, actual readback, undo where relevant and setup instructions. [Report a missing workflow](https://github.com/cclawton/reascript-mcp/issues/new?template=studio-test.md).