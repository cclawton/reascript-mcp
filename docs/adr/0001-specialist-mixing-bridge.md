# ADR 0001: Use a separate bridge for specialist mixing

**Status:** Accepted for optional use, not automatic switching.

## Context

A musician may want to capture a melody, edit its timing and then compare two mixes. Capture needs precise project and take targeting. Comparing mixes needs live meters, snapshots and a reliable way to restore the earlier settings. Maintaining both toolsets here would take time away from recording and arrangement.

## Decision

Keep `reascript-mcp` responsible for recording, hum-to-MIDI, protected edits and arrangement work. Use [mthines/reaper-mcp](https://github.com/mthines/reaper-mcp) as an optional, separately installed tool for live meters and mixer snapshots. It is not a runtime dependency. Do not start it automatically or forward requests to it.

Run one bridge at a time. Stop the first bridge, confirm shutdown, then check project identity, transport, track order and routing again in the second. Never reuse track indexes across sessions. Metering can insert FX and start playback. Default to a disposable copy, disable telemetry before setup and get permission before modifying a song or importing a preset. If a command times out, inspect the result before retrying.

## Evidence and limits

In the [disposable trial](../MIXING_TRIAL.md), both paths agreed on loudness for a steady test tone. The specialist bridge restored a fader from a scoped snapshot and removed its meters. This did not prove complete plugin state restoration, musical quality or live preset import. A snapshot is not a backup.

## Alternatives and consequences

- Building equivalent meters here gives tighter control but duplicates DSP and host testing.
- Replacing this bridge loses our current capture workflow and permission contract unless we rebuild them elsewhere.
- Keeping both means two installations, a manual handoff and separate compatibility checks. We accept that cost rather than let two writers compete for the active project.

Revisit if the handoff repeatedly causes errors, upstream changes its privacy or restore behaviour, or a required workflow cannot be isolated. Re-run the disposable trial before adopting a new upstream version. If it fails, keep using offline file analysis; do not silently switch bridges.
