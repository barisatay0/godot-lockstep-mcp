# Changelog

## 0.4.0 - 2026-12-27

An agent can now make a game from an empty folder to an exported build.

### Added

- `create_project` starts an empty project; the command `new` does the same and connects it to your client.
- `docs` looks classes, methods, properties and signals up in the installed Godot version.
- `check_project` finds broken scripts, scenes, resources and shaders without starting the game.
- `build` runs GDScript in the project to make scenes, resources, input actions and settings, so that nobody has to
  write `.tscn` files by hand.
- `act` with `film` returns several moments in one picture, to judge movement.
- `act` tells which sounds started and how loud it got.
- `export` builds the game for Windows, Linux, macOS and the web.
- The example game `examples/firefly`, made with these tools.

### Changed

- New or changed assets and class names are imported before the game starts.
- A single project one folder below the start is found.

### Fixed

- While the agent turned the view, the person's own mouse movements turned it as well.

## 0.3.0 - 2026-12-26

### Added

- `init` connects a project to Claude Code, Cursor or VS Code, `doctor` says what is missing. Both, and the server
  itself, run through `uvx` without a clone.
- `save_scenario` keeps what the agent played as a test in `lockstep/`. The command `run` repeats it without an agent,
  on your computer or on a build machine.
- `check` states what must be true; it becomes part of the scenario.
- `act` steps can also click, type and wait for a condition, so a whole sequence takes one call.
- `screenshot: true` on `start`, `act`, `click` and `eval` returns the picture together with the answer.
- Clicks wait for a control to appear and scroll to it.
- `perf` reports the work of the main thread (`main_ms`).
- An example game in `examples/parking`.

### Changed

- `ui` answers with one short line per control, and gives each an id such as `#7` to click. The node paths come with
  `paths: true`.
- Typing into a field replaces its text.
- `perf` recognizes a frame rate that is limited from outside the game in every mode, and says when the system does not
  tell the GPU time.
- Godot is found in more places, and the newest version is taken.

### Fixed

- `start` always failed on macOS, because Godot keeps `user://` elsewhere there and the server guards your saves.
- A connection that the system loses on the way no longer keeps the game from starting.

## 0.2.0 - 2026-12-25

- Modes: `online` for games connected to a server, `realtime` for playing along.
- `godot_lockstep.json` can set the mode; short scene names and the probe are checked.
- A project that Godot has never imported is imported first.

## 0.1.0 - 2026-12-25

- First version.
