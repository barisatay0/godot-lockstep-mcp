"""Plays the demo project through the real server, over stdio, as an MCP client does. Needs Godot and a display.

    python tests/live_check.py [folder for a screenshot]
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
DEMO = REPO / "tests" / "demo_project"
PLAYER = 'scene.get_node("Player")'


class Client:
    def __init__(self, project: Path) -> None:
        self.process = subprocess.Popen([sys.executable, "-m", "godot_lockstep_mcp", "--project", str(project)],
                                        env=os.environ | {"PYTHONPATH": str(REPO / "src")}, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, text=True, encoding="utf-8")
        self._id = 0
        self.rpc("initialize", {"protocolVersion": "2025-06-18"})

    def rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert self.process.stdin and self.process.stdout
        self._id += 1
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}) + "\n")
        self.process.stdin.flush()
        return json.loads(self.process.stdout.readline())["result"]

    def tool(self, name: str, **arguments: Any) -> dict[str, Any]:
        """{result, errors?} of a tool; {failed: text} when it reports an error; image bytes under 'image'."""
        began = time.monotonic()
        reply = self.rpc("tools/call", {"name": name, "arguments": arguments})
        out: dict[str, Any] = {}
        for part in reply["content"]:
            if part["type"] == "image":
                out["image"] = base64.b64decode(part["data"])
            elif reply["isError"]:
                out["failed"] = part["text"]
            elif part["text"].startswith("{"):
                out |= json.loads(part["text"])
        print(f"   {name}: {time.monotonic() - began:.1f} s", str({k: v for k, v in out.items() if k != 'image'})[:700])
        return out

    def close(self) -> None:
        assert self.process.stdin
        self.process.stdin.close()
        self.process.wait(30)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    failures: list[str] = []

    def check(what: str, passed: bool) -> None:
        print(("ok   " if passed else "FAIL ") + what)
        if not passed:
            failures.append(what)

    def value(expression: str) -> Any:
        return client.tool("eval", expression=expression).get("result", {}).get("value")

    # A copy that Godot has never seen, like a fresh clone.
    project = Path(tempfile.gettempdir()).resolve() / "godot-lockstep-mcp" / "live-check"
    if project.exists():
        shutil.rmtree(project)
    shutil.copytree(DEMO, project, ignore=shutil.ignore_patterns(".godot", "*.uid"))
    before_files = {path: path.read_bytes() for path in project.rglob("*") if path.is_file()}
    client = Client(project)
    try:
        started = client.tool("start", fresh_profile=True)
        check("the main scene opens without errors", "failed" not in started and "errors" not in started)
        if "failed" in started:
            print(started["failed"])
            return 1
        check("a project Godot has never seen is imported first", "imported" in started.get("note", ""))
        check("the window has the size asked for, not the game's", value("[root.size.x, root.size.y]") == [1280, 720])
        check("the default state finds the player", "Player" in started["result"].get("player", {}).get("path", ""))
        check("the test profile starts empty", value("Score.has_save()") is False)

        ticks = value("scene.ticks")
        time.sleep(1.0)
        check("nothing moves between calls", value("scene.ticks") == ticks)
        client.tool("act", steps=[{"seconds": 1.5}])
        check("1.5 s are exactly 180 ticks at 120 Hz", value("scene.ticks") == ticks + 180)

        drive = client.tool("act", steps=[{"seconds": 5, "hold": {"accelerate": 0.5}}],
                            until=PLAYER + ".position.z < -3.0", track=PLAYER + ".position.z")["result"]
        check("until ends the step after about 1 s at half speed", drive["until_met"] and 118 <= drive["frames"] <= 124)
        check("track samples the way", len(drive["track"]) >= 7)
        client.tool("act", steps=[{"seconds": 0.5, "hold": {"key:W": 1}}])
        check("raw keys work", abs(value(PLAYER + ".position.z") + 6.0) < 0.2)
        client.tool("act", steps=[{"seconds": 0.5}])
        check("inputs are released afterwards", abs(value(PLAYER + ".velocity.z")) < 0.01)
        release = "(func(e): e.action = 'accelerate'; Input.parse_input_event(e)).call(InputEventAction.new())"
        kept = client.tool("act", steps=[{"seconds": 1, "hold": {"accelerate": 1}}], track=release)["result"]
        check("an input released by someone else is pressed again", kept.get("released_by_others", {}).get("accelerate", 0) >= 7)
        check("an unknown action names the real ones",
              "accelerate" in client.tool("act", steps=[{"hold": {"fly": 1}}]).get("failed", ""))

        client.tool("act", steps=[{"seconds": 0.5, "look": [300, 0]}])
        check("mouse look turns by exactly 300 px", abs(value("scene.yaw_deg") - 30.0) < 0.01)
        check("the real mouse is free again", value("Input.mouse_mode == Input.MOUSE_MODE_VISIBLE") is True)

        texts = [entry.get("text") for entry in client.tool("ui", interactive_only=True)["result"]]
        check("ui lists the controls", "Collect coin" in texts and "Your name" in texts)
        clicked = client.tool("click", target="collect")
        check("click presses the button once", value("Score.points") == 1 and "warning" not in clicked["result"])
        client.tool("click", target="Your name", text="Ada")
        check("click can type", value('scene.get_node("Ui/Name").text') == "Ada")

        client.tool("eval", code='scene.get_node("Ui/Name").secret = true')
        listed = client.tool("ui", filter="Your name")["result"]
        check("a password is not shown, and its field is still found", len(listed) == 1 and "Ada" not in str(listed))

        shot = client.tool("screenshot", max_width=640)
        check("the screenshot is a JPEG", shot["image"][:2] == b"\xff\xd8" and shot["result"]["image_size"][0] == 640)
        if len(sys.argv) > 1:
            Path(sys.argv[1], "demo.jpg").write_bytes(shot["image"])

        loop = client.tool("eval", code="var sum = 0\nfor i in 5:\n    sum += i\nreturn sum / 4")
        check("untyped code runs in a project that forbids it", loop.get("result", {}).get("value") == 2)
        check("eval can await", client.tool("eval", code="await tree.process_frame\nreturn 1")["result"]["value"] == 1)
        check("a compile error is explained", "Expected expression" in client.tool("eval", code="return 1 +").get("failed", ""))
        crashed = client.tool("eval", code="var n: Node = null\nreturn n.name")
        check("a runtime error is reported", any(e["type"] == "script_error" for e in crashed.get("errors", [])))
        check("the tree finds nodes by class",
              "/root/Demo/Player" in client.tool("tree", filter="CharacterBody3D")["result"]["tree"])
        perf = client.tool("perf", frames=60)["result"]
        check("perf measures", perf["frame_ms"]["p50"] > 0 and perf["draw_calls"]["p50"] > 0)

        again = client.tool("start", mode="online")
        check("a known project is not imported again", "note" not in again)
        ticks = value("scene.ticks")
        time.sleep(1.0)
        check("online keeps running between calls", value("scene.ticks") - ticks > 60)
        check("online leaves keyboard and mouse alone",
              value("root.unfocusable and Input.mouse_mode == Input.MOUSE_MODE_VISIBLE") is True)
        began, ticks = time.monotonic(), value("scene.ticks")
        client.tool("act", steps=[{"seconds": 2, "hold": {"accelerate": 1}}])
        check("2 s online are 240 ticks and 2 real seconds, although the game draws only 30 frames per second",
              240 <= value("scene.ticks") - ticks <= 270 and 1.8 < time.monotonic() - began < 2.6)
        client.tool("act", steps=[{"seconds": 0.5, "look": [300, 0]}])
        check("mouse look works online", abs(value("scene.yaw_deg") - 30.0) < 0.01)
        perf = client.tool("perf", frames=60)["result"]
        check("perf ignores the game's frame limit", perf["frame_ms"]["p50"] < 25.0)
        check("perf puts the game's limits back", value("[Engine.max_fps, DisplayServer.window_get_vsync_mode()]") == [30, 1])

        client.tool("start", mode="realtime")
        check("the test profile survives a restart", value("Score.has_save()") is True)
        ticks = value("scene.ticks")
        time.sleep(1.0)
        check("realtime keeps running", value("scene.ticks") - ticks > 60)
        client.tool("stop")
        check("a stopped game says so", "not running" in client.tool("state").get("failed", ""))
    finally:
        client.close()
    check("the project's files are untouched", all(path.read_bytes() == was for path, was in before_files.items()))
    new = {path for path in project.rglob("*") if path.is_file() and ".godot" not in path.parts} - set(before_files)
    check("nothing but Godot's own .uid files is added", all(path.suffix == ".uid" for path in new))
    shutil.rmtree(project, ignore_errors=True)
    print("LIVE CHECK " + ("PASSED" if not failures else f"FAILED: {failures}"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
