# Your first session

Run the [quick start](../README.md) first. Choose one path below. No commercial instruments or particular LLM are needed.

## 1. Test the server, not just the parser

From the activated checkout, paste this into a macOS terminal. It starts a local MCP client and server over stdio, lists tools, reads the sample and previews a fader setting. It never starts REAPER. No model receives the file.

```bash
python - <<'PY'
import asyncio, json, sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    server = StdioServerParameters(command=sys.executable, args=['-m', 'reascript_mcp.server'])
    project = str(Path('examples/First Session.RPP').resolve(strict=True))
    async with stdio_client(server) as streams, ClientSession(*streams) as client:
        await client.initialize()
        print(sorted(t.name for t in (await client.list_tools()).tools))
        async def call(name, **args):
            result = await client.call_tool(name, args)
            assert not result.isError, result.content
            return json.loads(result.content[0].text)
        data = await call('parse_rpp_project_tool', project_path=project)
        print(data['summary'])
        assert (data['track_count'], data['item_count'], data['time_signature']) == (2, 1, '7/4')
        preview = await call('studio_bridge', project_path=project, operation='volume_db',
                             track_guid='{00000000-0000-4000-8000-000000000001}',
                             value=-6, execute=False)
        assert preview['status'] == 'dry_run'
        print(preview)

asyncio.run(main())
PY
```

Look for the project summary and `dry_run`. A preview validates arguments only. It cannot confirm an open tab, a real track or a successful edit.

## 2. Try your own MCP client

Use the [stdio configuration](../README.md#use-as-mcp-server). Replace both paths with absolute paths. Run `pwd` from the checkout to get its location. The client starts the server; the server waiting quietly on stdin is normal. Restart the client after changing configuration. For a hosted assistant, even track names and tool results may go to its provider. Use the sample, not a private project.

> Use parse_rpp_project_tool on the absolute path I supply. List the track names, item counts and starting metre. Do not generate or run scripts.

Expected: Guide keys has one item. Spare track has none. The starting metre is 7/4. The parser is not a complete REAPER reader; do not infer note timing or later metre changes from this summary.

## 3. Optional live test on macOS

Save a **copy** of the example outside the checkout as `Preview.RPP`. Open that copy in REAPER yourself. Stop transport and follow [the bridge startup instructions](../STUDIO_BRIDGE.md) with the default read-only session. Preparing a session replaces any previous bridge session. Never use your working recording for this test.

> Use studio_bridge inspect on the exact active absolute path. Show me the two tracks. Use the returned GUID for Guide keys to preview volume_db at −6 with execute=false. Inspect again and confirm the gain did not change. No other operations.

The fader must stay put. `offline` means no prepared session; a timeout can also mean the Lua action is no longer running. Check the tab, inspect and restart the read-only bridge if necessary. End with `studio_bridge` operation `stop`, `execute:true` on that same path. This stops the bridge, not the transport. For edits, recording and render restrictions read [the operation reference](../STUDIO_BRIDGE.md) first.

## Tell me how it went

[Send a test report](https://github.com/cclawton/reascript-mcp/issues/new?template=studio-test.md), even if it worked. A failed step and what you expected are more useful than a full transcript. Strip paths, credentials, device IDs and personal material.
