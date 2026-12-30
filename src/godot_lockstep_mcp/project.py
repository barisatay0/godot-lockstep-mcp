"""What the server needs to know about a Godot project, read from its files. Nothing is ever written there."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CONFIG_NAME = "godot_lockstep.json"
DEFAULT_TICKS = 60
MODES = ("stepped", "online", "realtime")


class GameError(Exception):
    """Something the agent should read and can act on."""

    def __init__(self, message: str, record: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.record = record or {}
        """What the bridge has for the scenario recorder, although the command failed."""


@dataclass(frozen=True)
class Project:
    root: Path
    ticks_per_second: int = DEFAULT_TICKS
    scenes: dict[str, str] = field(default_factory=dict)
    """Short names for scenes, from godot_lockstep.json."""
    probe: str = ""
    """res:// path of the script that describes this game, from godot_lockstep.json."""
    mode: str = MODES[0]
    """How the game runs unless start says otherwise, from godot_lockstep.json."""

    @property
    def was_imported(self) -> bool:
        """False in a fresh clone: without Godot's cache no class_name and no texture is known."""
        return any((self.root / folder / "global_script_class_cache.cfg").is_file() for folder in (".godot", "godot"))

    def resolve_scene(self, name: str) -> str:
        """A res:// or uid:// path; empty means the project's main scene."""
        scene = self.scenes.get(name, name)
        if scene and not scene.startswith(("res://", "uid://")):
            known = ", ".join(self.scenes) or f"none; define them in {CONFIG_NAME}"
            raise GameError(f"unknown scene '{name}': use a res:// path or a short name ({known})")
        if scene.startswith("res://") and not (self.root / scene.removeprefix("res://")).is_file():
            raise GameError(f"{scene} does not exist in {self.root}")
        return scene


def find_project(start: Path) -> Path:
    for folder in (start, *start.parents):
        if (folder / "project.godot").is_file():
            return folder.resolve()
    below = [file.parent for file in start.glob("*/project.godot")]
    if len(below) == 1:
        return below[0].resolve()
    raise GameError(f"no project.godot in {start} or above it; make one with create_project, pass --project or set GODOT_PROJECT")


def load_project(root: Path) -> Project:
    settings = (root / "project.godot").read_text(encoding="utf-8", errors="replace")
    ticks = re.search(r"^common/physics_ticks_per_second=(\d+)", settings, re.MULTILINE)
    config: dict[str, object] = {}
    if (root / CONFIG_NAME).is_file():
        try:
            config = json.loads((root / CONFIG_NAME).read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise GameError(f"{CONFIG_NAME} is not valid JSON: {error}") from error
    if not isinstance(config, dict):
        raise GameError(f"{CONFIG_NAME} must hold an object")
    scenes, probe, mode = config.get("scenes", {}), config.get("probe", ""), config.get("mode", MODES[0])
    if not isinstance(scenes, dict) or not isinstance(probe, str):
        raise GameError(f"{CONFIG_NAME}: 'scenes' must be an object and 'probe' a string")
    if mode not in MODES:
        raise GameError(f"{CONFIG_NAME}: 'mode' must be one of {', '.join(MODES)}")
    return Project(root, max(1, int(ticks.group(1))) if ticks else DEFAULT_TICKS, scenes, probe, str(mode))


def find_godot() -> Path:
    named = os.environ.get("GODOT_PATH")
    if named:
        if Path(named).is_file():
            return Path(named)
        raise GameError(f"GODOT_PATH does not exist: {named}")
    for name in ("godot", "godot4"):
        if found := shutil.which(name):
            return Path(found)
    for folder, pattern in _USUAL_PLACES:
        # The newest version first.
        found_here = sorted((p for p in Path(os.path.expandvars(folder)).expanduser().glob(pattern) if p.is_file()),
                            key=_version_in, reverse=True)
        if found_here:
            return found_here[0]
    raise GameError("Godot was not found; set GODOT_PATH to the executable (on Windows the *_console.exe)")


# On Windows only the console build passes the game's output on. Folders of other systems simply do not exist.
_USUAL_PLACES = (
    ("%LOCALAPPDATA%/Programs/Godot", "Godot_v*_console.exe"),
    ("%LOCALAPPDATA%/Microsoft/WinGet/Packages", "GodotEngine.GodotEngine*/**/Godot_v*_console.exe"),
    ("~/scoop/apps/godot/current", "*console.exe"),
    ("%ProgramFiles%/Godot", "Godot_v*_console.exe"),
    ("/Applications", "Godot*.app/Contents/MacOS/Godot"),
    ("~/Applications", "Godot*.app/Contents/MacOS/Godot"),
    ("/opt/homebrew/bin", "godot"),
    ("/opt/homebrew/bin", "godot4"),
    ("/usr/local/bin", "godot"),
    ("/usr/local/bin", "godot4"),
    ("~/.local/bin", "Godot_v*_linux*"),
    ("~/.local/bin", "godot"),
    ("~/.local/bin", "godot4"),
    ("~/.local/share/godot", "Godot_v*_linux*"),
    ("~/bin", "Godot_v*_linux*"),
    ("~/bin", "godot"),
    ("~/bin", "godot4"),
    ("/opt/godot", "Godot_v*_linux*"),
    ("~/.local/share/Steam/steamapps/common/Godot Engine", "Godot_v*_linux*"),
    ("~/.local/share/Steam/steamapps/common/Godot Engine", "godot.x11*"),
)


def _version_in(path: Path) -> tuple[int, ...]:
    version = re.search(r"v(\d+(?:\.\d+)*)", path.name)
    return tuple(int(number) for number in version[1].split(".")) if version else ()


def godot_version(godot: Path) -> str:
    """For example "4.7.2.stable.official.ed1daf0bf"."""
    try:
        done = subprocess.run([str(godot), "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise GameError(f"{godot} does not run: {error}") from error
    lines = [line for line in done.stdout.splitlines() if re.match(r"\d+\.\d+", line)]
    if not lines:
        raise GameError(f"{godot} does not tell its version")
    return lines[-1].strip()
