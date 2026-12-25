"""The tools an agent sees: descriptions, schemas and the way each one maps to the bridge."""
from __future__ import annotations

import base64
import json
import re
import textwrap
from pathlib import Path
from typing import Any, Callable

from .project import MODES, GameError
from .session import GameSession

MAX_ACT_SECONDS = 600.0
INSTRUCTIONS = (
    "Plays and inspects a running Godot game. In stepped mode (default) the game is frozen between calls: time "
    "passes only in act, click, eval (while it awaits, or with frames) and perf. Typical loop: start, act with "
    "'until', read the returned state, take a screenshot when the look matters, stop. A game that talks to a server "
    "loses it while frozen: start it in online mode, where time runs on between calls. Answers list the errors and "
    "warnings Godot raised since the previous one under 'errors'. Saves and settings live in a separate test "
    "profile, never the player's own."
)


def _schema(properties: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


_TEXT, _BOOL, _NUMBER, _INT = {"type": "string"}, {"type": "boolean"}, {"type": "number"}, {"type": "integer"}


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
    })),
    _tool("stop", "Close the game.", _schema({})),
    _tool("state", "Short game state: scene, camera and player, or whatever the project's probe reports.",
          _schema({}), True),
    _tool("act", "Play for a stretch of game time: hold input actions and turn the view, step after step. Inputs are "
                 "released at the end. Returns the state afterwards.", _schema({
        "steps": {"type": "array", "minItems": 1, "items": _schema({
            "seconds": _NUMBER | {"description": "Game seconds, default 0.1 (a tap)."},
            "hold": {"type": "object", "additionalProperties": _NUMBER,
                     "description": "Input to strength 0..1: input map actions, keys or mouse buttons, e.g. "
                                    "{\"jump\": 1, \"key:W\": 1, \"mouse:left\": 1}. An unknown action is answered "
                                    "with the list."},
            "look": {"type": "array", "items": _NUMBER, "minItems": 2, "maxItems": 2,
                     "description": "Mouse look during the step, [right, down] in pixels, or in the unit of the "
                                    "project's probe if it implements look."},
        })},
        "until": _TEXT | {"description": "GDScript expression checked every frame; stops when true. Sees tree, root, "
                                         "scene, autoloads. E.g. 'scene.get_node(\"Player\").is_on_floor()'."},
        "track": _TEXT | {"description": "GDScript expression sampled over time (at most 60 values)."},
        "keep_holding": _BOOL | {"description": "Leave the last inputs pressed for the next call."},
    }, ("steps",))),
    _tool("screenshot", "The current frame as an image. Costs no game time.", _schema({
        "max_width": _INT | {"description": "Default 1280."},
        "region": {"type": "array", "items": _NUMBER, "minItems": 4, "maxItems": 4,
                   "description": "[x, y, width, height] in canvas units (as in ui), for a close-up."},
        "save_as": _TEXT | {"description": "Also keep it at this new project-relative .png or .jpg path."},
    }), True),
    _tool("ui", "Visible controls with text, type, path and rect in canvas units, including those inside SubViewports.", _schema({
        "interactive_only": _BOOL, "filter": _TEXT | {"description": "Part of the text or node name."},
    }), True),
    _tool("click", "Click a control by its text, name or node path, or a canvas position. Can type text afterwards.", _schema({
        "target": _TEXT, "x": _NUMBER, "y": _NUMBER, "text": _TEXT,
        "wait_seconds": _NUMBER | {"description": "Game time to let pass afterwards. Default 0.35."},
    })),
    _tool("eval", "Run GDScript in the live game. Sees tree, root, scene, every autoload and class_name; await works.", _schema({
        "code": _TEXT | {"description": "Statements; use return for a value."},
        "expression": _TEXT | {"description": "Instead of code: a single expression."},
        "frames": _INT | {"description": "Game frames to let pass afterwards, e.g. 1 before a screenshot. Default 0."},
    })),
    _tool("tree", "The live scene tree, or the nodes whose name or type contains a filter.", _schema({
        "path": _TEXT | {"description": "Start node, default /root."}, "depth": _INT | {"description": "Default 3."},
        "filter": _TEXT, "properties": _BOOL | {"description": "Add the script variables of the start node."},
    }), True),
    _tool("perf", "Frame, GPU, draw call and memory numbers over real frames, without VSync and the game's own frame limit. "
                  "Says so when something else seems to limit the frame rate.", _schema({"frames": _INT | {"description": "Default 300."}})),
    _tool("logs", "Raw Godot output, also after a crash.", _schema({
        "lines": _INT | {"description": "Default 50."}, "filter": _TEXT}), True),
]


def _frames(session: GameSession, seconds: Any, default: float) -> int:
    return max(1, round(float(default if seconds is None else seconds) * session.fps))


def _reply(answer: dict[str, Any]) -> list[dict[str, Any]]:
    body: dict[str, Any] = {"result": answer.get("result")}
    if answer.get("errors"):
        body["errors"] = answer["errors"]
    if answer.get("note"):
        body["note"] = answer["note"]
    return [_text(body)]


def _text(value: Any) -> dict[str, Any]:
    return {"type": "text", "text": value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}


def to_script_body(code: str) -> str:
    """The agent's code as a function body: dedented and indented by tabs, which GDScript insists on."""
    lines = textwrap.dedent(code.expandtabs(4)).strip("\n").splitlines()
    out = []
    for line in lines:
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        out.append("\t" * (1 + indent // 4) + " " * (indent % 4) + stripped if stripped else "")
    return "\n".join(out)


def _start(session: GameSession, a: dict[str, Any]) -> list[dict[str, Any]]:
    size = (int(a.get("width", 1280)), int(a.get("height", 720)))
    was_new = session.start(a.get("scene", ""), mode=a.get("mode", ""), renderer=a.get("renderer", ""), size=size,
                            fresh=bool(a.get("fresh_profile")), reimport=bool(a.get("reimport")), game_args=a.get("game_args"))
    try:
        answer = session.request("ready", {"speed": a.get("speed", 2.0), "window": size}, timeout=180.0)
        if was_new:
            answer["note"] = "Godot had never imported this project, so that was done first"
        return _reply(answer)
    except GameError:
        session.stop()
        raise


def _stop(session: GameSession, _: dict[str, Any]) -> list[dict[str, Any]]:
    was_running = session.is_running
    session.stop()
    return [_text("stopped" if was_running else "was not running")]


def _act(session: GameSession, a: dict[str, Any]) -> list[dict[str, Any]]:
    steps = [{"frames": _frames(session, step.get("seconds"), 0.1), "hold": step.get("hold", {}), "look": step.get("look", [0, 0])}
             for step in a["steps"]]
    seconds = sum(step["frames"] for step in steps) / session.fps
    if seconds > MAX_ACT_SECONDS:
        raise GameError(f"{seconds:.0f} s is too long for one call (at most {MAX_ACT_SECONDS:.0f} s)")
    params = {key: a[key] for key in ("until", "track", "keep_holding") if key in a}
    return _reply(session.request("act", params | {"steps": steps}, timeout=60.0 + seconds * 4.0))


def _screenshot(session: GameSession, a: dict[str, Any]) -> list[dict[str, Any]]:
    keep = _keep_path(session.project.root, a["save_as"]) if a.get("save_as") else None
    path = session.new_shot_path(".jpg")
    params = {key: a[key] for key in ("max_width", "region") if key in a}
    answer = session.request("screenshot", params | {"path": path.as_posix()})
    if keep is not None:
        keep.parent.mkdir(parents=True, exist_ok=True)
        session.request("screenshot", params | {"path": keep.as_posix(), "max_width": 16384})
        answer["result"]["saved_as"] = str(keep)
    image = {"type": "image", "data": base64.b64encode(path.read_bytes()).decode("ascii"), "mimeType": "image/jpeg"}
    path.unlink(missing_ok=True)
    del answer["result"]["path"]
    return [image, *_reply(answer)]


def _keep_path(root: Path, name: str) -> Path:
    path = (root / name).resolve()
    if not path.is_relative_to(root) or path.suffix.lower() not in (".png", ".jpg"):
        raise GameError("save_as must be a .png or .jpg path inside the project")
    if path.exists():
        raise GameError(f"{name} exists already and is not overwritten")
    return path


def _click(session: GameSession, a: dict[str, Any]) -> list[dict[str, Any]]:
    if "target" not in a and not ("x" in a and "y" in a):
        raise GameError("click needs a target, or x and y")
    params = {key: a[key] for key in ("target", "x", "y", "text") if key in a}
    return _reply(session.request("click", params | {"settle_frames": _frames(session, a.get("wait_seconds"), 0.35)}))


def _eval(session: GameSession, a: dict[str, Any]) -> list[dict[str, Any]]:
    if bool(a.get("code")) == bool(a.get("expression")):
        raise GameError("eval needs either code or expression")
    body = to_script_body(a["code"]) if a.get("code") else f"\treturn ({a['expression']})"
    return _reply(session.request("eval", {"body": body, "frames": int(a.get("frames", 0))}))


def _logs(session: GameSession, a: dict[str, Any]) -> list[dict[str, Any]]:
    needle = str(a.get("filter", "")).lower()
    lines = [re.sub(r"\x1b\[[0-9;]*m", "", line) for line in list(session.log)]
    return [_text("\n".join([line for line in lines if needle in line.lower()][-int(a.get("lines", 50)):]) or "(empty)")]


def _plain(method: str) -> Callable[[GameSession, dict[str, Any]], list[dict[str, Any]]]:
    return lambda session, a: _reply(session.request(method, a))


_HANDLERS: dict[str, Callable[[GameSession, dict[str, Any]], list[dict[str, Any]]]] = {
    "start": _start, "stop": _stop, "act": _act, "screenshot": _screenshot, "click": _click, "eval": _eval,
    "logs": _logs, "state": _plain("state"), "ui": _plain("ui"), "tree": _plain("tree"), "perf": _plain("perf"),
}


def call_tool(session: GameSession, name: str, arguments: dict[str, Any]) -> list[dict[str, Any]]:
    schema = next(tool["inputSchema"] for tool in TOOLS if tool["name"] == name)
    unknown = set(arguments) - set(schema["properties"])
    missing = set(schema["required"]) - set(arguments)
    if unknown or missing:
        raise GameError(f"{name}: unknown {sorted(unknown)}, missing {sorted(missing)}; "
                        f"known arguments: {', '.join(schema['properties']) or 'none'}")
    return _HANDLERS[name](session, arguments)
