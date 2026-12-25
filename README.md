# godot-lockstep-mcp

An [MCP](https://modelcontextprotocol.io/) server that lets an AI agent play, inspect and measure your running
Godot game. **The game stands still while the agent thinks.**

An agent needs seconds between two actions. In a game that keeps running, the car is in the wall by then. Here the
agent says "hold the throttle until the speed is above 30, for at most 10 seconds", the game advances exactly that
many frames, and freezes again.

- **Frozen between calls.** One frame is one physics tick, and time passes only when a tool asks for it.
- **Online games too.** A server does not wait for a frozen player, so `online` mode lets time run on between calls.
- **Nothing in your project.** No addon, no autoload, no change to `project.godot`.
- **Your saves are safe.** The game runs with its own `user://` folder. If that ever fails, the server stops the game.
- **Errors come with the answer.** Every reply lists the script errors and warnings raised since the last one, with
  file, line and backtrace.
- **No dependencies.** Python standard library and GDScript.

## Requirements

- Godot 4.5 or later, with GDScript support (the .NET build has it too)
- Python 3.10 or later
- A display: screenshots and input need a window

Tested with Godot 4.7.2 on Windows 11. Linux and macOS are written for but not tested yet; reports are welcome.

## Install

```
git clone https://github.com/barisatay0/godot-lockstep-mcp.git
```

Then add the server to your MCP client. For Claude Code, put this into `.mcp.json` next to your
`project.godot`:

```json
{
  "mcpServers": {
    "godot-lockstep": {
      "command": "python",
      "args": ["-m", "godot_lockstep_mcp"],
      "env": { "PYTHONPATH": "/path/to/godot-lockstep-mcp/src" }
    }
  }
}
```

The project is found from the folder the client starts the server in. Otherwise pass `--project /path/to/project` or
set `GODOT_PROJECT`.

Godot is looked up in `GODOT_PATH`, then as `godot` or `godot4` on the `PATH`, then in the usual places. On Windows,
use the `*_console.exe`: it passes the game's output on.

## Tools

| Tool | What it does |
|---|---|
| `start` | Starts the game and waits for a scene. Options: mode, renderer, window size, speed, empty test profile, re-import |
| `act` | Holds inputs and turns the view for a stretch of game time. Can stop early on a condition (`until`) and sample a value over time (`track`) |
| `state` | A short summary of the game |
| `screenshot` | The current frame, or a close-up of a region |
| `ui` | The visible controls with text, path and position, including those in SubViewports |
| `click` | Clicks a control by text, name or path, and can type into it. Warns when something covers the control |
| `eval` | Runs GDScript in the live game; `await` works |
| `tree` | The live scene tree, or the nodes that match a name or class |
| `perf` | Frame time, GPU time, draw calls and memory over real frames, without VSync and the game's own frame limit |
| `logs` | Raw Godot output, also after a crash |
| `stop` | Closes the game |

An `act` call looks like this:

```json
{
  "steps": [
    { "seconds": 10, "hold": { "throttle": 0.7 } },
    { "seconds": 1, "hold": { "brake": 1 }, "look": [120, 0] }
  ],
  "until": "scene.get_node(\"Player\").is_on_wall()",
  "track": "scene.get_node(\"Player\").velocity.length()"
}
```

Inputs are input map actions (`jump`), keys (`key:W`) or mouse buttons (`mouse:left`).

## Modes

| `mode` | Between calls | For |
|---|---|---|
| `stepped` (default) | The game stands still | Everything that runs on one machine |
| `online` | The game runs on in real time | Games connected to a server, which would drop a frozen player |
| `realtime` | The game runs on in real time | Playing along yourself: the window takes your keyboard and mouse |

In the first two, the window leaves your keyboard and mouse alone. The server of an online game is yours to start.

## Teach it your game

This is optional. Put a `godot_lockstep.json` next to `project.godot`:

```json
{
  "mode": "stepped",
  "scenes": { "menu": "res://ui/menu.tscn", "level1": "res://levels/level_1.tscn" },
  "probe": "res://tools/probe.gd"
}
```

`mode` is what `start` uses unless told otherwise. `scenes` are short names for `start`. The `probe` is a script that describes your game to the agent: what `state`
reports, how the view turns, how scenes are opened. See [examples/probe.gd](examples/probe.gd). Without one, `state`
reports the scene, the camera and the first node in the group `player`.

## How it works

The server starts Godot with your project and a small host scene from its own folder. The host adds a bridge node to
the scene tree and opens the scene you asked for. The bridge connects back to the server on `127.0.0.1` with a
one-time token; the game itself opens no port.

Godot runs with `--fixed-fps` set to your physics rate, and the bridge holds the main thread at the start of a frame
until a command needs frames. When the server goes away, the game closes.

A project that Godot has never imported, such as a fresh clone, is imported first. As in the editor, that creates the
`.godot` folder and any missing `.import` and `.uid` files.

## Limits

- Code that uses the real clock (`Time.get_ticks_msec()`), audio and threads does not freeze.
- The same inputs give the same frames, but random numbers are only repeatable if your game seeds them.
- Mouse look needs a captured mouse in most games. The bridge captures it only during steps with `look`; a `look`
  method in your probe avoids that altogether.
- A game that grabs the mouse again in every frame (some do while an aim key is held) keeps it for that long.
- In `online` and `realtime` mode the same inputs do not give the same frames.
- The window may take the focus for a moment when the game starts.
- `perf` finds problems. It is not a benchmark of an exported build.

## Security

`eval` runs any GDScript the agent sends, with the rights of your user account. Use it with agents and projects you
trust, as you would a terminal.

## Development

```
python tests/test_server.py    # protocol and server, without Godot
python tests/live_check.py     # plays tests/demo_project in a real window, about 20 s
```

The demo project treats every GDScript warning as an error, runs physics at 120 Hz and applies its own window size and
frame limit, to catch assumptions about the user's project. The live check plays a copy that was never imported.

## License

[MIT](LICENSE)
