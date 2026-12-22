from reascript_mcp.server import _tool_registry


def test_tool_registry_exposes_initial_reascript_tools() -> None:
    assert set(_tool_registry) == {
        "clone_preview",
        "branch_song",
        "checkpoint_song",
        "compare_versions",
        "restore_version",
        "parse_rpp_project",
        "generate_reascript",
        "write_reascript_file",
        "bridge_receipt",
        "studio_bridge",
        "audition_ab",
        "guide_pair",
        "analyze_audio",
        "audition_set",
        "hum_to_midi",
    }
    assert _tool_registry["parse_rpp_project"]["description"]
    assert _tool_registry["generate_reascript"]["description"]
    assert _tool_registry["write_reascript_file"]["description"]


def test_server_registers_expected_tools():
    import asyncio
    from reascript_mcp.server import mcp

    assert mcp is not None
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert {"parse_rpp_project_tool", "studio_bridge"} <= names
