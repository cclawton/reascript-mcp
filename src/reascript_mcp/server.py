"""FastMCP server exposing Reaper/ReaScript helper tools."""

from __future__ import annotations

import json
from typing import Any

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:  # Allows pure unit tests without the MCP package installed.
    FastMCP = None  # type: ignore[assignment]

from .audition import audition_ab, audition_set
from .audition import guide_pair
from .bridge import command, receipt
from .audio import analyze, transcribe
from .tools.generate_reascript import generate_reascript
from .tools.parse_rpp_project import parse_rpp_project
from .preview import branch_song, checkpoint_song, clone_preview, compare_versions, restore_version
from .tools.write_reascript_file import write_reascript_file

_tool_registry: dict[str, dict[str, Any]] = {
    "audition_set": {"description": "Compare multiple arrangements at matched loudness", "fn": audition_set},
    "audition_ab": {"description": "Compare arrangements at matched loudness", "fn": audition_ab},
    "guide_pair": {"description": "Export rehearsal and clean backing with count-in", "fn": guide_pair},
    "analyze_audio": {"description": "Measure local audio", "fn": analyze},
    "hum_to_midi": {"description": "Transcribe one voice locally", "fn": transcribe},
    "bridge_receipt": {"description": "Recover a late reply without resending a command", "fn": receipt},
    "studio_bridge": {"description": "Inspect or adjust the active project.", "fn": command},
    "parse_rpp_project": {
        "description": "Parse a .rpp Reaper project file into compact JSON state readback.",
        "fn": parse_rpp_project,
    },
    "generate_reascript": {
        "description": "Generate Lua ReaScripts for supported project-control actions.",
        "fn": generate_reascript,
    },
    "branch_song": {"description": "Branch a saved song at a verified revision", "fn": branch_song},
    "checkpoint_song": {"description": "Archive a saved song and report external dependencies", "fn": checkpoint_song},
    "compare_versions": {"description": "Report arrangement, mix and a musical summary between two saved projects", "fn": compare_versions},
    "restore_version": {"description": "Verify a checkpoint and restore it into a new directory", "fn": restore_version},
    "clone_preview": {"description": "Validate and optionally clone a saved project", "fn": clone_preview},
    "write_reascript_file": {
        "description": "Generate and write a Lua ReaScript file for loading/running in Reaper.",
        "fn": write_reascript_file,
    },
}

mcp = FastMCP("reascript-mcp") if FastMCP is not None else None

if mcp is not None:
    mcp.tool()(guide_pair)
    mcp.tool()(audition_set)
    mcp.tool()(audition_ab)

    @mcp.tool()
    def analyze_audio(path: str) -> str:
        """Measure local audio (audio extra): LUFS, peak, RMS, bands and stereo correlation."""
        return json.dumps(analyze(path), allow_nan=False)

    @mcp.tool()
    def hum_to_midi(path: str, output: str, bpm: float, numerator: int, denominator: int) -> str:
        """Transcribe one local hum (max 90s) to a NEW .mid file, preserving performance timing."""
        return json.dumps(transcribe(path, output, bpm, numerator, denominator))

    @mcp.tool()
    def bridge_receipt(request_id: str) -> str:
        """Consume a late reply once by timeout ID. Never resend the command."""
        return json.dumps(receipt(request_id))

    @mcp.tool()
    def studio_bridge(project_path: str, operation: str = "inspect", track_guid: str = "",
                      value: Any = None, execute: bool = False) -> str:
        """health: read supported operations, writable permission and recording state without editing.
        Inspect live tracks, mute (bool), volume_db (absolute), or stop bridge only.
        transport/play/halt, cursor seconds, marker ID, loop [first,last] inclusive bars, repeat bool.
        fx_list, params [fxGUID,start], set_param [fxGUID,index,0..1], set_preset [fxGUID,name].
        takes, notes [takeGUID,start], insert_note [takeGUID,startPPQ,endPPQ,channel,pitch,velocity],
        edit_note [takeGUID,index,oldStart,oldEnd,channel,oldPitch,oldVelocity,start,end,pitch,velocity].
        arrangement_sources: audit item locks, shared MIDI pools and take offsets.
        metre: bar number (1-based). add_metre: [bar,numerator,denominator] after all media and markers.
        batch_midi: omit outer track_guid. value is 1..32 {track_guid,name,start_qn,length_qn,
        notes:[[start,end,channel,pitch,velocity],...]} items. Absolute item start, relative note
        offsets in quarter notes. Optional keyswitches use note format. Optional events:
        [offset,"bend",channel,-8192..8191], [offset,"cc",channel,controller,value],
        [offset,"program",channel,program]. Stopped only; no item overlaps; one undo. Preview is offline.
        inputs lists hardware. arm mono input index, disarm, record max seconds, finish, recorded paths.
        Only record with musician consent. bounce [start,end] seconds in Preview.RPP (optional track GUID).
        Supply exact absolute RPP and track GUID from inspect. Edits and stop default to preview.
        """
        return json.dumps(command(project_path, operation, track_guid, value, execute))

    @mcp.tool()
    def parse_rpp_project_tool(project_path: str) -> str:
        """Parse a Reaper .rpp project into compact JSON state readback."""

        return json.dumps(parse_rpp_project(project_path), indent=2)

    @mcp.tool()
    def generate_reascript_tool(action: str, params_json: str = "{}") -> str:
        """Generate a Lua ReaScript for a supported action.

        params_json is a JSON object string so MCP clients can pass flexible
        action-specific parameters.
        """

        params = json.loads(params_json)
        if not isinstance(params, dict):
            raise ValueError("params_json must decode to an object")
        return json.dumps(generate_reascript(action, params), indent=2)

    mcp.tool()(clone_preview)
    mcp.tool()(branch_song)
    mcp.tool()(checkpoint_song)
    mcp.tool()(compare_versions)
    mcp.tool()(restore_version)

    @mcp.tool()
    def write_reascript_file_tool(
        action: str,
        params_json: str = "{}",
        output_dir: str = "generated_reascripts",
        filename: str | None = None,
    ) -> str:
        """Generate a supported Lua ReaScript and write it to disk."""

        params = json.loads(params_json)
        if not isinstance(params, dict):
            raise ValueError("params_json must decode to an object")
        return json.dumps(write_reascript_file(action, params, output_dir, filename), indent=2)


def main() -> None:
    if mcp is None:
        raise RuntimeError("mcp package is not installed. Run: pip install -e .")
    mcp.run()


if __name__ == "__main__":
    main()