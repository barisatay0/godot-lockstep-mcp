@AGENTS.md

## Claude Execution Notes

- Skip broad directory exploration: use the file map in `AGENTS.md` to jump directly to target files.
- Batch independent file reads, searches, and edits in parallel turns.
- Keep edits minimal and idiomatic to the surrounding module; never add third-party Python packages.
- Always run the fast offline suite before finishing:
  `python3 tests/test_server.py && python3 tests/test_commands.py && python3 tests/test_workshop.py`
- When modifying GDScript under `src/godot_lockstep_mcp/bridge/`, verify zero warnings with `python3 tests/live_check.py` (or note if Godot/display is unavailable).
