# reascript-mcp

[Getting started](#getting-started) · [Studio prompts](#prompts-from-the-studio) · [For developers](#for-developers) · [Contributing](CONTRIBUTING.md) · [MIT License](LICENSE)

## An AI studio engineer for REAPER

I've got the guitar in my hands. The intro is in 7/4, the verse is in 4/4, and I got the intro right. I want to go again from bar 9 without losing the take I just played.

That's why I'm building `reascript-mcp`. I want to talk to an engineer while I'm working on a song and spend less time putting the guitar down to drive the computer.

**I'm the muso.** I bring the riff, the voice memo or the performance. I decide where the chorus comes in, listen to the alternatives and choose what stays.

**The AI is the studio engineer.** Its job is to check which session is open, translate my request into specific edits and tell me what actually changed. If I ask for the guitar to be louder, it should first find out whether I mean the signal being recorded, what I hear in the monitors or the guitar in the mix. Those are three different jobs.

This repository supplies the tools. An AI client such as Hermes calls them through the Model Context Protocol (MCP). You choose the client and model. You can also use the Python tools without either.

> “Show me what’s in the project and preview setting the guide keys to −6 dB. Don’t move the fader yet.”

![First Session in 7/4 at 120 BPM. Guide keys has one MIDI item, Spare track is empty, and the −6 dB change is a dry run.](docs/first-session.png)

*Screenshot of the [sample session results](docs/TRY_IT.md), formatted for this guide. Your MCP client will display them differently.*

## Why I chose REAPER

[ReaScript](https://www.reaper.fm/sdk/reascript/reascript.php) lets me ask REAPER which track I'm about to change and read the fader back afterwards. A local Lua script does that work inside REAPER, so the engineer doesn't have to guess where a control is on my screen.

REAPER also saves projects as text (`.RPP`). That means I can compare two saved arrangements without opening either one. When I go back into the session, I can still move a MIDI note, swap a preset or pick a different take myself.

## Getting started

1. **Try the [sample project](#try-it-without-a-daw-or-an-ai-account).** The commands below read a saved file. You don't need REAPER or an AI account for this step.
2. **[Connect your client](#use-as-mcp-server).** Give it the absolute paths to the checkout and its Python interpreter. [Test the connection](docs/TRY_IT.md) by asking what's in the sample.
3. **For live control on macOS**, open a disposable copy in REAPER, stop playback and [start the Lua bridge](STUDIO_BRIDGE.md). Start read-only. Ask for a fader preview and check that the fader hasn't moved.
4. **Try one reversible edit.** Only enable writes when you're ready. Check the project and track first, make the change, then read it back and listen. [How I run a session](docs/STUDIO.md) covers the workflow.

## Prompts from the studio

These are paraphrases of requests I've made while recording. Give your client the relevant file paths or open the test project first. The client may need several tool calls to answer one question.

| What I'd ask | What the engineer can use |
|---|---|
| I've been away from this song for a week. What's in the saved project? Which tracks are empty and what metre does it start in? | `parse_rpp_project_tool` reads the saved file, not unsaved edits. |
| The bass sounds different in the verse. Show me the bass tracks, which instruments are loaded and whether any are bypassed. Don't change anything. | `studio_bridge` with `inspect` and `fx_list` on the live session. |
| Keep the intro. Loop bars 9 to 16 so I can practise the verse. | Preview `loop` with `[9, 16]`, then execute only with permission. Both bar numbers are included. |
| I've hummed the melody on its own. Give me editable MIDI at 120 BPM in 4/4. I'll fix the notes that need it. | `hum_to_midi` for a single pitched voice. |
| Here's the backing and a separate guide guitar. Give me a count-in and two versions: one to learn, one to play over without the guide. | `guide_pair` with aligned stems. |
| I preferred yesterday's mix. Compare the two saved versions. Did I change the bass level or move the chorus marker? | `compare_versions` reports differences it can establish from the files. |

The MIDI transcription and WAV examples need the [audio extra](#optional-audio-tools). For more examples, see [arrangement and listening workflows](STUDIO_BRIDGE.md#plan-metre-before-adding-media).

## Try it without a DAW or an AI account

Start here if you want to help test. On macOS, use Git and Python 3.11 or newer. No plugin, audio interface, model key or personal project needed. The server uses Unix `fcntl`; native Windows is not supported by this setup.

```bash
git clone https://github.com/cclawton/reascript-mcp.git
cd reascript-mcp
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -c 'from reascript_mcp.tools.parse_rpp_project import parse_rpp_project; print(parse_rpp_project("examples/First Session.RPP")["summary"])'
```

Expected: `First Session.RPP: 2 tracks, 1 media items, 120 BPM, 7/4`. This tests the saved-file parser, not live DAW control. The [sample](examples/First%20Session.RPP) contains two MIDI notes and no instrument, so silence on playback is expected.

**Next:** [Connect an MCP client and try a read-only session](docs/TRY_IT.md) · [How I run the studio](docs/STUDIO.md) · [What still needs building](TODO.md) · [Report a test result](https://github.com/cclawton/reascript-mcp/issues/new?template=studio-test.md)

## Before you use a real song

- Check the active project path and the track's unique ID (GUID). Track numbers can change. A dry run validates arguments, not the live target.
- Keep the original takes. A checkpoint helps you recover a saved project. A render lets you judge the sound. Neither captures unsaved edits to a different tab.
- The server processes audio locally. A hosted AI client may send track names or tool results to its provider. Check what your client shares before pointing it at a private session.

## For developers

### How I run the studio

I use [Hermes Agent](https://hermes-agent.nousresearch.com/docs) with **GPT-6.3 Astra** through my ChatGPT subscription via OpenAI Codex. When I'm at the mic or holding a guitar, I can reach Hermes from my phone or laptop over [Tailscale](https://tailscale.com/). REAPER and the Lua bridge stay on the studio Mac. You don't need my subscriptions or network setup to use these tools.

### The night shift

If something slows me down in a session, it goes on the [backlog](TODO.md). Hermes schedules two coding sessions a night, at **11 pm and 3 am Melbourne time**. Each run tackles one small improvement in a separate checkout and tests it with synthetic material. The job doesn't touch my songs, drive live REAPER or publish changes. I review the work before it lands here.

**Got some spare tokens?** I'd love you to use your own coding assistant to tackle a small [issue](https://github.com/cclawton/reascript-mcp/issues), review what it wrote and [send a pull request](CONTRIBUTING.md) with a test. Keep your API keys and login tokens to yourself. If you play rather than code, tell me what you asked your engineer to do and where it got stuck.

### Optional audio tools

For hum-to-MIDI and WAV processing, run this in the virtual environment from the [sample project setup](#try-it-without-a-daw-or-an-ai-account):

```bash
python -m pip install -e '.[audio]'
```

### Use as MCP server

```bash
python -m reascript_mcp.server
```

Your client normally starts the server for you. Replace both paths in this example:

```json
{
  "mcpServers": {
    "reascript-mcp": {
      "command": "/path/to/reascript-mcp/.venv/bin/python",
      "args": ["-m", "reascript_mcp.server"],
      "cwd": "/path/to/reascript-mcp"
    }
  }
}
```

### Tools

| MCP name | Purpose |
|---|---|
| `studio_bridge` | Inspect, mix, navigate, edit FX and MIDI, capture takes and render a preview. See [setup and operation reference](STUDIO_BRIDGE.md). |
| `checkpoint_song`, `branch_song`, `clone_preview`, `compare_versions`, `restore_version` | [Work with saved projects](STUDIO_BRIDGE.md#checkpoint-a-saved-song-offline), compare arrangements and restore into a new folder. |
| `audition_ab`, `audition_set`, `guide_pair` | Compare renders or make rehearsal and backing tracks from aligned WAV files. |
| `analyze_audio` | Local sample peak, RMS, integrated loudness, frequency bands and stereo correlation. |
| `hum_to_midi` | Track one pitched voice with pYIN. Write a new MIDI file with the requested tempo and meter. |
| `parse_rpp_project_tool` | Inspect the saved RPP without opening REAPER. Unsaved edits are not visible. |
| `generate_reascript_tool`, `write_reascript_file_tool` | Generate standalone Lua for review or manual use. |

Use a trusted local client only. The bridge is read-only by default; that does not sandbox other tools or restrict what the client can do with local files. The live bridge targets macOS. Start REAPER yourself.

[Why two bridges?](docs/adr/0001-specialist-mixing-bridge.md) · [Development setup, tests and Python examples](CONTRIBUTING.md)
