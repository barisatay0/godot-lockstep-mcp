"""Makes a tiny game from an empty folder through the real server, plays it and exports it. Needs Godot and a display.

    python tests/make_check.py [platforms to export, such as linux web]

Without platforms, a missing export template only has to be explained.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from live_check import Client

BALL = """class_name Ball
extends Sprite2D

signal landed

const FALL: float = 400.0


func _physics_process(delta: float) -> void:
	if Input.is_action_pressed(&"fall") and position.y < 500.0:
		position.y = minf(position.y + FALL * delta, 500.0)
		if position.y == 500.0:
			landed.emit()
"""
MAKE_SOUND = """
var wav = AudioStreamWAV.new()
wav.mix_rate = 8000
var data = PackedByteArray()
for i in 2400:
    data.append(60 if i % 20 < 10 else 196)
wav.data = data
save(wav, "res://made/thud.tres")
var picture = Image.create_empty(32, 32, false, Image.FORMAT_RGB8)
picture.fill(Color.ORANGE)
picture.save_png("res://made/ball.png")
add_input("fall", ["Space", "mouse:left", "joy:0", "axis:1+"])
"""
MAKE_BALL = """
var ball = Ball.new()
ball.texture = load("res://made/ball.png")
save_scene(ball, "res://made/ball.tscn")
"""
MAKE_MAIN = """
var main = Node2D.new()
main.name = "Main"
var ball = instance("res://made/ball.tscn")
ball.name = "Ball"
ball.position = Vector2(300, 100)
main.add_child(ball)
var thud = AudioStreamPlayer.new()
thud.name = "Thud"
thud.stream = load("res://made/thud.tres")
main.add_child(thud)
ball.landed.connect(thud.play, CONNECT_PERSIST)
main.add_child(Label.new())
save_scene(main, "res://main.tscn")
"""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    platforms = sys.argv[1:]
    failures: list[str] = []

    def check(what: str, passed: bool, details: Any = "") -> None:
        print(("ok   " if passed else "FAIL ") + what)
        if not passed:
            failures.append(what)
            if "GITHUB_ACTIONS" in os.environ:
                print(f"::error::{what} {str(details)[:1500]}")

    start = Path(tempfile.gettempdir()).resolve() / "godot-lockstep-mcp" / "make-check"
    if start.exists():
        shutil.rmtree(start)
    start.mkdir(parents=True)
    root = start / "drop"
    client = Client(start)
    try:
        client.tool("create_project", name="Drop It", folder="drop")
        opened = client.tool("start")
        check("a new project starts", "failed" not in opened and "errors" not in opened, opened)
        client.tool("stop")

        check("docs know this Godot", "func start(time_sec: float" in client.tool("docs", query="Timer.start").get("text", ""))
        (root / "ball.gd").write_text(BALL.replace("minf(", "minn("), encoding="utf-8")
        broken = client.tool("check_project")
        check("check_project finds the broken script and line",
              broken["result"]["broken"] == ["res://ball.gd"] and any("ball.gd:11" in e["at"] for e in broken["errors"]), broken)
        (root / "ball.gd").write_text(BALL, encoding="utf-8")
        check("the repaired project is fine", "errors" not in client.tool("check_project"))

        for code in (MAKE_SOUND, MAKE_BALL, MAKE_MAIN):  # The second needs the picture imported, the third the scene.
            built = client.tool("build", code=code)
            check("build saves without errors", "failed" not in built and "errors" not in built, built)
        scene = (root / "main.tscn").read_text(encoding="utf-8")
        check("an instance stays an instance", "instance=ExtResource" in scene and "@" not in scene, scene)
        client.tool("build", code='var main = open_scene("res://main.tscn")\nmain.get_node("Ball").position.x = 640\n'
                                  'save_scene(main, "res://main.tscn")')
        check("a scene saved again keeps its id",
              (root / "main.tscn").read_text(encoding="utf-8").splitlines()[0].split("uid=")[1] == scene.splitlines()[0].split("uid=")[1])
        check("code that does not compile is explained", "Expected" in client.tool("build", code="return 1 +").get("failed", ""))

        started = client.tool("start", fresh_profile=True)
        check("the made game starts", "failed" not in started and "errors" not in started, started)
        played = client.tool("act", steps=[{"hold": {"fall": 1}, "seconds": 1.5}], film=6)
        check("the made game plays", client.tool("eval", expression='scene.get_node("Ball").position')["result"]["value"] == [640, 500])
        check("film shows several moments", played["image"][:2] == b"\xff\xd8" and 3 <= len(played["result"]["film_seconds"]) <= 6, played["result"])
        check("the sound was noticed", played["result"].get("sounds", {}).get("started") == {"Thud (thud.tres)": 1}, played["result"])
        client.tool("stop")

        if not platforms:
            exported = client.tool("export")
            check("export works or says what is missing",
                  "result" in exported or "Manage Export Templates" in exported.get("failed", ""), exported)
        for platform in platforms:
            exported = client.tool("export", platform=platform)
            check(f"export for {platform}", "result" in exported and (root / exported["result"]["exported"]).is_file(), exported)
        if "linux" in platforms and sys.platform == "linux":
            game = subprocess.run([str(root / "build/linux/Drop_It.x86_64"), "--headless", "--quit-after", "60"], capture_output=True, text=True,
                                  timeout=60)
            check("the exported game runs", game.returncode == 0 and "ERROR" not in game.stdout + game.stderr,
                  game.stdout + game.stderr)
        check("the export is not imported into the project", not list((root / "build").rglob("*.import")))
    finally:
        client.close()
    shutil.rmtree(start, ignore_errors=True)
    print("MAKE CHECK " + ("PASSED" if not failures else f"FAILED: {failures}"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
