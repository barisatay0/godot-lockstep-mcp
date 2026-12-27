"""The tools an agent sees: descriptions, schemas and the way each one maps to the bridge."""
from __future__ import annotations

import base64
import json
import re
import textwrap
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


def _numbers(count: int, description: str) -> dict[str, Any]:
    return {"type": "array", "items": _NUMBER, "minItems": count, "maxItems": count, "description": description}


def _tool(name: str, description: str, schema: dict[str, Any], read_only: bool = False) -> dict[str, Any]:
    return {"name": name, "description": description, "inputSchema": schema, "annotations": {"readOnlyHint": read_only}}


TOOLS: list[dict[str, Any]] = [
    _tool("start", "Start the game (stops a running one) and wait until the scene is open. Returns the game state.", _schema({
        "scene": _TEXT | {"description": "A res:// scene or a short name from godot_lockstep.json. "
                                         "Default: the project's main scene."},
        "mode": {"enum": list(MODES), "description": "stepped: frozen between calls, one physics tick per frame. "
                                                     "online: runs on in real time, for games connected to a server. "
                                                     "realtime: the same, but a person can play along. "
                                                     "Default: the project's, else stepped."},
        "renderer": {"enum": ["forward_plus", "mobile", "gl_compatibility"], "description": "Default: the project's."},
        "width": _INT, "height": _INT,
        "speed": _NUMBER | {"description": "Stepped: game seconds per real second, 0 = as fast as possible. Default 2. "
                                           "High speeds can outrun background loading."},
        "fresh_profile": _BOOL | {"description": "Delete the test profile first (no save, default settings)."},
        "reimport": _BOOL | {"description": "Run --import first: after a new class_name, asset or shader."},
        "game_args": {"type": "array", "items": _TEXT,
                      "description": "Arguments for the game itself (after '--')."},
    } | _SHOT)),
    _tool("stop", "Close the game.", _schema({})),
    _tool("state", "Short game state: scene, camera and player, or whatever the project's probe reports.",
          _schema({}), True),
    _tool("act", "Play: a list of steps, done one after the other. A step can click, type, hold inputs, turn the view and wait. "
                 "Inputs are released at the end. Returns the state afterwards, and 'problem' if a step could not be done "
                 "(the steps after it are skipped). E.g. [{\"click\": \"Play\"}, {\"click\": \"Name\", \"text\": \"Ada\\n\"}, "
                 "{\"until\": \"scene.is_ready\", \"seconds\": 20}, {\"hold\": {\"jump\": 1}}].", _schema({
        "steps": {"type": "array", "minItems": 1, "items": _schema({
            "click": _TEXT | {"description": "Click this control first: its id from ui (#7), text, name or node path."},
            "click_at": _numbers(2, "Click this [x, y] canvas position first."),
            "within": _NUMBER | {"description": f"Game seconds to wait for the control to appear. Default {WITHIN_SECONDS:g}."},
            "text": _TEXT | {"description": "Type into the clicked or focused field, replacing its text. \\n presses Enter."},
            "hold": {"type": "object", "additionalProperties": _NUMBER,
                     "description": "Input to strength 0..1: input map actions, keys or mouse buttons, e.g. "
                                    "{\"jump\": 1, \"key:W\": 1, \"mouse:left\": 1}. An unknown action is answered "
                                    "with the list."},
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
    }), True),
    _tool("ui", "Visible controls, one per line: id, type, text, (what a field asks for), [x,y width x height] in canvas "
                "units, special state. Includes those inside SubViewports.", _schema({
        "interactive_only": _BOOL, "filter": _TEXT | {"description": "Part of the text or node name."},
        "paths": _BOOL | {"description": "Add the node paths."},
    }), True),
    _tool("click", "Click one control or canvas position, scrolling to it if needed. Can type text afterwards. "
                   "For more than one click use act.", _schema({
        "target": _TEXT | {"description": "Id from ui (#7), text, name or node path."}, "x": _NUMBER, "y": _NUMBER,
        "text": _TEXT | {"description": "Replaces the text of the field. \\n presses Enter."},
        "within": _NUMBER | {"description": f"Game seconds to wait for the control to appear. Default {WITHIN_SECONDS:g}."},
        "wait_seconds": _NUMBER | {"description": f"Game time to let pass afterwards. Default {CLICK_SECONDS:g}."},
    } | _SHOT)),
    _tool("eval", "Run GDScript in the live game. Sees tree, root, scene, every autoload and class_name; await works.", _schema({
        "code": _TEXT | {"description": "Statements; use return for a value. Becomes part of a saved scenario."},
        "expression": _TEXT | {"description": "Instead of code: a single expression, for reading."},
        "frames": _INT | {"description": "Game frames to let pass afterwards, e.g. 1 before a screenshot. Default 0."},
    } | _SHOT)),
    _tool("check", "Is this true? A check that passes becomes part of a saved scenario.", _schema({
        "expression": _TEXT | {"description": "GDScript expression, e.g. 'scene.coins == 3'."},
        "show": _TEXT | {"description": "Expression whose value helps when it is false, e.g. 'scene.coins'."},
        "name": _TEXT | {"description": "What it means, for the person who reads the test."},
    }, ("expression",)), True),
    _tool("save_scenario", "Save everything since start as lockstep/<name>.json: a test that 'godot-lockstep-mcp run' "
                           "repeats without an agent.", _schema({
        "name": _TEXT, "about": _TEXT | {"description": "One sentence on what it tests."}, "overwrite": _BOOL}, ("name",))),
    _tool("tree", "The live scene tree, or the nodes whose name or type contains a filter.", _schema({
        "path": _TEXT | {"description": "Start node, default /root."}, "depth": _INT | {"description": "Default 3."},
        "filter": _TEXT, "properties": _BOOL | {"description": "Add the script variables of the start node."},
    }), True),
    _tool("perf", "Times of real frames, without VSync and the game's own frame limit: whole frame, main thread (scripts and "
                  "physics), rendering, GPU. Also draw calls and memory. Says so when something else limits the frame rate.",
          _schema({"frames": _INT | {"description": "Default 300."}})),
    _tool("create_project", "Start a new, empty Godot project.", _schema({
        "name": _TEXT | {"description": "The game's title."},
        "folder": _TEXT | {"description": "Below the folder the server runs in. Default: that folder itself."},
        "renderer": {"enum": list(RENDERERS), "description": "Default gl_compatibility, which runs everywhere, also in a browser. "
                                                             "forward_plus for demanding 3D."},
        "width": _INT, "height": _INT}, ("name",))),
    _tool("docs", "The API of the installed Godot version: a class (Timer), a member (Timer.start, or part of a name: "
                  "CharacterBody3D.floor) or words to search for.", _schema({"query": _TEXT}, ("query",)), True),
    _tool("check_project", "Load every script, scene, resource and shader without starting the game, and list what is wrong.",
          _schema({}), True),
    _tool("build", "Run GDScript in the project without a window, to make scenes, resources and settings. Besides Godot's API: "
                   "save_scene(node, path) saves a node with all its children, "
                   "open_scene(path) opens one to change and save again, instance(path) gives one to put into another scene, "
                   "save(resource, path), set_setting(name, value), "
                   "add_input(action, [\"Space\", \"mouse:left\", \"joy:0\", \"axis:0+\"]), add_autoload(name, path).", _schema({
        "code": _TEXT | {"description": "Statements; await works."}}, ("code",))),
    _tool("export", "Build the game for players into build/<platform>. Needs Godot's export templates.", _schema({
        "platform": {"enum": list(PLATFORMS), "description": "Default: this computer's."},
        "debug": _BOOL})),
    _tool("logs", "Raw Godot output, also after a crash.", _schema({
        "lines": _INT | {"description": "Default 50."}, "filter": _TEXT}), True),
]

Answer = dict[str, Any]
"""{result, errors?, note?, record?, image?}: result, errors and note go to the agent, record to the scenario recorder."""


def _frames(session: GameSession, seconds: Any, default: float) -> int:
    return max(1, round(float(default if seconds is None else seconds) * session.fps))


def to_script_body(code: str) -> str:
    """The agent's code as a function body: dedented and indented by tabs, which GDScript insists on."""
    lines = textwrap.dedent(code.expandtabs(4)).strip("\n").splitlines()
    out = []
    for line in lines:
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        out.append("\t" * (1 + indent // 4) + " " * (indent % 4) + stripped if stripped else "")
    return "\n".join(out)


def _start(session: GameSession, a: dict[str, Any]) -> Answer:
    size = (int(a.get("width", 1280)), int(a.get("height", 720)))
    was_new = session.start(a.get("scene", ""), mode=a.get("mode", ""), renderer=a.get("renderer", ""), size=size,
                            fresh=bool(a.get("fresh_profile")), reimport=bool(a.get("reimport")), game_args=a.get("game_args"))
    try:
        answer = session.request("ready", {"speed": a.get("speed", 2.0), "window": size}, timeout=180.0)
    except GameError:
        session.stop()
        raise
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
    known = next(tool for tool in TOOLS if tool["name"] == "act")["inputSchema"]["properties"]["steps"]["items"]["properties"]
    steps, seconds = [], 0.0
    for number, step in enumerate(a["steps"], 1):
        if not isinstance(step, dict) or set(step) - set(known):
            raise GameError(f"step {number} must be an object with some of: {', '.join(known)}")
        is_click = "click" in step or "click_at" in step
        sent = {key: step[key] for key in ("click", "click_at", "text", "hold", "look", "until") if key in step}
        sent["frames"] = _frames(session, step.get("seconds"), CLICK_SECONDS if is_click else TAP_SECONDS)
        if is_click:
            sent["within_frames"] = _frames(session, step.get("within"), WITHIN_SECONDS)
        seconds += (sent["frames"] + sent.get("within_frames", 0)) / session.fps
        steps.append(sent)
    if seconds > MAX_ACT_SECONDS:
        raise GameError(f"{seconds:.0f} s is too long for one call (at most {MAX_ACT_SECONDS:.0f} s)")
    params = {key: a[key] for key in ("until", "track", "keep_holding", "film") if key in a}
    path = session.new_shot_path(".jpg")
    answer = session.request("act", params | {"steps": steps, "film_path": path.as_posix()}, timeout=60.0 + seconds * 4.0)
    if path.is_file():
        answer["image"] = path.read_bytes()
        path.unlink()
    return answer


def _create_project(session: GameSession, a: dict[str, Any]) -> Answer:
    base = session.start_folder
    folder = (base / a.get("folder", "")).resolve()
    if not folder.is_relative_to(base.resolve()):
        raise GameError(f"folder must be inside {base}")
    size = (int(a.get("width", 1280)), int(a.get("height", 720)))
    made = create_project(folder, a["name"], a.get("renderer", "gl_compatibility"), size)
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
    keep = _keep_path(session.project.root, a["save_as"]) if a.get("save_as") else None
    path = session.new_shot_path(".jpg")
    params = {key: a[key] for key in ("max_width", "region") if key in a}
    answer = session.request("screenshot", params | {"path": path.as_posix()})
    if keep is not None:
        keep.parent.mkdir(parents=True, exist_ok=True)
        session.request("screenshot", params | {"path": keep.as_posix(), "max_width": 16384})
        answer["result"]["saved_as"] = str(keep)
    answer["image"] = path.read_bytes()
    path.unlink(missing_ok=True)
    del answer["result"]["path"]
    return answer


def _keep_path(root: Path, name: str) -> Path:
    path = (root / name).resolve()
    if not path.is_relative_to(root) or path.suffix.lower() not in (".png", ".jpg"):
        raise GameError("save_as must be a .png or .jpg path inside the project")
    if path.exists():
        raise GameError(f"{name} exists already and is not overwritten")
    return path


def _click(session: GameSession, a: dict[str, Any]) -> Answer:
    if "target" not in a and not ("x" in a and "y" in a):
        raise GameError("click needs a target, or x and y")
    params = {"click": a["target"]} if "target" in a else {"click_at": [a["x"], a["y"]]}
    if "text" in a:
        params["text"] = a["text"]
    return session.request("click", params | {"frames": _frames(session, a.get("wait_seconds"), CLICK_SECONDS),
                                              "within_frames": _frames(session, a.get("within"), WITHIN_SECONDS)})


def _eval(session: GameSession, a: dict[str, Any]) -> Answer:
    if bool(a.get("code")) == bool(a.get("expression")):
        raise GameError("eval needs either code or expression")
    body = to_script_body(a["code"]) if a.get("code") else f"\treturn ({a['expression']})"
    # What the code changed is on screen only after the next frame.
    return session.request("eval", {"body": body, "frames": int(a.get("frames", 2 if a.get("screenshot") else 0))})


def _check(session: GameSession, a: dict[str, Any]) -> Answer:
    return session.request("check", {key: a[key] for key in ("expression", "show") if key in a})


def _save_scenario(session: GameSession, a: dict[str, Any]) -> Answer:
    return {"result": session.recorder.save(session.project.root, a["name"], a.get("about", ""), bool(a.get("overwrite")))}


def _logs(session: GameSession, a: dict[str, Any]) -> Answer:
    needle = str(a.get("filter", "")).lower()
    lines = [re.sub(r"\x1b\[[0-9;]*m", "", line) for line in list(session.log)]
    return {"result": "\n".join([line for line in lines if needle in line.lower()][-int(a.get("lines", 50)):]) or "(empty)"}


def _plain(method: str) -> Callable[[GameSession, dict[str, Any]], Answer]:
    return lambda session, a: session.request(method, a)


_HANDLERS: dict[str, Callable[[GameSession, dict[str, Any]], Answer]] = {
    "start": _start, "stop": _stop, "act": _act, "screenshot": _screenshot, "click": _click, "eval": _eval, "check": _check,
    "save_scenario": _save_scenario, "logs": _logs, "state": _plain("state"), "ui": _plain("ui"), "tree": _plain("tree"),
    "perf": _plain("perf"), "create_project": _create_project, "check_project": _check_project, "build": _build,
    "docs": lambda _, a: {"result": _docs.look_up(a["query"])},
    "export": lambda session, a: export(session.open_project().root, a.get("platform", ""), bool(a.get("debug"))),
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
    if arguments.get("screenshot") is True and "image" not in answer:
        answer["image"] = _screenshot(session, {"max_width": INLINE_SHOT_WIDTH})["image"]
    content = [{"type": "text", "text": _to_text(answer)}]
    if "image" in answer:
        content.insert(0, {"type": "image", "data": base64.b64encode(answer["image"]).decode("ascii"), "mimeType": "image/jpeg"})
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
