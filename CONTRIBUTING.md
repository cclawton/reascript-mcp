# Contributing to reascript-mcp

Start with a studio problem. What did you ask for, what happened, and what should the engineer have done instead? [Report a test result](https://github.com/cclawton/reascript-mcp/issues/new?template=studio-test.md) or open a small pull request against `main`.

## Adding a tool

- Follow the [sample setup](README.md#try-it-without-a-daw-or-an-ai-account), then install the extras below. Work on a branch.
- Add a test using synthetic audio or a small sample project. Don't include private recordings, project paths, API keys or credentials.
- Keep the implementation in [src/reascript_mcp](src/reascript_mcp) and expose the tool in [server.py](src/reascript_mcp/server.py). For live operations, check both [bridge.py](src/reascript_mcp/bridge.py) and [bridge.lua](src/reascript_mcp/bridge.lua). Preserve read-only defaults and test the refusal cases as well as the successful edit.
- Update the [operation reference](STUDIO_BRIDGE.md) where relevant. Include a musician's example and say what you tested locally, what ran in REAPER and what still needs a listen. Review AI-generated changes yourself before submitting.

## Optional audio and development dependencies

In the activated environment from the sample setup, install both extras for the full test suite:

```bash
python -m pip install -e '.[audio,dev]'
```

## Run tests

```bash
python -m pytest -q
```

The dev extra runs Lua 5.4 against a simulated host. Exercise recording and undo in a disposable project before working on a song.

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

print(parse_rpp_project("examples/First Session.RPP"))

script = generate_reascript("list_tracks", {"output_path": "tracks.json"})
print(script["script"])

from reascript_mcp.tools.write_reascript_file import write_reascript_file
write_reascript_file("list_tracks", {"output_path": "tracks.json"})
```