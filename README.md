# godot-lockstep-mcp

[![tests](https://github.com/barisatay0/godot-lockstep-mcp/actions/workflows/tests.yml/badge.svg)](https://github.com/barisatay0/godot-lockstep-mcp/actions/workflows/tests.yml)

An [MCP](https://modelcontextprotocol.io/) server that lets an AI agent make, play, inspect and measure Godot games. **The game stands still while the agent thinks.**

![An agent types a name, drives a car into a parking bay, checks the result and saves it as a test](docs/demo.gif)

An agent needs seconds between two actions. In a game that keeps running, the car is in the wall by then. Here the
agent says "hold the throttle until the speed is above 30, for at most 10 seconds", the game advances exactly that
many frames, and freezes again.

- **Frozen between calls.** One frame is one physics tick, and time passes only when a tool asks for it.
- **From an empty folder to a build.** The agent creates the project, builds scenes in Godot itself, looks up the API of
  your Godot version, checks every file and exports the game.
- **What was played becomes a test.** The agent saves it, and you or your build machine repeat it without an agent.
- **Online games too.** A server does not wait for a frozen player, so `online` mode lets time run on between calls.
- **Nothing in your game.** No addon and no autoload. Playing changes no file of yours; only `build` and `export` do.
- **Your saves are safe.** The game runs with its own `user://` folder. If that ever fails, the server stops the game.
- **Errors come with the answer.** Every reply lists the script errors and warnings raised since the last one, with
  file, line and backtrace.
- **No dependencies.** Python standard library and GDScript.

## Install

You need Godot 4.5 or later (standard or .NET build), Python 3.10 or later, and a display. Every change is tested by
playing a game on Linux, Windows and macOS.

With [uv](https://docs.astral.sh/uv/) and Git installed, run this in your project's folder:

```
uvx --from git+https://github.com/barisatay0/godot-lockstep-mcp godot-lockstep-mcp init
```

It adds the server to `.mcp.json` for Claude Code. For other clients add `--client cursor` or `--client vscode`. Then
restart the client and ask your agent to play the game.

`init` keeps everything else in that file. More options: `--mode online` for a game that needs a server, `--probe` for
an example [probe](#teach-it-your-game).

If something does not work, run the same command with `doctor` instead of `init`. It checks Python, Godot, the display
and your project; `doctor --play` also starts the game.

<details>
<summary>Without uv, or with another client</summary>

```
git clone https://github.com/barisatay0/godot-lockstep-mcp.git
```

Every MCP client that starts servers over stdio works. The entry looks like this:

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

</details>

Godot is looked up in `GODOT_PATH`, then as `godot` or `godot4` on the `PATH`, then in the usual places. On Windows,
use the `*_console.exe`: it passes the game's output on.

## Tools

| Tool | What it does |
|---|---|
| `start` | Starts the game and waits for a scene. Options: mode, renderer, window size, speed, empty test profile, re-import |
| `act` | Plays a list of steps: click, type, hold inputs, turn the view, wait for a condition. Can sample a value over time |
| `click` | Clicks one control by id, text, name or path. Waits for it, scrolls to it, and warns when something covers it |
| `state` | A short summary of the game |
| `screenshot` | The current frame, or a close-up of a region |
| `ui` | The visible controls, one short line each, including those in SubViewports |
| `check` | Whether an expression is true |
| `save_scenario` | Saves everything since `start` as a test |
| `eval` | Runs GDScript in the live game; `await` works |
| `tree` | The live scene tree, or the nodes that match a name or class |
| `perf` | Frame, main thread, rendering and GPU time, draw calls and memory over real frames, without VSync and the game's own frame limit |
| `logs` | Raw Godot output, also after a crash |
| `stop` | Closes the game |

And to make a game:

| Tool | What it does |
|---|---|
| `create_project` | Starts an empty project |
| `docs` | Looks up classes, methods, properties and signals of the installed Godot version |
| `check_project` | Loads every script, scene, resource and shader and lists what is broken, in well under a second for small projects |
| `build` | Runs GDScript in the project without a window, to make scenes, resources, input actions and settings |
| `export` | Builds the game for Windows, Linux, macOS or the web into `build/` |

One `act` call can start a game and drive off:

```json
{
  "steps": [
    { "click": "Your name", "text": "Ada" },
    { "click": "Start" },
    { "until": "scene.is_ready", "seconds": 20 },
    { "hold": { "throttle": 0.7 }, "look": [120, 0], "seconds": 3 }
  ],
  "track": "scene.car.speed",
  "screenshot": true
}
```

Inputs are input map actions (`jump`), keys (`key:W`) or mouse buttons (`mouse:left`). With `"screenshot": true` the
picture comes with the answer; `start`, `click` and `eval` can do that too.

An agent sees no movement in a single picture and hears nothing. `"film": 6` returns about six moments of the call side
by side, and the answer names the sounds that started.

## Make a game from nothing

```
uvx --from git+https://github.com/barisatay0/godot-lockstep-mcp godot-lockstep-mcp new my-game --name "My Game"
```

Open that folder in your client and describe the game. The agent writes scripts as files and makes scenes with `build`:

```gdscript
var player = CharacterBody2D.new()
player.set_script(load("res://player.gd"))
save_scene(player, "res://player.tscn")
add_input("jump", ["Space", "joy:0"])
```

[Firefly Dusk](examples/firefly) was made this way, sounds included: a small game with a menu, three nights, winning,
losing and a saved record. Two scenarios win and lose it again after every change to this repository.

`export` needs Godot's export templates (in the editor: Editor > Manage Export Templates). It uses the project's own
preset for a platform, or adds a simple one to `export_presets.cfg`. Signing, store pages and phones are up to you.

## Tests without an agent

Ask your agent: "Play through the first level with a fresh profile, check that the door opens, and save it as a
scenario." It ends up in `lockstep/<name>.json`, a short file to read, edit and commit. Then repeat it:

```
godot-lockstep-mcp run                       # all scenarios of the project
godot-lockstep-mcp run lockstep/door.json --speed 0
```

(With uv, put `uvx --from git+https://github.com/barisatay0/godot-lockstep-mcp` in front.)

Every scenario starts with an empty profile of its own. It fails if a check is false, a step cannot be done, or the game
raises an error that is not listed under `allow_errors` in the file. A failure leaves a picture and the game's log, and
the exit code is 1.

In `stepped` mode the same inputs arrive in the same physics ticks every time, so a replay is exact as far as the game
itself is: random numbers need a fixed seed. In the other modes prefer `until` to fixed times. Text typed into password
fields is not saved; the file refers to an environment variable instead.

On a Linux build machine without a display, put `xvfb-run -a` in front. This repository
[does that](.github/workflows/tests.yml) with [its example game](examples/parking).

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
  "probe": "res://tools/lockstep_probe.gd"
}
```

`mode` is what `start` uses unless told otherwise. `scenes` are short names for `start`. The `probe` is a script that
describes your game to the agent: what `state` reports, how the view turns, how scenes are opened. `init --probe` adds
[this example](src/godot_lockstep_mcp/templates/probe.gd) for you to change. Without one, `state` reports the scene, the
camera and the first node in the group `player`.

## How it works

The server starts Godot with your project and a small host scene from its own folder. The host adds a bridge node to
the scene tree and opens the scene you asked for. The bridge connects back to the server on `127.0.0.1` with a
one-time token; the game itself opens no port.

Godot runs with `--fixed-fps` set to your physics rate, and the bridge holds the main thread at the start of a frame
until a command needs frames. When the server goes away, the game closes.

A project that Godot has never imported, such as a fresh clone, is imported first, and so are assets and class names
that changed since. As in the editor, that creates the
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

`eval` and `build` run any GDScript the agent sends, with the rights of your user account. Use it with agents and projects you
trust, as you would a terminal.

## Development

```
python tests/test_server.py      # protocol and server, without Godot
python tests/test_commands.py    # scenarios, init, doctor and run, without Godot
python tests/test_workshop.py    # making, docs and export, without Godot
python tests/make_check.py       # makes a tiny game from an empty folder and plays it, about 20 s
python tests/live_check.py       # plays tests/demo_project in a real window, about 30 s
```

The demo project treats every GDScript warning as an error, runs physics at 120 Hz and applies its own window size and
frame limit, to catch assumptions about the user's project. The live check plays a copy that was never imported.

## License

[MIT](LICENSE)
