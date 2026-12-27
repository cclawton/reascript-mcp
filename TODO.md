# Studio backlog

For working commands see [the bridge reference](STUDIO_BRIDGE.md). For setup issues start with [the sample](docs/TRY_IT.md). These are development ideas, not available operations.

## Night shift queue

This queue supersedes promotion until it is complete. Tests use synthetic fixtures only. No REAPER, real songs, or installs.

- [x] Harden `checkpoint_song` and `restore_version`. Reject a restore inside the archive, case and Unicode path aliases, symlink paths, missing media, bad checksums and interrupted copies. Never overwrite an existing folder. A failed copy removes the new directory without following links. Tests: `test_restore_rejects_output_inside_archive`, `test_case_alias_media_creates_nothing`, `test_unicode_alias_media_creates_nothing`, `test_media_aliasing_the_project_name_creates_nothing`, `test_restore_rejects_case_alias_paths`, `test_interrupted_checkpoint_removes_the_new_directory`, `test_interrupted_restore_removes_the_new_directory`, `test_symlink_checkpoint_paths_create_nothing`, `test_missing_media_does_not_create_restore`.
- [x] Extend `compare_versions` to embedded MIDI notes: pitch, channel, velocity, start and end. Deltas accumulate. Note-on velocity 0, status 8n, and all-notes-off end a note. Offset, rate, external files, non-QN timing, empty pools, sysex, nested sources, overlap and missing note-offs set `notes` null and `notes_limit` instead of guessing. Tests: `test_embedded_note_uses_event_deltas`, `test_note_off_velocity_zero_and_channel_are_read`, `test_unsupported_midi_is_named_and_not_guessed`, `test_default_offset_rate_and_ignored_control_changes_match`, `test_all_notes_off_ends_sounding_notes`.
- [x] Compare track level, mute and FX changes by name, order, bypass or state. Never emit raw plugin data. Reorder keeps a unique GUID, FXID or name. Duplicate names without an id are `ambiguous-identity` and are not paired. Tests: `test_track_level_and_mute_are_compared_apart_from_arrangement`, `test_fx_bypass_and_state_hide_plugin_data`, `test_fx_reorder_matches_unique_names`, `test_ambiguous_fx_identity_is_not_paired`, `test_reordered_tracks_keep_their_levels`, `test_ambiguous_track_identity_is_not_paired`, `test_added_fx_is_named_without_its_state`, `test_plugin_window_and_bad_level_are_not_guessed`, `test_fx_metadata_after_the_plugin_is_state_not_a_chain_failure`, `test_fxid_after_the_plugin_pairs_a_reorder`, `test_added_track_is_not_a_mix_match`, `test_unnamed_one_sided_track_is_not_a_mix_match`.
- [ ] Musician-readable `summary`, keeping `differences` and `mix`. Done for file-order before/after positions (not proof of a move): track, item, section, bar and beat only on one shared x/4 tempo when both ends fall on a beat with source rounding uncertainty inside the 1e-6 beat tolerance and one named marker covers them, and the item count is unchanged. Otherwise `limit` is `tempo-map`, `off-grid`, `section`, `item-identity` or `item-count`, and no bar is invented. A shared non-finite bpm is `tempo-map` and does not raise. Unequal item counts produce no zipped file-order position or length lines and are not called a move. A named item is described as added, not a move, when that same-named track has no items on the left, and as removed when it has no items on the right: a bar only under the same shared-metre rules, otherwise `tempo-map`, `off-grid` or `section` and seconds. A non-finite position on such an item is `unreadable` with no number or bar. The source file is not copied. A fader, mute, whole-chain bypass, insert bypass, offline, chain order, insert state change, or an added or removed insert names the track with `no-position`; the insert lines also name the plugin and do not copy its body. Chain order uses the zero-based slots. An unreadable fader is named with `limit` `unreadable` and no number or bar. An unreadable mute is named with `limit` `unreadable` and no number or bar. When the fader and the mute are both unreadable, the line is named `level-mute` and still states no number and no bar. A length change with the same item count and the same source description is named in seconds with `limit` `duration`, including when the position also changed, and is not a bar. When both sides still have items and the counts differ, unique valid IGUIDs that match across the snapshots name the inserted or removed item; a missing, malformed or repeated IGUID, or no IGUID in common, states both counts and does not name it. Under those same IGUID rules, a changed length on a same-named item matched on both sides is named in seconds with `limit` `duration`, after the added or removed lines, when both sides have the same non-empty source description and both lengths are finite and not negative; it is not a bar and its position change is not reported. If either of those lengths is missing, non-finite or negative, the line has the same place, `limit` `unreadable` and no number. If the source descriptions there are unequal or empty, the line has the same place, `limit` `item-identity` and no number, even when a length is unusable: it says the length was not compared because item identity is uncertain. A missing, non-finite or negative length, when the count and sources still match, is named with `limit` `unreadable` and no number. Unequal sources are not given a duration: the line says item identity is uncertain and states no number. A region (`MARKER` flags bit 0 set) is not a section marker: it does not supply a section name or block a real marker at the same position. An added region start (a region line with a non-empty name whose id is not on any region line on the left, including an empty-name line) is named in seconds with `limit` `region` and is not a bar. A removed region start (its id is not on any region line on the right) is named the same way, before the added lines. An empty name on a shared id is not added, not removed and not renamed, and the summary states nothing for it. A non-finite region start is named with `limit` `unreadable` and states no number. Not yet: a renamed region; the region end line; tempo envelopes. Tracks and equal-length items are still zipped in file order. Tests: `test_summary_places_an_item_on_a_shared_bar`, `test_summary_does_not_guess_a_bar_when_the_tempo_map_changes`, `test_summary_does_not_round_an_off_grid_position`, `test_summary_names_a_missing_section`, `test_summary_does_not_invent_a_bar_for_a_fader`, `test_summary_does_not_guess_a_bar_for_an_infinite_tempo`, `test_summary_does_not_narrate_an_inserted_item_as_a_move`, `test_summary_names_an_added_item_on_a_shared_bar_without_calling_it_a_move`, `test_summary_names_an_added_item_in_seconds_when_the_tempo_map_changes`, `test_summary_names_an_added_off_grid_item_in_seconds`, `test_summary_names_an_added_item_when_no_section_covers_it`, `test_summary_names_a_removed_item_on_a_shared_bar_without_calling_it_a_move`, `test_summary_names_a_removed_item_in_seconds_when_the_tempo_map_changes`, `test_summary_names_an_item_length_in_seconds_without_a_bar`, `test_summary_names_a_length_and_a_position_without_turning_length_into_a_bar`, `test_summary_names_a_matched_iguid_length_when_the_count_differs`, `test_summary_names_an_unreadable_matched_iguid_length_when_the_count_differs`, `test_summary_does_not_state_a_matched_iguid_length_when_sources_differ`, `test_summary_does_not_guess_an_unreadable_fader`, `test_summary_counts_a_longer_list_without_naming_the_inserted_item`, `test_summary_counts_a_longer_left_list_without_naming_the_removed_item`, `test_summary_names_level_mute_without_a_number`, `test_summary_names_an_unreadable_mute_without_a_number`, `test_summary_names_a_missing_length_without_a_number`, `test_summary_does_not_state_a_length_when_sources_differ`, `test_summary_names_an_insert_bypass_without_a_bar`, `test_summary_names_an_insert_offline_change_without_a_bar`, `test_summary_names_an_insert_reorder_without_a_bar`, `test_summary_names_whole_chain_bypass_without_a_bar`, `test_summary_names_an_insert_state_change_without_its_body`, `test_summary_names_an_added_insert_without_its_body`, `test_summary_names_a_removed_insert_without_its_body`, `test_summary_does_not_use_a_region_as_a_section`, `test_summary_names_an_added_region_in_seconds_without_a_bar`, `test_summary_names_an_added_region_with_an_unreadable_start`, `test_summary_names_a_removed_region_without_a_bar`, `test_summary_does_not_treat_an_empty_region_name_as_added_or_renamed`, `test_summary_does_not_treat_a_cleared_region_name_as_removed_or_renamed`, `test_summary_still_names_an_added_region_when_the_id_is_new`.
- [ ] First offline piano slice: candidate notes or MIDI to editable two-staff MusicXML, validated durations, dry-run and exclusive output. Document local separation, Basic Pitch, optional PDF engraving, open-source options, licensing, dependencies and unverified accuracy. No installs, model downloads or real audio.

## Song version management

- [x] `branch_song`: copy saved projects with a parent revision and verified relative media.
- [x] `checkpoint_song`: create verified archives and report external dependencies.
- [x] `compare_versions`: report arrangement differences between two saved projects. No audio render.
- [ ] `compare_versions` excerpts: render matched audio for the reported differences.
- [ ] `promote_changes`: preview approved sections and refuse stale or protected changes.
- [x] `restore_version`: verify a checkpoint and restore into a fresh folder only.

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