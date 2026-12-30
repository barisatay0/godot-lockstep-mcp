# AGENTS.md — godot-lockstep-mcp

MCP server letting AI agents make, play, inspect, and test Godot 4.5+ games frozen in time between calls.
Architecture: **Python MCP stdio server** (`server.py`/`tools.py`/`session.py`) <-> **127.0.0.1 TCP JSON-lines** <-> **Godot GDScript bridge** (`bridge/runtime_bridge.gd`).

## File Map

| Path | Responsibility |
|---|---|
| `src/godot_lockstep_mcp/__init__.py`, `__main__.py` | `__version__` constant and `python -m` entrypoint |
| `src/godot_lockstep_mcp/cli.py` | CLI (`init`, `new`, `doctor`, `run`, or default stdio MCP server) |
| `src/godot_lockstep_mcp/server.py` | Stdio JSON-RPC MCP transport (`initialize`, `tools/list`, `tools/call`) |
| `src/godot_lockstep_mcp/tools.py` | Tool schemas, instructions, validation, handlers, compact text formatting |
| `src/godot_lockstep_mcp/session.py` | Godot process lifecycle, TCP JSON-lines bridge, isolated `user://` & temp dirs |
| `src/godot_lockstep_mcp/project.py` | Read-only `project.godot`/`godot_lockstep.json` parsing, Godot binary lookup, `GameError` |
| `src/godot_lockstep_mcp/scenario.py` | Scenario `Recorder`, `Runner`, env-var expansion, JUnit XML/JSON reports |
| `src/godot_lockstep_mcp/workshop.py` | Headless project creation, Godot XML docs index, `check_project`/`build`/`export` |
| `src/godot_lockstep_mcp/setup.py` | `init` client config writer (`.mcp.json`, Cursor, VS Code, etc.) & probe setup |
| `src/godot_lockstep_mcp/doctor.py` | Environment & project diagnostics (`doctor`) |
| `src/godot_lockstep_mcp/templates/probe.gd` | Example game probe copied by `init --probe` |
| `bridge/host.gd`, `host.tscn` | Launch scene (zero warnings); mounts `runtime_bridge.gd` & loads target scene |
| `bridge/runtime_bridge.gd` | Game-side TCP client; holds main thread between commands in `stepped` mode |
| `bridge/bridge_commands.gd` | Bridge command router (`ready`, `act`, `click`, `state`, `screenshot`, `ui`, `eval`, `check`, `tree`, `perf`) |
| `bridge/action_player.gd`, `input_driver.gd` | Step playback (`act`, `click`, hover/drag/scroll/look, `until`) & input injection |
| `bridge/ui_inspector.gd`, `node_inspector.gd` | Compact visible UI listing (incl. SubViewports) and live scene tree/property dump |
| `bridge/live_script.gd`, `json_values.gd`, `default_probe.gd` | Dynamic GDScript `eval` compiler, compact JSON encoder, default state probe |
| `bridge/error_log.gd`, `film_strip.gd`, `sound_listener.gd`, `perf_meter.gd` | Error/warning capture, contact-sheet filmstrip, audio listener, frame profiler |
| `bridge/workshop.gd`, `workshop.tscn`, `workshop_jobs.gd`, `build_kit.gd` | Headless `check`/`build` host (zero warnings) & scene/input/autoload helpers |
| `tests/test_server.py`, `test_commands.py`, `test_workshop.py` | Fast offline stdlib unit tests (<0.5 s total, no Godot needed) |
| `tests/live_check.py`, `tests/make_check.py` | Live Godot integration checks (`tests/demo_project/` has warnings-as-errors) |

(`bridge/` above is shorthand for `src/godot_lockstep_mcp/bridge/`.)

## Strict Engineering Rules

1. **Zero external Python dependencies**: Python >= 3.10 standard library only (`pyproject.toml` has `dependencies = []`).
2. **Never mutate user project files during play**: keep all runtime state in isolated `user://` and temp `work_dir()`. Only `create_project`, `build`, `export`, `save_scenario`, `screenshot(save_as=...)`, and `init` write to a project.
3. **Zero GDScript warnings**: `host.gd` and `workshop.gd` compile directly with the project's warning settings (zero warnings strictly enforced by `tests/demo_project/`); keep all other bridge scripts strongly typed and warning-clean as well.
4. **Version sync**: keep `__version__` in `src/godot_lockstep_mcp/__init__.py` and `version` in `pyproject.toml` identical.
5. **Compact MCP outputs**: prefer concise plain lines over nested JSON in tool responses (`_to_text` in `tools.py`) to minimize agent token cost.
6. **Formatting**: GDScript uses **tabs**; Python uses **4 spaces** and `from __future__ import annotations`.

## Token-Saving Workflow

- Use the file map above to read only target files; batch independent reads and edits in parallel.
- Run fast offline tests first (all three together take <0.5 s):
  ```bash
  python3 tests/test_server.py && python3 tests/test_commands.py && python3 tests/test_workshop.py
  ```
- Run live Godot checks when changing bridge `.gd` files, `session.py`, or `workshop.py`:
  ```bash
  python3 tests/live_check.py && python3 tests/make_check.py
  ```

## Checklist: Adding a Tool or Bridge Command

1. Add schema + handler in `src/godot_lockstep_mcp/tools.py` (`TOOLS` and `_HANDLERS`).
2. Add bridge handler in `src/godot_lockstep_mcp/bridge/bridge_commands.gd` (and helper module if needed, zero warnings).
3. Update `src/godot_lockstep_mcp/scenario.py` (`Recorder.note`, `START_KEYS`, `describe`, `Runner._play`) if the tool is stateful or replayable.
4. Add offline unit test in `tests/test_server.py`, `tests/test_commands.py`, or `tests/test_workshop.py` (and live check if it touches Godot).
