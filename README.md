# reascript-mcp

Control a running REAPER session from an MCP client, or inspect a saved project offline. The musician supplies the performance and decides what stays. REAPER handles audio and edits. Python measures renders and turns a solo hum into editable MIDI.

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

## Install

```bash
cd reascript-mcp
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[audio,dev]'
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
