"""One running game: starts Godot with the bridge, talks to it, and makes sure it ends.

The game connects to us (it opens no port), proves itself with a one-time token and gets its own user://
folder, so real saves and settings are out of reach.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from .project import MODES, GameError, Project, find_godot, find_project, load_project
from .scenario import Recorder
from .workshop import _IMPORTED, import_state, run_job

HOST_SCENE = Path(__file__).resolve().parent / "bridge" / "host.tscn"
ENV_PREFIX = "GODOT_LOCKSTEP_"
SHADER_CACHES = ("shader_cache", "vulkan", "metal", "d3d12")
CONNECT_TIMEOUT_S = 60.0
QUIT_TIMEOUT_S = 10.0
IMPORT_TIMEOUT_S = 600.0
LOG_LINES = 2000


def profile_environment(profile: Path) -> dict[str, str]:
    """What makes Godot keep user:// inside the profile. Every system looks at something else."""
    if os.name == "nt":
        return {"APPDATA": str(profile)}
    if sys.platform == "darwin":
        return {"HOME": str(profile)}
    return {"XDG_DATA_HOME": str(profile), "XDG_CONFIG_HOME": str(profile / "config")}


def clear_profile(profile: Path) -> None:
    """Deletes the test profile's saves and settings. Shader caches stay: they only cost time."""
    for entry in sorted(profile.rglob("*"), reverse=True):  # Children before their folders.
        if any(part in SHADER_CACHES for part in entry.relative_to(profile).parts):
            continue
        if entry.is_dir() and not entry.is_symlink():
            try:
                entry.rmdir()
            except OSError:
                pass  # Still holds a shader cache.
            continue
        # Windows lets go of a closed game's files a moment after it ended.
        for wait_s in (0.1, 0.3, 0.6, 1.0, 2.0, None):
            try:
                entry.unlink()
                break
            except OSError as error:
                if wait_s is None:
                    raise GameError(f"could not clear the test profile: {error}") from error
                time.sleep(wait_s)


def _kill(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _needs_initial_import(root: Path) -> bool:
    """True if an already-imported project has assets or class_name scripts newer than Godot's cache."""
    cache = next((root / folder / "global_script_class_cache.cfg" for folder in (".godot", "godot")
                  if (root / folder / "global_script_class_cache.cfg").is_file()), None)
    if cache is None:
        return True
    cache_mtime = cache.stat().st_mtime_ns
    folders = [str(root)]
    while folders:
        try:
            entries = list(os.scandir(folders.pop()))
        except OSError:
            continue
        if any(entry.name == ".gdignore" for entry in entries):
            continue
        names = {entry.name for entry in entries}
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                if not entry.name.startswith("."):
                    folders.append(entry.path)
                continue
            ending = os.path.splitext(entry.name)[1].lower()
            if ending in _IMPORTED and ending != ".import":
                if f"{entry.name}.import" not in names:
                    return True
                try:
                    if entry.stat().st_mtime_ns > os.stat(entry.path + ".import").st_mtime_ns:
                        return True
                except OSError:
                    continue
            elif ending == ".gd":
                try:
                    if entry.stat().st_mtime_ns > cache_mtime:
                        with open(entry.path, "rb") as file:
                            if b"class_name" in file.read():
                                return True
                except OSError:
                    continue
    return False


class GameSession:
    def __init__(self, start_folder: Path, profile: str = "profile") -> None:
        """profile: name of the user:// folder; scenarios use their own, so they never clear the agent's."""
        self._start_folder = start_folder
        self._profile_name = profile
        self.recorder = Recorder()
        self.mode = MODES[0]
        self.project = Project(start_folder)
        self._process: subprocess.Popen[str] | None = None
        self._log_thread: threading.Thread | None = None
        self._socket: socket.socket | None = None
        self._received = b""
        self._game_pid = 0
        self._next_id = 0
        self._shots = 0
        self.fps = 60
        self.speed: float = 2.0
        self.log: deque[str] = deque(maxlen=LOG_LINES)

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None and self._socket is not None

    # ── Start and stop ──────────────────────────────────────────────────────

    def start(self, scene: str, *, mode: str = "", renderer: str = "", size: tuple[int, int] = (1280, 720),
              fresh: bool = False, reimport: bool = False, game_args: list[str] | None = None,
              seed: int | None = None) -> bool:
        """Starts the game. Returns whether a project that Godot had never seen was imported first."""
        self.stop()
        self.project = project = load_project(find_project(self._start_folder))
        self.mode = mode = mode or project.mode
        scene = project.resolve_scene(scene)
        godot = find_godot()
        profile = self.work_dir() / self._profile_name
        profile.mkdir(parents=True, exist_ok=True)
        if fresh:
            clear_profile(profile)
        self.log.clear()
        is_new = not project.was_imported
        if reimport:
            self._import(godot, strict=True)
        else:
            self._import_if_due(godot)
        token = secrets.token_hex(16)
        with socket.create_server(("127.0.0.1", 0)) as listener:
            command = [str(godot), "--path", str(project.root), "--windowed", "--resolution", f"{size[0]}x{size[1]}",
                       "--disable-vsync"]
            if mode == "stepped":
                command += ["--fixed-fps", str(project.ticks_per_second)]
            if renderer:
                command += ["--rendering-method", renderer]
            command.append(HOST_SCENE.as_posix())
            if game_args:
                command += ["--", *game_args]
            environment = os.environ | profile_environment(profile) | {
                ENV_PREFIX + "PORT": str(listener.getsockname()[1]), ENV_PREFIX + "TOKEN": token,
                ENV_PREFIX + "MODE": mode, ENV_PREFIX + "SCENE": scene, ENV_PREFIX + "PROBE": project.probe,
            }
            if seed is not None:
                environment[ENV_PREFIX + "SEED"] = str(int(seed))
            popen_kwargs: dict[str, Any] = {"start_new_session": True} if os.name != "nt" else {}
            self._process = subprocess.Popen(command, cwd=project.root, env=environment, stdin=subprocess.DEVNULL,
                                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                             encoding="utf-8", errors="replace", **popen_kwargs)
            self._log_thread = threading.Thread(target=self._read_log, args=(self._process,), daemon=True)
            self._log_thread.start()
            try:
                self._accept(listener, token, profile)
            except GameError:
                self.stop()
                raise
        return is_new

    def open_project(self) -> Project:
        self.project = load_project(find_project(self._start_folder))
        return self.project

    def move_to(self, folder: Path) -> None:
        """Works on another project from now on."""
        self.stop()
        self._start_folder = folder
        self.open_project()

    @property
    def start_folder(self) -> Path:
        return self._start_folder

    def job(self, method: str, **arguments: Any) -> dict[str, Any]:
        """Runs a job of the workshop on the project, whether or not the game runs."""
        project = self.open_project()
        self._import_if_due(find_godot())
        profile = self.work_dir() / "workshop-profile"
        profile.mkdir(parents=True, exist_ok=True)
        return run_job(project.root, profile_environment(profile), method, **arguments)

    def _import_if_due(self, godot: Path) -> None:
        """New assets and class names are unknown to a running game until Godot has imported them."""
        now, stamp = import_state(self.project.root), self.work_dir() / "imported"
        known = stamp.read_text(encoding="utf-8") if stamp.is_file() else ""
        if not self.project.was_imported or (known and known != now) or (not known and _needs_initial_import(self.project.root)):
            self._import(godot, strict=False)
        elif known:
            return
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(now, encoding="utf-8")

    def _import(self, godot: Path, strict: bool) -> None:
        """Runs Godot's import. Script errors only count when strict: the game reports them itself when it starts."""
        command = [str(godot), "--headless", "--path", str(self.project.root), "--import"]
        for _attempt in range(2):  # A first import can crash in the engine and work the second time.
            done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  stdin=subprocess.DEVNULL, timeout=IMPORT_TIMEOUT_S)
            if done.returncode == 0:
                break
        bad = [line for line in (done.stdout + done.stderr).splitlines()
               if any(mark in line for mark in ("SCRIPT ERROR", "Parse Error", "SHADER ERROR"))]
        if done.returncode != 0 or (strict and bad):
            raise GameError(f"import failed (exit {done.returncode}):\n" + "\n".join(bad[:20]))

    def _accept(self, listener: socket.socket, token: str, profile: Path) -> None:
        listener.settimeout(0.25)
        deadline = time.monotonic() + CONNECT_TIMEOUT_S
        while time.monotonic() < deadline:
            if self._process is None or self._process.poll() is not None:
                raise GameError("Godot ended before it was ready:\n" + self.tail(30))
            if any("Failed to load script" in line and "host.gd" in line for line in list(self.log)):
                raise GameError("the bridge does not load:\n" + self.tail(30))
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            self._socket, self._received = connection, b""
            try:
                hello = self._read_message(5.0)
            except GameError:
                hello = {}
            if secrets.compare_digest(str(hello.get("hello", "")), token):
                self._game_pid = int(hello.get("pid", 0))
                user_dir = Path(str(hello.get("user_dir", "")))
                if not user_dir.resolve().is_relative_to(profile.resolve()):
                    raise GameError(f"user:// is {user_dir}, outside the test profile; stopped to protect real saves")
                self.fps = int(hello.get("fps", self.project.ticks_per_second))
                return
            connection.close()  # Somebody else on this machine; keep waiting for the game.
            self._socket = None
        raise GameError("the game did not connect:\n" + self.tail(30))

    def stop(self) -> None:
        process, connection, log_thread = self._process, self._socket, self._log_thread
        if process is not None and process.poll() is None:
            if connection is not None:
                try:
                    self.request("quit", timeout=5.0)
                except GameError:
                    pass
            if self._socket is not None:
                self._socket.close()
            try:
                process.wait(QUIT_TIMEOUT_S if connection is not None else 0.1)
            except subprocess.TimeoutExpired:
                # Our own processes only: the console wrapper and the game behind it.
                for pid in {self._game_pid, process.pid} - {0}:
                    _kill(pid)
                try:
                    process.wait(1.0)
                except subprocess.TimeoutExpired:
                    pass
        elif connection is not None:
            connection.close()
        if log_thread is not None:
            log_thread.join(timeout=1.0)
        self._process, self._socket, self._game_pid, self._log_thread = None, None, 0, None

    # ── Talking to the game ─────────────────────────────────────────────────

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 120.0) -> dict[str, Any]:
        """Runs one bridge command; returns {result, errors?}. Raises GameError when it failed."""
        if not self.is_running or self._socket is None:
            hint = "\nLast output:\n" + self.tail(20) if self.log else ""
            raise GameError("the game is not running; use start first" + hint)
        self._next_id += 1
        line = json.dumps({"id": self._next_id, "method": method, "params": params or {}})
        try:
            self._socket.sendall(line.encode() + b"\n")
            answer = self._read_message(timeout)
            while answer.get("id") != self._next_id:  # Late answer to a request that timed out.
                answer = self._read_message(timeout)
        except OSError as error:
            raise GameError(f"the game is gone ({error}):\n{self.tail(30)}") from error
        if "error" in answer:
            text = str(answer["error"])
            if answer.get("errors"):
                text += "\n" + json.dumps(answer["errors"], ensure_ascii=False, indent=1)
            raise GameError(text, answer.get("record"))
        return answer

    def _read_message(self, timeout: float) -> dict[str, Any]:
        assert self._socket is not None
        deadline = time.monotonic() + timeout
        while b"\n" not in self._received:
            left = deadline - time.monotonic()
            if left <= 0:
                raise GameError(f"no answer from the game within {timeout:.0f} s:\n{self.tail(15)}")
            self._socket.settimeout(left)
            try:
                data = self._socket.recv(65536)
            except TimeoutError:
                continue
            if not data:
                raise GameError("the game closed the connection:\n" + self.tail(30))
            self._received += data
        line, self._received = self._received.split(b"\n", 1)
        try:
            message = json.loads(line)
        except json.JSONDecodeError as error:
            raise GameError(f"unreadable answer from the game: {error}") from error
        return message if isinstance(message, dict) else {}

    def work_dir(self) -> Path:
        """Outside the project, one per project."""
        key = hashlib.sha256(str(self.project.root).encode()).hexdigest()[:12]
        return Path(tempfile.gettempdir()).resolve() / "godot-lockstep-mcp" / f"{self.project.root.name}-{key}"

    def new_shot_path(self, suffix: str) -> Path:
        folder = self.work_dir() / "shots"
        folder.mkdir(parents=True, exist_ok=True)
        self._shots += 1
        return folder / f"shot_{os.getpid()}_{self._shots:04d}{suffix}"

    # ── Output ──────────────────────────────────────────────────────────────

    def _read_log(self, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        try:
            for line in process.stdout:
                self.log.append(line.rstrip())
        except (OSError, ValueError):
            pass

    def tail(self, count: int) -> str:
        return "\n".join(list(self.log)[-count:])
