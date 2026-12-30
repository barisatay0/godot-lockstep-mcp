"""The tools an agent sees: descriptions, schemas and the way each one maps to the bridge."""
from __future__ import annotations

import base64
import json
import math
import re
from pathlib import Path
from typing import Any, Callable

from .project import MODES, GameError
from .scenario import CLICK_SECONDS
from .session import GameSession
from .workshop import PLATFORMS, RENDERERS, Docs, create_project, export

MAX_ACT_SECONDS = 600.0
TAP_SECONDS = 0.1
WITHIN_SECONDS = 1.0
INLINE_SHOT_WIDTH = 960
INSTRUCTIONS = (
    "Makes, plays and inspects Godot games. In stepped mode (default) the game is frozen between calls: time "
    "passes only in act, click, eval (while it awaits, or with frames) and perf. Typical loop: start, act with "
    "'until', read the returned state, stop. Do a whole sequence in one act call (clicks, typing, waiting, driving) "
    "and pass screenshot: true when the look matters, instead of separate calls. A game that talks to a server "
    "loses it while frozen: start it in online mode, where time runs on between calls. Answers list the errors and "
    "warnings Godot raised since the previous one under 'errors'. Saves and settings live in a separate test "
    "profile, never the player's own. To keep what you played as a test: start with fresh_profile, state what must be "
    "true with check, then save_scenario. "
    "To make a game: create_project; write scripts as files and scenes with build; look an API up with docs instead of "
    "guessing; run check_project after every change; then play it. Get one small loop playable from start to end first, "
    "with menu, goal, failure and restart, and grow it from there. Judge it as a player would: look at pictures, at film for "
    "movement and at 'sounds' in act answers. A picture shows the last drawn frame, one tick behind the state. Save a scenario for each thing that works, so later changes cannot break it "
    "unnoticed. Finish with export."
)


def _schema(properties: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


_TEXT, _BOOL, _NUMBER, _INT = {"type": "string"}, {"type": "boolean"}, {"type": "number"}, {"type": "integer"}
_SHOT = {"screenshot": _BOOL | {"description": "Also return the picture afterwards."}}
_BUTTONS = ("left", "right", "middle")


def _numbers(count: int, description: str) -> dict[str, Any]:
    return {"type": "array", "items": _NUMBER, "minItems": count, "maxItems": count, "description": description}


def _tool(name: str, description: str, schema: dict[str, Any], *,
          read_only: bool = False, destructive: bool = False, idempotent: bool = False) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": schema,
        "annotations": {
            "readOnlyHint": read_only,
            "destructiveHint": False if read_only else destructive,
            "idempotentHint": True if read_only else idempotent,
            "openWorldHint": False,
        },
    }


TOOLS: list[dict[str, Any]] = [
    _tool("start", "Start the game (stops a running one) and wait until the scene is open. Returns the game state.", _schema({
        "scene": _TEXT | {"description": "A res:// scene or a short name from godot_lockstep.json. "
                                         "Default: the project's main scene."},
        "mode": {"enum": list(MODES), "description": "stepped: frozen between calls, one physics tick per frame. "
                                                     "online: runs on in real time, for games connected to a server. "
                                                     "realtime: the same, but a person can play along. "
                                                     "Default: the project's, else stepped."},
        "renderer": {"enum": list(RENDERERS), "description": "Default: the project's."},
        "width": _INT, "height": _INT,
        "speed": _NUMBER | {"description": "Stepped: game seconds per real second, 0 = as fast as possible. Default 2. "
                                           "High speeds can outrun background loading."},
        "seed": _INT | {"description": "Fixed RNG seed for repeatable runs."},
        "fresh_profile": _BOOL | {"description": "Delete the test profile first (no save, default settings)."},
        "reimport": _BOOL | {"description": "Run --import first: after a new class_name, asset or shader."},
        "game_args": {"type": "array", "items": _TEXT,
                      "description": "Arguments for the game itself (after '--')."},
    } | _SHOT)),
    _tool("stop", "Close the game.", _schema({}), idempotent=True),
    _tool("state", "Short game state: scene, camera and player, or whatever the project's probe reports.",
          _schema({}), read_only=True),
    _tool("act", "Play: a list of steps, done one after the other. A step can click, hover, drag, scroll, type, hold inputs, "
                 "turn the view and wait. Inputs are released at the end. Returns the state afterwards, and 'problem' if a step "
                 "could not be done (the steps after it are skipped). E.g. [{\"click\": \"Play\"}, {\"click\": \"Name\", "
                 "\"text\": \"Ada\\n\"}, {\"until\": \"scene.is_ready\", \"seconds\": 20}, {\"hold\": {\"jump\": 1}}].", _schema({
        "steps": {"type": "array", "minItems": 1, "items": _schema({
            "click": _TEXT | {"description": "Click this control first: its id from ui (#7), text, name or node path."},
            "click_at": _numbers(2, "Click this [x, y] canvas position first."),
            "hover": _TEXT | {"description": "Move mouse over this control (id, text, name or path) without clicking."},
            "hover_at": _numbers(2, "Move mouse to this [x, y] canvas position without clicking."),
            "button": {"enum": list(_BUTTONS), "description": "Mouse button for click/click_at/drag. Default left."},
            "double": _BOOL | {"description": "Double-click instead of a single click."},
            "drag_from": _numbers(2, "Start [x, y] canvas position of a mouse drag."),
            "drag_to": _numbers(2, "End [x, y] canvas position of a mouse drag over the step's seconds."),
            "scroll": _NUMBER | {"description": "Mouse wheel steps at the target/hovered position (+ up, - down)."},
            "within": _NUMBER | {"description": f"Game seconds to wait for the control to appear. Default {WITHIN_SECONDS:g}."},
            "text": _TEXT | {"description": "Type into the clicked or focused field, replacing its text. \\n presses Enter."},
            "hold": {"type": "object", "additionalProperties": _NUMBER,
                     "description": "Input to strength 0..1: input map actions, keys (with optional modifiers), mouse buttons "
                                    "or gamepad, e.g. {\"jump\": 1, \"key:W\": 1, \"key:Ctrl+S\": 1, \"mouse:left\": 1, "
                                    "\"joy:0\": 1, \"axis:0+\": 0.5}. An unknown action is answered with the list."},
            "look": _numbers(2, "Mouse look during the step, [right, down] in pixels, or in the unit of the project's probe "
                                "if it implements look."),
            "seconds": _NUMBER | {"description": f"Game seconds. Default {TAP_SECONDS:g} (a tap), after a click {CLICK_SECONDS:g}."},
            "until": _TEXT | {"description": "End the step when this GDScript expression is true; a problem if it is not "
                                             "within 'seconds'."},
        })},
        "until": _TEXT | {"description": "GDScript expression checked every frame; ends the whole call when true. Sees tree, "
                                         "root, scene, autoloads. E.g. 'scene.get_node(\"Player\").is_on_floor()'."},
        "track": _TEXT | {"description": "GDScript expression sampled over time (at most 60 values)."},
        "keep_holding": _BOOL | {"description": "Leave the last inputs pressed for the next call."},
        "film": _INT | {"minimum": 2, "maximum": 12, "description": "Return about so many pictures of the whole call in one "
                                                                    "image, to judge movement and animation."},
    } | _SHOT, ("steps",))),
    _tool("screenshot", "The current frame as an image. Costs no game time.", _schema({
        "max_width": _INT | {"description": "Default 1280."},
        "region": _numbers(4, "[x, y, width, height] in canvas units (as in ui), for a close-up."),
        "save_as": _TEXT | {"description": "Also keep it at this new project-relative .png or .jpg path."},
    }), read_only=True),
    _tool("ui", "Visible controls, one per line: id, type, text, (what a field asks for), [x,y width x height] in canvas "
                "units, special state. Includes those inside SubViewports.", _schema({
        "interactive_only": _BOOL, "filter": _TEXT | {"description": "Part of the text or node name."},
        "paths": _BOOL | {"description": "Add the node paths."},
    }), read_only=True),
    _tool("click", "Click or hover one control or canvas position, scrolling to it if needed. Can type text afterwards. "
                   "For more than one click use act.", _schema({
        "target": _TEXT | {"description": "Id from ui (#7), text, name or node path."}, "x": _NUMBER, "y": _NUMBER,
        "button": {"enum": list(_BUTTONS), "description": "Mouse button. Default left."},
        "double": _BOOL | {"description": "Double-click instead of a single click."},
        "hover": _BOOL | {"description": "Move the mouse there without clicking (for tooltips and hover states)."},
        "text": _TEXT | {"description": "Replaces the text of the field. \\n presses Enter."},
        "within": _NUMBER | {"description": f"Game seconds to wait for the control to appear. Default {WITHIN_SECONDS:g}."},
        "wait_seconds": _NUMBER | {"description": f"Game time to let pass afterwards. Default {CLICK_SECONDS:g}."},
    } | _SHOT)),
    _tool("eval", "Run GDScript in the live game. Sees tree, root, scene, every autoload and class_name; await works.", _schema({
        "code": _TEXT | {"description": "Statements; use return for a value. Becomes part of a saved scenario."},
        "expression": _TEXT | {"description": "Instead of code: a single expression, for reading."},
        "frames": _INT | {"description": "Game frames to let pass afterwards, e.g. 1 before a screenshot. Default 0."},
    } | _SHOT), destructive=True),
    _tool("check", "Is this true? A check that passes becomes part of a saved scenario.", _schema({
        "expression": _TEXT | {"description": "GDScript expression, e.g. 'scene.coins == 3'."},
        "show": _TEXT | {"description": "Expression whose value helps when it is false, e.g. 'scene.coins'."},
        "name": _TEXT | {"description": "What it means, for the person who reads the test."},
    }, ("expression",)), read_only=True),
    _tool("save_scenario", "Save everything since start as lockstep/<name>.json: a test that 'godot-lockstep-mcp run' "
                           "repeats without an agent.", _schema({
        "name": _TEXT, "about": _TEXT | {"description": "One sentence on what it tests."}, "overwrite": _BOOL}, ("name",)),
        destructive=True),
    _tool("tree", "The live scene tree, or the nodes whose name or type contains a filter.", _schema({
        "path": _TEXT | {"description": "Start node, default /root."}, "depth": _INT | {"description": "Default 3."},
        "filter": _TEXT, "properties": _BOOL | {"description": "Add the script variables of the start node."},
    }), read_only=True),
    _tool("perf", "Times of real frames, without VSync and the game's own frame limit: whole frame, main thread (scripts and "
                  "physics), rendering, GPU. Also draw calls and memory. Says so when something else limits the frame rate.",
          _schema({"frames": _INT | {"description": "Default 300."}})),
    _tool("create_project", "Start a new, empty Godot project.", _schema({
        "name": _TEXT | {"description": "The game's title."},
        "folder": _TEXT | {"description": "Below the folder the server runs in. Default: that folder itself."},
        "renderer": {"enum": list(RENDERERS), "description": "Default gl_compatibility, which runs everywhere, also in a browser. "
                                                             "forward_plus for demanding 3D."},
        "width": _INT, "height": _INT}, ("name",)), destructive=True),
    _tool("docs", "The API of the installed Godot version: a class (Timer), a member (Timer.start, or part of a name: "
                  "CharacterBody3D.floor) or words to search for.", _schema({"query": _TEXT}, ("query",)), read_only=True),
    _tool("check_project", "Load every script, scene, resource and shader without starting the game, and list what is wrong.",
          _schema({}), read_only=True),
    _tool("build", "Run GDScript in the project without a window, to make scenes, resources and settings. Besides Godot's API: "
                   "save_scene(node, path) saves a node with all its children (and frees detached nodes), "
                   "open_scene(path) opens one to change and save again, instance(path) gives one to put into another scene, "
                   "save(resource, path), set_setting(name, value), set_main_scene(path), "
                   "add_input(action, [\"Space\", \"mouse:left\", \"joy:0\", \"axis:0+\"]), remove_input(action), "
                   "add_autoload(name, path), remove_autoload(name).", _schema({
        "code": _TEXT | {"description": "Statements; await works."}}, ("code",)), destructive=True),
    _tool("export", "Build the game for players into build/<platform>. Needs Godot's export templates.", _schema({
        "platform": {"enum": list(PLATFORMS), "description": "Default: this computer's."},
        "debug": _BOOL}), destructive=True),
    _tool("logs", "Raw Godot output, also after a crash.", _schema({
        "lines": _INT | {"description": "Default 50."}, "filter": _TEXT}), read_only=True),
]

Answer = dict[str, Any]
"""{result, errors?, note?, record?, image?}: result, errors and note go to the agent, record to the scenario recorder."""


def _number(value: Any, name: str, *, minimum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise GameError(f"{name} must be a finite number")
    if minimum is not None and value < minimum:
        raise GameError(f"{name} must be >= {minimum:g}")
    return float(value)


def _int(value: Any, name: str, *, minimum: int | None = None, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise GameError(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise GameError(f"{name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise GameError(f"{name} must be <= {maximum}")
    return value


def _bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise GameError(f"{name} must be a boolean")
    return value


def _pair(value: Any, name: str) -> list[int | float]:
    if not isinstance(value, list) or len(value) != 2:
        raise GameError(f"{name} must be a list of 2 numbers")
    _number(value[0], f"{name}[0]")
    _number(value[1], f"{name}[1]")
    return value


def _region(value: Any) -> list[int | float]:
    if not isinstance(value, list) or len(value) != 4:
        raise GameError("region must be [x, y, width, height]")
    for index, item in enumerate(value):
        _number(item, f"region[{index}]")
    if value[2] <= 0 or value[3] <= 0:
        raise GameError("region width and height must be > 0")
    return value


def _button(value: Any, name: str = "button") -> str:
    if not isinstance(value, str) or value not in _BUTTONS:
        raise GameError(f"{name} must be one of: {', '.join(_BUTTONS)}")
    return value


def _frames(session: GameSession, seconds: Any, default: float, name: str = "seconds") -> int:
    value = default if seconds is None else _number(seconds, name, minimum=0.0)
    return max(1, round(value * session.fps))


def to_script_body(code: str) -> str:
    """The agent's code as a function body: dedented and indented by tabs, which GDScript insists on."""
    raw_lines = code.strip("\r\n").splitlines()
    while raw_lines and not raw_lines[0].strip(" \t"):
        raw_lines.pop(0)
    while raw_lines and not raw_lines[-1].strip(" \t"):
        raw_lines.pop()
    parsed: list[tuple[int, int, str]] = []
    for line in raw_lines:
        body = line.lstrip(" \t")
        lead = line[:len(line) - len(body)]
        parsed.append((lead.count("\t"), lead.count(" "), body))
    non_empty = [(tabs, spaces) for tabs, spaces, body in parsed if body]
    if not non_empty:
        return ""
    if all(tabs == 0 for tabs, _ in non_empty):
        base_spaces = min(spaces for _, spaces in non_empty)
        diffs = [spaces - base_spaces for _, spaces in non_empty if spaces > base_spaces]
        unit = math.gcd(*diffs) if diffs else 4
        return "\n".join("\t" * (1 + (spaces - base_spaces) // unit) + body if body else ""
                         for _, spaces, body in parsed)
    nonzero_spaces = [spaces for _, spaces in non_empty if spaces > 0]
    unit = math.gcd(*nonzero_spaces) if nonzero_spaces else 4
    base_level = min(tabs + spaces // unit for tabs, spaces in non_empty)
    return "\n".join("\t" * (1 + (tabs + spaces // unit) - base_level) + body if body else ""
                     for tabs, spaces, body in parsed)


def _start(session: GameSession, a: dict[str, Any]) -> Answer:
    width = _int(a.get("width", 1280), "width", minimum=1)
    height = _int(a.get("height", 720), "height", minimum=1)
    speed = _number(a.get("speed", 2.0), "speed", minimum=0.0)
    mode = a.get("mode", "")
    if "mode" in a and (not isinstance(mode, str) or mode not in MODES):
        raise GameError(f"mode must be one of: {', '.join(MODES)}")
    renderer = a.get("renderer", "")
    if "renderer" in a and (not isinstance(renderer, str) or renderer not in RENDERERS):
        raise GameError(f"renderer must be one of: {', '.join(RENDERERS)}")
    seed = _int(a["seed"], "seed") if "seed" in a else None
    game_args = a.get("game_args")
    if game_args is not None and (not isinstance(game_args, list) or not all(isinstance(item, str) for item in game_args)):
        raise GameError("game_args must be a list of strings")
    scene = a.get("scene", "")
    if not isinstance(scene, str):
        raise GameError("scene must be a string")
    size = (width, height)
    was_new = session.start(scene, mode=mode, renderer=renderer, size=size,
                            fresh=bool(a.get("fresh_profile")), reimport=bool(a.get("reimport")),
                            game_args=game_args, seed=seed)
    try:
        answer = session.request("ready", {"speed": speed, "window": size}, timeout=180.0)
    except GameError:
        session.stop()
        raise
    session.speed = speed
    if was_new:
        answer["note"] = "Godot had never imported this project, so that was done first"
    elif any(re.search(r"Could not find (base class|type)|not declared in the current scope", str(error.get("message")))
             for error in answer.get("errors", [])):
        answer["note"] = "Godot may not know a new class_name yet; start again with reimport: true"
    return answer


def _stop(session: GameSession, _: dict[str, Any]) -> Answer:
    was_running = session.is_running
    session.stop()
    return {"result": "stopped" if was_running else "was not running"}


def _act(session: GameSession, a: dict[str, Any]) -> Answer:
    raw_steps = a["steps"]
    if not isinstance(raw_steps, list) or not raw_steps:
        raise GameError("steps must be a non-empty list")
    known = next(tool for tool in TOOLS if tool["name"] == "act")["inputSchema"]["properties"]["steps"]["items"]["properties"]
    steps, seconds = [], 0.0
    for number, step in enumerate(raw_steps, 1):
        if not isinstance(step, dict) or set(step) - set(known):
            raise GameError(f"step {number} must be an object with some of: {', '.join(known)}")
        if ("drag_from" in step) != ("drag_to" in step):
            raise GameError(f"step {number}: drag_from and drag_to must be given together")
        for key in ("click", "hover", "text", "until"):
            if key in step and not isinstance(step[key], str):
                raise GameError(f"step {number} {key} must be a string")
        for key in ("look", "click_at", "hover_at", "drag_from", "drag_to"):
            if key in step:
                _pair(step[key], f"step {number} {key}")
        if "button" in step:
            _button(step["button"], f"step {number} button")
        if "double" in step:
            _bool(step["double"], f"step {number} double")
        if "scroll" in step:
            _number(step["scroll"], f"step {number} scroll")
        if "hold" in step:
            hold = step["hold"]
            if not isinstance(hold, dict):
                raise GameError(f"step {number} hold must be an object")
            for action, strength in hold.items():
                if not isinstance(action, str):
                    raise GameError(f"step {number} hold keys must be strings")
                _number(strength, f"step {number} hold[{action!r}]")
        is_click = any(key in step for key in ("click", "click_at", "hover", "hover_at"))
        sent = {key: step[key] for key in ("click", "click_at", "hover", "hover_at", "button", "double",
                                           "drag_from", "drag_to", "scroll", "text", "hold", "look", "until") if key in step}
        sent["frames"] = _frames(session, step.get("seconds"), CLICK_SECONDS if is_click else TAP_SECONDS,
                                 f"step {number} seconds")
        if is_click:
            sent["within_frames"] = _frames(session, step.get("within"), WITHIN_SECONDS, f"step {number} within")
        seconds += (sent["frames"] + sent.get("within_frames", 0)) / session.fps
        steps.append(sent)
    if seconds > MAX_ACT_SECONDS:
        raise GameError(f"{seconds:.0f} s is too long for one call (at most {MAX_ACT_SECONDS:.0f} s)")
    params: dict[str, Any] = {key: a[key] for key in ("until", "track", "keep_holding") if key in a}
    if "film" in a:
        params["film"] = _int(a["film"], "film", minimum=2, maximum=12)
    real_seconds = seconds / session.speed if 0 < session.speed < 1.0 else seconds
    timeout = 60.0 + real_seconds * 4.0
    path = session.new_shot_path(".jpg") if "film" in a else None
    if path is not None:
        params["film_path"] = path.as_posix()
    try:
        answer = session.request("act", params | {"steps": steps}, timeout=timeout)
        if path is not None and path.is_file():
            answer["image"] = path.read_bytes()
    finally:
        if path is not None:
            path.unlink(missing_ok=True)
    return answer


def _create_project(session: GameSession, a: dict[str, Any]) -> Answer:
    base = session.start_folder
    folder = (base / a.get("folder", "")).resolve()
    if not folder.is_relative_to(base.resolve()):
        raise GameError(f"folder must be inside {base}")
    renderer = a.get("renderer", "gl_compatibility")
    if not isinstance(renderer, str) or renderer not in RENDERERS:
        raise GameError(f"renderer must be one of: {', '.join(RENDERERS)}")
    size = (_int(a.get("width", 1280), "width", minimum=1), _int(a.get("height", 720), "height", minimum=1))
    made = create_project(folder, a["name"], renderer, size)
    session.move_to(folder)
    return {"result": {"project": str(folder), "files": made}}


_docs = Docs()


def _check_project(session: GameSession, _: dict[str, Any]) -> Answer:
    answer = session.job("check")
    for error in answer.get("errors", []):
        error.pop("stack", None)  # Only shows how the check itself got there.
    return answer


def _build(session: GameSession, a: dict[str, Any]) -> Answer:
    return session.job("build", body=to_script_body(a["code"]))


def _screenshot(session: GameSession, a: dict[str, Any]) -> Answer:
    params: dict[str, Any] = {}
    if "max_width" in a:
        params["max_width"] = _int(a["max_width"], "max_width", minimum=1)
    if "region" in a:
        params["region"] = _region(a["region"])
    keep = _keep_path(session.project.root, a["save_as"]) if a.get("save_as") else None
    if keep is not None:
        if not session.is_running:
            hint = "\nLast output:\n" + session.tail(20) if session.log else ""
            raise GameError("the game is not running; use start first" + hint)
        keep.parent.mkdir(parents=True, exist_ok=True)
        params["save_as"] = keep.as_posix()
    path = session.new_shot_path(".jpg")
    try:
        answer = session.request("screenshot", params | {"path": path.as_posix()})
        answer["image"] = path.read_bytes()
    finally:
        path.unlink(missing_ok=True)
    if keep is not None:
        answer["result"].setdefault("saved_as", str(keep))
    answer["result"].pop("path", None)
    return answer


def _keep_path(root: Path, name: str) -> Path:
    if not isinstance(name, str):
        raise GameError("save_as must be a .png or .jpg path inside the project")
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or path.suffix.lower() not in (".png", ".jpg"):
        raise GameError("save_as must be a .png or .jpg path inside the project")
    if path.exists():
        raise GameError(f"{name} exists already and is not overwritten")
    return path


def _click(session: GameSession, a: dict[str, Any]) -> Answer:
    if "x" in a:
        _number(a["x"], "x")
    if "y" in a:
        _number(a["y"], "y")
    if "target" not in a and not ("x" in a and "y" in a):
        raise GameError("click needs a target, or x and y")
    params: dict[str, Any] = {"click": a["target"]} if "target" in a else {"click_at": [a["x"], a["y"]]}
    if "text" in a:
        params["text"] = a["text"]
    if "button" in a:
        params["button"] = _button(a["button"])
    if "double" in a:
        params["double"] = _bool(a["double"], "double")
    if "hover" in a:
        params["hover"] = _bool(a["hover"], "hover")
    return session.request("click", params | {
        "frames": _frames(session, a.get("wait_seconds"), CLICK_SECONDS, "wait_seconds"),
        "within_frames": _frames(session, a.get("within"), WITHIN_SECONDS, "within"),
    })


def _eval(session: GameSession, a: dict[str, Any]) -> Answer:
    if bool(a.get("code")) == bool(a.get("expression")):
        raise GameError("eval needs either code or expression")
    body = to_script_body(a["code"]) if a.get("code") else f"\treturn ({a['expression']})"
    frames = _int(a["frames"], "frames", minimum=0) if "frames" in a else (2 if a.get("screenshot") else 0)
    # What the code changed is on screen only after the next frame.
    return session.request("eval", {"body": body, "frames": frames})


def _perf(session: GameSession, a: dict[str, Any]) -> Answer:
    params = {"frames": _int(a["frames"], "frames", minimum=1, maximum=10000)} if "frames" in a else {}
    return session.request("perf", params)


def _check(session: GameSession, a: dict[str, Any]) -> Answer:
    return session.request("check", {key: a[key] for key in ("expression", "show") if key in a})


def _save_scenario(session: GameSession, a: dict[str, Any]) -> Answer:
    return {"result": session.recorder.save(session.project.root, a["name"], a.get("about", ""), bool(a.get("overwrite")))}


def _logs(session: GameSession, a: dict[str, Any]) -> Answer:
    needle = str(a.get("filter", "")).lower()
    count = _int(a["lines"], "lines", minimum=1) if "lines" in a else 50
    lines = [re.sub(r"\x1b\[[0-9;]*m", "", line) for line in list(session.log)]
    return {"result": "\n".join([line for line in lines if needle in line.lower()][-count:]) or "(empty)"}


def _export(session: GameSession, a: dict[str, Any]) -> Answer:
    platform = a.get("platform", "")
    if "platform" in a and (not isinstance(platform, str) or (platform and platform not in PLATFORMS)):
        raise GameError(f"platform must be one of: {', '.join(PLATFORMS)}")
    debug = _bool(a["debug"], "debug") if "debug" in a else False
    return export(session.open_project().root, platform, debug)


def _plain(method: str) -> Callable[[GameSession, dict[str, Any]], Answer]:
    return lambda session, a: session.request(method, a)


_HANDLERS: dict[str, Callable[[GameSession, dict[str, Any]], Answer]] = {
    "start": _start, "stop": _stop, "act": _act, "screenshot": _screenshot, "click": _click, "eval": _eval, "check": _check,
    "save_scenario": _save_scenario, "logs": _logs, "state": _plain("state"), "ui": _plain("ui"), "tree": _plain("tree"),
    "perf": _perf, "create_project": _create_project, "check_project": _check_project, "build": _build,
    "docs": lambda _, a: {"result": _docs.look_up(a["query"])},
    "export": _export,
}


def run_tool(session: GameSession, name: str, arguments: dict[str, Any]) -> Answer:
    schema = next(tool["inputSchema"] for tool in TOOLS if tool["name"] == name)
    unknown = set(arguments) - set(schema["properties"])
    missing = set(schema["required"]) - set(arguments)
    if unknown or missing:
        raise GameError(f"{name}: unknown {sorted(unknown)}, missing {sorted(missing)}; "
                        f"known arguments: {', '.join(schema['properties']) or 'none'}")
    return _HANDLERS[name](session, arguments)


def call_tool(session: GameSession, name: str, arguments: dict[str, Any]) -> list[dict[str, Any]]:
    """Runs a tool for the agent and records it. Returns MCP content."""
    try:
        answer = run_tool(session, name, arguments)
    except GameError as error:
        session.recorder.note_time(int(error.record.get("frames", 0)), session.fps)
        raise
    session.recorder.note(name, arguments, answer, session.fps, session.mode)
    images: list[bytes] = []
    if "image" in answer:
        images.append(answer["image"])
    if arguments.get("screenshot") is True:
        images.append(_screenshot(session, {"max_width": INLINE_SHOT_WIDTH})["image"])
    content: list[dict[str, Any]] = [
        {"type": "image", "data": base64.b64encode(img).decode("ascii"), "mimeType": "image/jpeg"}
        for img in images
    ]
    content.append({"type": "text", "text": _to_text(answer)})
    return content


def _to_text(answer: Answer) -> str:
    """Compact text: lists of lines stay lines, which costs an agent far less than JSON."""
    result = answer.get("result")
    extra = {key: answer[key] for key in ("errors", "note") if answer.get(key)}
    if isinstance(result, str):
        return "\n".join([result, *([_json(extra)] if extra else [])])
    if isinstance(result, dict) and ("controls" in result or "tree" in result):
        rest = {key: value for key, value in result.items() if key not in ("controls", "tree")} | extra
        body = result["tree"] if "tree" in result else "\n".join(result["controls"]) or "nothing visible matches"
        return "\n".join([body, *([_json(rest)] if rest else [])])
    return _json({"result": result} | extra)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)
