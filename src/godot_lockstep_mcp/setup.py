"""init: connects a Godot project to an MCP client. Adds to files that exist and never replaces what is not ours."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .project import CONFIG_NAME, GameError, load_project

SERVER_NAME = "godot-lockstep"
REPOSITORY = "https://github.com/barisatay0/godot-lockstep-mcp"
CLIENTS = {
    "claude": (".mcp.json", "mcpServers"),
    "cursor": (".cursor/mcp.json", "mcpServers"),
    "vscode": (".vscode/mcp.json", "servers"),
    "gemini": (".gemini/settings.json", "mcpServers"),
    "roo": (".roo/mcp.json", "mcpServers"),
    "windsurf": (".windsurf/mcp.json", "mcpServers"),
}
"""Client: its settings file in a project, and the key that holds the servers."""
PROBE_PATH = "tools/lockstep_probe.gd"
_NETWORK = re.compile(r"\b(WebSocketPeer|ENetMultiplayerPeer|WebSocketMultiplayerPeer|WebRTC\w+Peer|SteamMultiplayerPeer|"
                      r"StreamPeerTCP|PacketPeerUDP)\b")


def server_entry(is_local: bool) -> dict[str, Any]:
    if not is_local:
        source = f"git+{REPOSITORY}@v{__version__}"
        return {"command": "uvx", "args": ["--from", source, "godot-lockstep-mcp"]}
    package = Path(__file__).resolve().parent
    return {"command": sys.executable, "args": ["-m", package.name],
            "env": {"PYTHONPATH": package.parent.as_posix()}}


def uses_network(root: Path) -> bool:
    """Whether the game's own scripts talk to a server. Addons and hidden folders do not count."""
    for folder, names, files in os.walk(root):
        names[:] = [name for name in names if not name.startswith(".") and name != "addons"]
        for name in files:
            if name.endswith(".gd") and _NETWORK.search(Path(folder, name).read_text(encoding="utf-8", errors="replace")):
                return True
    return False


def _read(path: Path, is_local: bool = False) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        content = json.loads(path.read_text(encoding="utf-8-sig") or "{}")
    except json.JSONDecodeError as error:
        raise GameError(f"{path} is not plain JSON ({error}), so it was left alone. Add this server yourself:\n"
                        + json.dumps({SERVER_NAME: server_entry(is_local)}, indent=2)) from error
    if not isinstance(content, dict):
        raise GameError(f"{path} does not hold an object, so it was left alone")
    return content


def _write(path: Path, content: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(content, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def connect(root: Path, client: str, is_local: bool) -> str:
    """Puts the server into the client's settings; what somebody added to its env stays."""
    name, key = CLIENTS[client]
    settings = _read(root / name, is_local)
    servers = settings.setdefault(key, {})
    if not isinstance(servers, dict):
        raise GameError(f"{name}: '{key}' does not hold an object, so it was left alone")
    before, entry = servers.get(SERVER_NAME), server_entry(is_local)
    kept = {k: v for k, v in (before or {}).get("env", {}).items() if k != "PYTHONPATH"}
    if kept or "env" in entry:
        entry["env"] = kept | entry.get("env", {})
    if before == entry:
        return f"{name} is up to date"
    servers[SERVER_NAME] = entry
    _write(root / name, settings)
    return f"{name}: {'updated' if before else 'added'} the server {SERVER_NAME}"


def set_up(root: Path, client: str, mode: str | None, with_probe: bool, is_local: bool) -> None:
    load_project(root)  # Reports a broken configuration before anything is written.
    print(connect(root, client, is_local))
    config = _read(root / CONFIG_NAME)
    changed = {}
    if mode:
        changed["mode"] = mode
    if with_probe and not config.get("probe"):
        probe = root / PROBE_PATH
        if not probe.exists():
            probe.parent.mkdir(parents=True, exist_ok=True)
            probe.write_bytes((Path(__file__).resolve().parent / "templates" / "probe.gd").read_bytes())
            print(f"{PROBE_PATH}: added; change it to describe your game")
        changed["probe"] = f"res://{PROBE_PATH}"
    if changed:
        _write(root / CONFIG_NAME, config | changed)
        print(f"{CONFIG_NAME}: {', '.join(f'{k} = {v}' for k, v in changed.items())}")
    if not mode and "mode" not in config and uses_network(root):
        print("The game seems to use the network. If a server drops players that stand still, run init again with --mode online.")
    print("Now restart your MCP client in this folder and allow the server. To check that everything is there, run this with doctor.")
