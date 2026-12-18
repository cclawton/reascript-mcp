# How I run the studio

I bring a riff, a chord change or a voice memo. I want to be able to ask for a quieter verse or a different bass entry without giving up control of the session. The result I want is an editable REAPER project, not a finished song from a prompt.

[Try the small example first](TRY_IT.md). You can run it without my instruments or subscriptions.

## What runs where

- **REAPER** hosts the instruments, performances and audio routing. The local Lua bridge reads the active tab, checks the target and returns results to Python. The [operation reference](../STUDIO_BRIDGE.md) is the list of supported live commands.
- **The Python MCP server** gives a trusted client named tools. The base install reads saved projects and talks to the bridge. The audio extra measures renders and turns a solo hum into MIDI. Neither the server nor the example chooses an LLM.
- **My client is Hermes.** It holds the musical brief and calls tools. Other stdio MCP clients can use the server. My local skills, model accounts and scheduled reviews are not installed by this repo.
- **OpenCode and Claude Code** help with scripting and extending the tools. They are optional development tools, not necessary parts of a playback session. Local MOSS-Music is an experimental second opinion on audio, not part of this package. A meter reading is not a listening judgement.

## A session you can reproduce

1. Save a disposable copy with all media resolved. Start read-only. Ask which tracks are muted, and confirm that the result matches REAPER.
2. Ask for a preview of an **absolute** fader setting. Read the old value. If you want to test an actual change, use the explicit writable procedure in the reference on the copy only. Check the receipt against REAPER, undo and inspect again.
3. For a listening test, use a copy named `Preview.RPP` with an audible recording you own. Bounce the same passage twice, changing one thing. Match loudness before choosing. Keep the source and the editable alternative.
4. For a hummed idea, supply an isolated voice rather than a full mix. Keep the original timing. Review the MIDI before importing it on a separate track.

### Example agent brief

> Inspect the active project first. Stop if it is not the path I gave you or anything is recording. Use track GUIDs, not track numbers. Show the change before writing. Never save over my original. Report what you verified and what I still need to hear. If a tool is missing, say so rather than treating generated code as a completed edit.

## How I compare models

Use the least expensive route that reliably completes the job. A local command beats generating the same script twice. These are examples of my setup, not automatic routing rules or required purchases.

| Job | Starting point | What counts as a win |
|---|---|---|
| Musical direction, arrangement, lyrics | Astra; Grok for another view | A phrase I can sing or an arrangement I keep after the next session |
| Quick Lua work | DeepSeek Flash and Amazon Ergo via OpenCode/OpenRouter | Seconds to a correct, tested result, including retries |
| Reusable tools and review | Claude Code via ACP | Regression tests, safe failure and a verified repeat via MCP |
| Listening | Local audio analysis and optional MOSS | Identify real differences and avoid hearing changes in identical clips |

For a small comparison, give each coding model the same three tasks: convert an inclusive bar range to seconds across a metre change, find a unique track by GUID, and select unmuted MIDI note starts in a half-open tick range. Test missing and duplicate tracks, muted notes, multiple channels and notes exactly on the boundary. Use a fake host first. Record model version, provider, effort, elapsed time, retries, actual spend and failures. Do not pay for a second model just to carry out a known bridge operation.

In one local trial Flash finished first but misread `MIDI_GetNote`; Ergo passed all the checks. That is a reason to verify the result, not a permanent ranking. For music, compare the same lead-in at matched volume and allow “neither”.

## What is still manual

I have used session-specific Lua to build mixed-metre arrangements, clone independent takes and audition alternative sections. These are **not** single commands in the published server. The [backlog](../TODO.md) tracks the gaps. A capability is ready when another person can repeat it with documented tools, without my script or song files.

## Optional mixing tools

See [the two-bridge trial](MIXING_TRIAL.md) for a reproducible comparison with `mthines/reaper-mcp`. It is not installed by this package. Run one bridge at a time.

## Sharing changes

For each reusable improvement: update the operation reference, add a small synthetic test, try it from a clean install, then update the backlog. Keep songs, device IDs, authentication files, local paths, proprietary presets and private conversations out of test reports. A model release alone is not a reason to change the defaults.
