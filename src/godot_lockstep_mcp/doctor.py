"""doctor: says what is missing before an agent trips over it."""
from __future__ import annotations

import os
import platform
import re
import sys
from functools import partial
from pathlib import Path
from typing import Callable

from . import __version__
from .project import CONFIG_NAME, GameError, Project, find_godot, find_project, godot_version, load_project
from .session import GameSession
from .setup import CLIENTS, SERVER_NAME, uses_network
from .tools import run_tool

OLDEST_GODOT = (4, 5)
OK, WARN, FAIL = "ok  ", "warn", "FAIL"


def examine(start_folder: Path, play: bool) -> bool:
    """Prints one line per finding. False if something keeps the server from working."""
    failed = False

    def say(mark: str, text: str) -> None:
        nonlocal failed
        failed |= mark == FAIL
        print(f"{mark}  {text}")

    def attempt(action: Callable[[], object]) -> object | None:
        try:
            return action()
        except GameError as error:
            say(FAIL, str(error))
            return None

    say(OK, f"godot-lockstep-mcp {__version__}, Python {platform.python_version()}, {platform.system()}")
    if godot := attempt(find_godot):
        assert isinstance(godot, Path)
        if version := attempt(lambda: godot_version(godot)):
            number = tuple(int(part) for part in re.findall(r"\d+", str(version))[:2])
            is_enough = number >= OLDEST_GODOT
            say(OK if is_enough else FAIL, f"Godot {version} at {godot}" + ("" if is_enough else "; 4.5 or later is needed"))
        if os.name == "nt" and "console" not in godot.name.lower():
            say(WARN, "this Godot build does not pass the game's output on; point GODOT_PATH to the *_console.exe")
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        say(FAIL, "there is no display; on a build machine use: xvfb-run -a godot-lockstep-mcp ...")

    root = attempt(lambda: find_project(start_folder))
    if root:
        assert isinstance(root, Path)
        _examine_project(root, say, attempt)
        if play and not failed:
            _play(root, say)
    print("\nSomething is missing, see FAIL above." if failed else "\nEverything the server needs is there.")
    return not failed


def _examine_project(root: Path, say: Callable[[str, str], None], attempt: Callable[[Callable[[], object]], object | None]) -> None:
    say(OK, f"project {root}")
    settings = (root / "project.godot").read_text(encoding="utf-8", errors="replace")
    if not re.search(r"^run/main_scene=", settings, re.MULTILINE):
        say(WARN, "the project has no main scene, so start always needs a scene")
    if ticks_match := re.search(r"^common/physics_ticks_per_second=(.*)$", settings, re.MULTILINE):
        raw_ticks = ticks_match.group(1).split(";", 1)[0].strip()
        if not re.fullmatch(r"[0-9]+", raw_ticks) or int(raw_ticks) <= 0:
            say(WARN, f"project.godot sets common/physics_ticks_per_second={raw_ticks!r}; expected a positive integer")
    project = attempt(lambda: load_project(root))
    if isinstance(project, Project):
        for name in project.scenes:
            attempt(partial(project.resolve_scene, name))
        probe = project.probe
        if probe and not (root / probe.removeprefix("res://")).is_file():
            say(FAIL, f"{CONFIG_NAME}: the probe {probe} does not exist")
        if not project.was_imported:
            say(WARN, "Godot has never imported this project; the first start does that and takes longer")
        if project.mode == "stepped" and uses_network(root):
            say(WARN, "the game seems to use the network; if a server drops frozen players, set \"mode\": \"online\" in " + CONFIG_NAME)
    connected = [name for name, _ in CLIENTS.values() if (root / name).is_file()
                 and SERVER_NAME in (root / name).read_text(encoding="utf-8", errors="replace")]
    say(OK if connected else WARN, f"connected in {', '.join(connected)}" if connected
        else "no MCP client of this project knows the server; run this with init")


def _play(root: Path, say: Callable[[str, str], None]) -> None:
    session = GameSession(root, profile="scenario-profile")
    try:
        answer = run_tool(session, "start", {"fresh_profile": True})
        say(OK, "the game starts and answers")
        for error in answer.get("errors", []):
            say(WARN, f"the game reports: {error.get('message')} at {error.get('at')}")
        size = run_tool(session, "screenshot", {})["result"]["image_size"]
        say(OK, f"screenshots work ({size[0]}x{size[1]})")
    except GameError as error:
        say(FAIL, str(error))
    finally:
        session.stop()
