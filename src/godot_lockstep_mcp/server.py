"""MCP server that lets an AI agent play, look into and measure the running game.

Speaks MCP over stdio, one JSON-RPC message per line. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from .project import GameError
from .session import GameSession
from .tools import INSTRUCTIONS, TOOLS, call_tool

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602


class RpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def _initialize(params: dict[str, Any]) -> dict[str, Any]:
    asked = params.get("protocolVersion")
    return {
        "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
        "capabilities": {"tools": {}},
        "serverInfo": {"name": "godot-lockstep", "version": __version__},
        "instructions": INSTRUCTIONS,
    }


def _call(session: GameSession, params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    if name not in {tool["name"] for tool in TOOLS}:
        raise RpcError(INVALID_PARAMS, f"unknown tool: {name}")
    try:
        return {"content": call_tool(session, name, params.get("arguments") or {}), "isError": False}
    except GameError as error:
        return {"content": [{"type": "text", "text": str(error)}], "isError": True}
    except Exception:  # A broken tool must not take the server (and the game) down.
        return {"content": [{"type": "text", "text": traceback.format_exc()}], "isError": True}


def handle(session: GameSession, message: Any) -> dict[str, Any] | None:
    """The answer to one JSON-RPC message, or None for a notification."""
    if not isinstance(message, dict) or not isinstance(message.get("method"), str):
        if isinstance(message, dict) and ("result" in message or "error" in message):
            return None
        return _error(None, INVALID_REQUEST, "not a JSON-RPC request")
    if "id" not in message:
        return None
    method, params = message["method"], message.get("params") or {}
    try:
        if method == "initialize":
            result: dict[str, Any] = _initialize(params)
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            result = _call(session, params)
        else:
            raise RpcError(METHOD_NOT_FOUND, f"unknown method: {method}")
    except RpcError as error:
        return _error(message["id"], error.code, str(error))
    return {"jsonrpc": "2.0", "id": message["id"], "result": result}


def _error(request_id: Any, code: int, text: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": text}}


def serve(session: GameSession, source: TextIO, sink: TextIO) -> None:
    try:
        for line in source:
            if not line.strip():
                continue
            try:
                answer = handle(session, json.loads(line))
            except json.JSONDecodeError as error:
                answer = _error(None, PARSE_ERROR, str(error))
            if answer is not None:
                sink.write(json.dumps(answer, ensure_ascii=False) + "\n")
                sink.flush()
    finally:
        session.stop()


def main() -> None:
    parser = argparse.ArgumentParser(prog="godot-lockstep-mcp", description=__doc__.splitlines()[0])
    parser.add_argument("--project", type=Path, default=Path(os.environ.get("GODOT_PROJECT") or "."),
                        help="folder of project.godot (default: GODOT_PROJECT, else the current folder or one above)")
    parser.add_argument("--version", action="version", version=__version__)
    arguments = parser.parse_args()
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    serve(GameSession(arguments.project.resolve()), sys.stdin, sys.stdout)


if __name__ == "__main__":
    main()
