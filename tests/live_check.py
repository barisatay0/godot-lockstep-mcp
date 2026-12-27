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
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]
DEMO = REPO / "tests" / "demo_project"
PLAYER = 'scene.get_node("Player")'
OTHER_MOUSE = "(func(e): e.relative = Vector2(500, 0); Input.parse_input_event(e)).call(InputEventMouseMotion.new())"
SIX_MS_OF_WORK = """
# Not a sleep: some systems stretch those a lot.
var work = func():
    var end = Time.get_ticks_usec() + 6000
    while Time.get_ticks_usec() < end:
        pass
Engine.set_meta(&"busy", work)
tree.physics_frame.connect(work)
"""
LATE_AND_FAR = """
# A button that shows up after half a second, and a list to scroll.
var late = Button.new()
late.text = "Late"
late.position = Vector2(400, 40)
late.pressed.connect(func(): Score.points += 10)
tree.create_timer(0.5).timeout.connect(func(): scene.get_node("Ui").add_child(late))
var scroll = ScrollContainer.new()
scroll.position = Vector2(400, 120)
scroll.size = Vector2(200, 100)
var list = VBoxContainer.new()
for i in 20:
    var entry = Button.new()
    entry.text = "Far %d" % i
    entry.pressed.connect(func(): Score.points += 100)
    list.add_child(entry)
scroll.add_child(list)
scene.get_node("Ui").add_child(scroll)
"""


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

    def tool(self, name: str, /, **arguments: Any) -> dict[str, Any]:
        """{result, errors?} of a tool; {text} when it answers in lines; {failed} when it reports an error; image bytes
        under 'image'."""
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
            else:
                out["text"] = part["text"]
        shown = str({k: v for k, v in out.items() if k != "image"})
        print(f"   {name}: {time.monotonic() - began:.1f} s", shown[:900])
        return out

    def close(self) -> None:
        assert self.process.stdin
        self.process.stdin.close()
        self.process.wait(30)


def _save(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def check_scenarios(client: Client, project: Path, check: Callable[..., None], value: Callable[[str], Any]) -> None:
    client.tool("start", fresh_profile=True, speed=0)
    client.tool("eval", code='scene.get_node("Ui/Name").secret = true')
    client.tool("ui")
    client.tool("click", target="#1")
    client.tool("click", target="Nowhere", within=0.1)
    client.tool("act", steps=[{"click": "#2", "text": "hunter2"}, {"hold": {"accelerate": 1}, "seconds": 9}],
                until=PLAYER + ".position.z < -3.0")
    client.tool("perf", frames=30)
    where = value(PLAYER + ".position.z")
    check("a check that fails is not saved", client.tool("check", expression="false")["result"]["passed"] is False)
    client.tool("check", name="drove to the line", expression=f"is_equal_approx({PLAYER}.position.z, {where})",
                show=PLAYER + ".position.z")
    client.tool("check", expression="Score.points == 1")
    ticks = value("scene.ticks")
    client.tool("check", expression=f"scene.ticks == {ticks}", show="scene.ticks", name="the same tick")
    saved = client.tool("save_scenario", name="drive", about="Collects a coin and drives.")
    text = (project / "lockstep" / "drive.json").read_text(encoding="utf-8")
    check("a scenario holds no password and no ids", "hunter2" not in text and "#1" not in text and "LOCKSTEP_SECRET_1" in text)
    check("saving again needs overwrite", "exists" in client.tool("save_scenario", name="drive").get("failed", ""))
    client.tool("stop")

    def replay(**extra: str) -> subprocess.CompletedProcess[str]:
        done = subprocess.run([sys.executable, "-m", "godot_lockstep_mcp", "run", "--project", str(project), "--output",
                               str(project.with_name("live-check-output"))], capture_output=True, encoding="utf-8",
                              env=os.environ | {"PYTHONPATH": str(REPO / "src")} | extra)
        print(done.stdout + done.stderr)
        return done

    check("the scenario needs the password from outside", replay().returncode == 1)
    done = replay(LOCKSTEP_SECRET_1="hunter2")
    check("the scenario repeats to the very tick", done.returncode == 0 and "ok    check the same tick" in done.stdout)
    (project / "lockstep" / "drive.json").write_text(text.replace("Score.points == 1", "Score.points == 5"), encoding="utf-8")
    done = replay(LOCKSTEP_SECRET_1="hunter2")
    check("a broken promise fails it and leaves a picture", done.returncode == 1 and "Score.points == 5 is false" in done.stdout
          and (project.with_name("live-check-output") / "drive-failed.jpg").is_file())
    shutil.rmtree(project / "lockstep")
    shutil.rmtree(project.with_name("live-check-output"))
    client.tool("start", fresh_profile=True)
    client.tool("click", target="collect")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    failures: list[str] = []

    def check(what: str, passed: bool, details: Any = "") -> None:
        print(("ok   " if passed else "FAIL ") + what)
        if not passed:
            failures.append(what)
            if "GITHUB_ACTIONS" in os.environ:
                print(f"::error::{what} {details}")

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
        client.tool("act", steps=[{"seconds": 0.5, "look": [300, 0]}], track=OTHER_MOUSE)
        check("somebody else's mouse does not turn the view", abs(value("scene.yaw_deg") - 60.0) < 0.01)
        check("the real mouse is free again", value("Input.mouse_mode == Input.MOUSE_MODE_VISIBLE") is True)

        listed = client.tool("ui", interactive_only=True)["text"].splitlines()
        check("ui lists the controls, one per line", listed[:2] == ['#1 Button "Collect coin" [40,40 200x60]',
                                                                  "#2 LineEdit (Your name) [40,120 200x40]"])
        clicked = client.tool("click", target="collect")
        check("click presses the button once", value("Score.points") == 1 and "warning" not in clicked["result"])
        client.tool("click", target="#1")
        check("click finds a control by its id", value("Score.points") == 2)
        client.tool("click", target="Your name", text="Ada")
        client.tool("click", target="Your name", text="Bo")
        check("typing replaces the text", value('scene.get_node("Ui/Name").text') == "Bo")
        client.tool("eval", code='scene.get_node("Ui/Name").secret = true')
        listed = client.tool("ui", filter="Your name")["text"]
        check("a password is not shown, and its field is still found", "#2" in listed and "Bo" not in listed)
        lost = client.tool("click", target="Nowhere", within=0.2)["failed"]
        check("a missing control is answered with what is there", "Collect coin" in lost)
        client.tool("eval", code=LATE_AND_FAR)
        batch = client.tool("act", screenshot=True, steps=[
            {"click": "Late", "within": 2}, {"click": "Far 19"}, {"click": "Your name", "text": "Cy\n"},
            {"until": "scene.ticks % 100 == 0", "seconds": 1}, {"hold": {"accelerate": 1}, "seconds": 0.5}])
        check("one act clicks, scrolls, types, waits and drives",
              "problem" not in batch["result"] and value("Score.points") == 112
              and value('scene.get_node("Ui/Name").text') == "Cy" and value("scene.submitted") == "Cy")
        check("it can bring its own picture", batch["image"][:2] == b"\xff\xd8")
        broken = client.tool("act", steps=[{"until": "false", "seconds": 0.1}, {"click": "collect"}])["result"]
        check("a step that fails says which, and ends the call",
              broken["problem"].startswith("step 1:") and value("Score.points") == 112)

        shot = client.tool("screenshot", max_width=640)
        check("the screenshot is a JPEG", shot["image"][:2] == b"\xff\xd8" and shot["result"]["image_size"][0] == 640)
        if len(sys.argv) > 1:
            _save(Path(sys.argv[1], "demo.jpg"), shot["image"])

        loop = client.tool("eval", code="var sum = 0\nfor i in 5:\n    sum += i\nreturn sum / 4")
        check("untyped code runs in a project that forbids it", loop.get("result", {}).get("value") == 2)
        check("eval can await", client.tool("eval", code="await tree.process_frame\nreturn 1")["result"]["value"] == 1)
        check("a compile error is explained", "Expected expression" in client.tool("eval", code="return 1 +").get("failed", ""))
        crashed = client.tool("eval", code="var n: Node = null\nreturn n.name")
        check("a runtime error is reported", any(e["type"] == "script_error" for e in crashed.get("errors", [])))
        check("the tree finds nodes by class",
              "/root/Demo/Player" in client.tool("tree", filter="CharacterBody3D")["text"])
        perf = client.tool("perf", frames=60)["result"]
        check("perf measures", perf["frame_ms"]["p50"] > 0 and perf["draw_calls"]["p50"] > 0)
        client.tool("eval", code=SIX_MS_OF_WORK)
        busy = client.tool("perf", frames=60)["result"]
        client.tool("eval", code="tree.physics_frame.disconnect(Engine.get_meta(&'busy'))")
        check("perf tells the game's own work from waiting",
              5.9 < busy["main_ms"]["p50"] < 12.0 and perf["main_ms"]["p50"] < 3.0
              and ("warning" not in busy or busy["gpu_ms"]["p50"] == 0.0), [perf, busy])
        check("saving a scenario needs a clean name", "failed" in client.tool("save_scenario", name="../x"))

        check_scenarios(client, project, check, value)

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
              240 <= value("scene.ticks") - ticks <= 320 and 1.8 < time.monotonic() - began < 3.0)
        client.tool("act", steps=[{"seconds": 0.5, "look": [300, 0]}])
        check("mouse look works online", abs(value("scene.yaw_deg") - 30.0) < 0.01)
        limits = "[Engine.max_fps, DisplayServer.window_get_vsync_mode()]"
        before = value(limits)
        perf = client.tool("perf", frames=60)["result"]
        check("perf ignores the game's frame limit", perf["frame_ms"]["p50"] < 25.0)
        check("perf puts the game's limits back", before[0] == 30 and value(limits) == before)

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
