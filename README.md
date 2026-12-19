# reascript-mcp

[MIT License](LICENSE) · [CI runs](https://github.com/cclawton/reascript-mcp/actions/workflows/ci.yml) · [Why two bridges?](docs/adr/0001-specialist-mixing-bridge.md)

Control a running REAPER session from an MCP client, or inspect a saved project offline. The musician supplies the performance and decides what stays. REAPER handles audio and edits. Python measures renders and turns a solo hum into editable MIDI.

[Arrangement workflows](STUDIO_BRIDGE.md#plan-metre-before-adding-media): plan metre changes before adding takes, compare two renders with the same lead-in, or make a rehearsal mix and a backing track with the guide removed. The WAV tools use the audio extra and write to new directories.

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

## Studio strategy

1. Read the active session before changing it. Match the exact project path and track GUID, not the selection or the order of tracks.
2. Preview changes first. Use the local Lua bridge for repeatable operations, then check the returned values. Do not treat command dispatch as proof.
3. Render a copy to judge the result. Compare a mix with individual tracks at the same time range. Keep the original takes and leave the choice of sound to the musician.
4. Keep audio on the workstation. Send compact measurements or MIDI to the client. No cloud audio service or model subscription is required by this server.

## Tools

| MCP name | Purpose |
|---|---|
| `studio_bridge` | Inspect, mix, navigate, edit FX and MIDI, capture takes and render a preview. See [setup and operation reference](STUDIO_BRIDGE.md). |
| `analyze_audio` | Local sample peak, RMS, integrated loudness, frequency bands and stereo correlation. |
| `hum_to_midi` | Track one pitched voice with pYIN. Write a new MIDI file with the requested tempo and meter. |
| `parse_rpp_project_tool` | Inspect the saved RPP without opening REAPER. Unsaved edits are not visible. |
| `generate_reascript_tool`, `write_reascript_file_tool` | Generate standalone Lua for review or manual use. |

Use a trusted local client only. The bridge is read-only by default; that does not sandbox other tools or restrict what the client can do with local files. The live bridge targets macOS. Start REAPER yourself.

## Optional audio and development dependencies

In the activated environment above, install both extras for the full test suite:

```bash
python -m pip install -e '.[audio,dev]'
```

## Run tests

```bash
python -m pytest -q
```

The dev extra runs Lua 5.4 against a simulated host. Exercise recording and undo in a disposable project before working on a song.

## Use as MCP server

```bash
python -m reascript_mcp.server
```

Example MCP config:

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

## Checking a contribution

Pull requests targeting `main` and pushes to `main` run [Studio CI](.github/workflows/ci.yml). GitHub installs the package on Linux with Python 3.11–3.14, checks for the packaged Lua script, then runs the tests with synthetic audio and a simulated REAPER host. A separate Bandit job checks Python code for findings of at least medium severity and confidence. CI does not run REAPER, test physical inputs or listen to a mix.

To reproduce the installed-package tests in a fresh virtual environment on macOS or Linux:

```sh
python -m pip install '.[audio,dev]'
python -m pip check
python -I -m pytest -c /dev/null --import-mode=importlib -q -rs tests
```

## Direct Python examples

```python
from reascript_mcp.tools.parse_rpp_project import parse_rpp_project
from reascript_mcp.tools.generate_reascript import generate_reascript

print(parse_rpp_project("song.rpp"))

script = generate_reascript("list_tracks", {"output_path": "tracks.json"})
print(script["script"])

from reascript_mcp.tools.write_reascript_file import write_reascript_file
write_reascript_file("list_tracks", {"output_path": "tracks.json"})
```
