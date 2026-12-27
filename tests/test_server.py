"""Tests for the MCP server without Godot: protocol, argument checks and the game connection (a fake game).

    python tests/test_server.py
"""
from __future__ import annotations

import io
import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from godot_lockstep_mcp import server, tools  # noqa: E402
from godot_lockstep_mcp.project import GameError, find_project, load_project  # noqa: E402
from godot_lockstep_mcp.session import GameSession, clear_profile  # noqa: E402

DEMO = Path(__file__).resolve().parent / "demo_project"


class FakeProcess:
    """A process that runs until it is told otherwise."""
    pid = 0
    returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, _timeout: float) -> int:
        self.returncode = 0
        return 0


def connected_session(test: unittest.TestCase, answers: list[Any]) -> tuple[GameSession, list[dict[str, Any]]]:
    """A session whose game replies with the given messages, one per request; None closes the connection."""
    ours, theirs = socket.socketpair()
    session, seen = GameSession(DEMO), []
    session._process, session._socket = FakeProcess(), ours  # type: ignore[assignment]

    def play() -> None:
        with theirs, theirs.makefile("rb") as lines:
            for answer in answers:
                request = json.loads(lines.readline())
                seen.append(request)
                if answer is None:
                    return
                for message in answer if isinstance(answer, list) else [answer]:
                    theirs.sendall((json.dumps({"id": request["id"]} | message) + "\n").encode())
            lines.readline()

    threading.Thread(target=play, daemon=True).start()
    test.addCleanup(ours.close)
    return session, seen


# Windows sometimes loses a local connection attempt; socketpair() would wait for it forever.
socket.setdefaulttimeout(10.0)


class ProtocolTest(unittest.TestCase):
    def ask(self, *messages: Any) -> list[dict[str, Any]]:
        sink = io.StringIO()
        lines = [message if isinstance(message, str) else json.dumps(message) for message in messages]
        server.serve(GameSession(DEMO), io.StringIO("\n".join(lines) + "\n"), sink)
        return [json.loads(line) for line in sink.getvalue().splitlines()]

    def test_handshake_and_list(self) -> None:
        replies = self.ask(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "ping"})
        self.assertEqual([reply["id"] for reply in replies], [1, 2, 3])
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual({tool["name"] for tool in replies[1]["result"]["tools"]}, set(tools._HANDLERS))

    def test_unknown_version_gets_ours(self) -> None:
        reply = self.ask({"id": 1, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}})[0]
        self.assertEqual(reply["result"]["protocolVersion"], server.PROTOCOL_VERSIONS[0])

    def test_bad_messages_do_not_end_the_server(self) -> None:
        replies = self.ask("{nonsense", [1], {"id": 5, "method": "nope"},
                           {"id": 6, "method": "tools/call", "params": {"name": "nope"}}, {"id": 7, "method": "ping"})
        self.assertEqual([reply.get("error", {}).get("code") for reply in replies],
                         [server.PARSE_ERROR, server.INVALID_REQUEST, server.METHOD_NOT_FOUND, server.INVALID_PARAMS, None])

    def test_tool_errors_are_results(self) -> None:
        for name, arguments in (("state", {}), ("act", {}), ("act", {"stepz": []}), ("click", {}),
                                ("eval", {"code": "1", "expression": "1"}), ("start", {"scene": "nowhere"})):
            reply = self.ask({"id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}})[0]
            self.assertTrue(reply["result"]["isError"], name)


class GameConnectionTest(unittest.TestCase):
    def test_act_turns_seconds_into_frames(self) -> None:
        session, seen = connected_session(self, [{"result": {}, "errors": [{"message": "boom"}]}])
        reply = tools.call_tool(session, "act", {"steps": [{"seconds": 1.5, "hold": {"throttle": 0.5}}, {}],
                                                     "until": "true"})
        self.assertEqual([step["frames"] for step in seen[0]["params"]["steps"]], [90, 6])
        self.assertEqual(json.loads(reply[0]["text"])["errors"][0]["message"], "boom")

    def test_act_steps_can_click_and_wait(self) -> None:
        session, seen = connected_session(self, [{"result": {}}])
        tools.call_tool(session, "act", {"steps": [{"click": "Play", "within": 2}, {"text": "Ada"}, {"until": "won", "seconds": 3}]})
        self.assertEqual(seen[0]["params"]["steps"], [
            {"click": "Play", "frames": 21, "within_frames": 120}, {"text": "Ada", "frames": 6}, {"until": "won", "frames": 180}])
        for steps in ([{"clik": "Play"}], ["Play"]):
            with self.assertRaisesRegex(GameError, "step 1"):
                tools.call_tool(session, "act", {"steps": steps})

    def test_lines_are_not_wrapped_in_json(self) -> None:
        session, _ = connected_session(self, [{"result": {"controls": ['#1 Button "Play"', "#2 Label"], "canvas": [1, 2]},
                                               "errors": [{"message": "boom"}]}])
        lines = tools.call_tool(session, "ui", {})[0]["text"].splitlines()
        self.assertEqual(lines[:2], ['#1 Button "Play"', "#2 Label"])
        self.assertEqual(json.loads(lines[2]), {"canvas": [1, 2], "errors": [{"message": "boom"}]})

    def test_what_is_for_the_recorder_does_not_reach_the_agent(self) -> None:
        session, _ = connected_session(self, [{"result": {"hit": "x"}, "record": {"click": "Play"}}])
        self.assertEqual(json.loads(tools.call_tool(session, "click", {"target": "#1"})[0]["text"]), {"result": {"hit": "x"}})

    def test_too_long_act_is_refused(self) -> None:
        session, seen = connected_session(self, [])
        with self.assertRaises(GameError):
            tools.call_tool(session, "act", {"steps": [{"seconds": 9999}]})
        self.assertEqual(seen, [])

    def test_late_answer_is_skipped(self) -> None:
        session, _ = connected_session(self, [[{"id": 0, "result": "old"}, {"result": "new"}]])
        self.assertEqual(session.request("state")["result"], "new")

    def test_crash_is_reported_with_the_log(self) -> None:
        session, _ = connected_session(self, [None])
        session.log.append("Parse Error: last words")
        with self.assertRaisesRegex(GameError, "last words"):
            session.request("state")

    def test_game_error_carries_script_errors(self) -> None:
        session, _ = connected_session(self, [{"error": "does not compile", "errors": [{"message": "Expected )"}]}])
        with self.assertRaisesRegex(GameError, r"Expected \)"):
            session.request("eval")

    def test_stranger_with_a_wrong_token_is_turned_away(self) -> None:
        session = GameSession(DEMO)
        session._process = FakeProcess()  # type: ignore[assignment]
        with socket.create_server(("127.0.0.1", 0)) as listener:
            stranger = socket.create_connection(listener.getsockname())
            stranger.sendall(b'{"hello": "guess"}\n')
            game = socket.create_connection(listener.getsockname())
            profile = Path(tempfile.gettempdir()) / "profile"
            hello = {"hello": "secret", "pid": 42, "fps": 120, "user_dir": str(profile / "game")}
            game.sendall(json.dumps(hello).encode() + b"\n")
            session._accept(listener, "secret", profile)
            self.assertEqual(session.fps, 120)
            self.assertEqual(session._game_pid, 42)
            session._socket.close()
            stranger.close()
            game.close()


class HelperTest(unittest.TestCase):
    def test_script_body_uses_tabs(self) -> None:
        code = "\n    for i in 3:\n        print(i)\n\n    return 1\n"
        self.assertEqual(tools.to_script_body(code), "\tfor i in 3:\n\t\tprint(i)\n\n\treturn 1")
        self.assertEqual(tools.to_script_body("if a:\n\treturn 1"), "\tif a:\n\t\treturn 1")

    def test_save_as_stays_in_the_project_and_never_overwrites(self) -> None:
        for name in ("../x.png", "/x.png", "notes.txt", "project.godot"):
            with self.assertRaises(GameError):
                tools._keep_path(DEMO, name)
        self.assertEqual(tools._keep_path(DEMO, "shots/new.png").parent, DEMO / "shots")

    def test_project_is_found_from_a_subfolder(self) -> None:
        self.assertEqual(find_project(DEMO / "deep" / "er"), DEMO)
        with self.assertRaises(GameError):
            find_project(DEMO.parent.parent)

    def test_project_settings_and_config(self) -> None:
        self.assertEqual(load_project(DEMO).ticks_per_second, 120)
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "project.godot").write_text("config_version=5\n", encoding="utf-8")
            (root / "a.tscn").touch()
            config = root / "godot_lockstep.json"
            config.write_text('{"scenes": {"a": "res://a.tscn", "gone": "res://b.tscn"}}', encoding="utf-8")
            project = load_project(root)
            self.assertEqual((project.ticks_per_second, project.resolve_scene("a")), (60, "res://a.tscn"))
            for scene in ("gone", "nowhere"):
                with self.assertRaises(GameError):
                    project.resolve_scene(scene)
            self.assertEqual(project.mode, "stepped")
            config.write_text('{"mode": "online"}', encoding="utf-8")
            self.assertEqual(load_project(root).mode, "online")
            for text in ("{", "[]", '{"mode": "warp"}', '{"mode": []}', '{"scenes": []}'):
                config.write_text(text, encoding="utf-8")
                with self.assertRaises(GameError):
                    load_project(root)

    def test_a_fresh_clone_counts_as_not_imported(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "project.godot").touch()
            self.assertFalse(load_project(root).was_imported)
            (root / ".godot").mkdir()
            self.assertFalse(load_project(root).was_imported)
            (root / ".godot" / "global_script_class_cache.cfg").touch()
            self.assertTrue(load_project(root).was_imported)

    def test_import_is_tried_twice_and_script_errors_count_only_when_asked_for(self) -> None:
        crash, bad, good = (SimpleNamespace(returncode=code, stdout=text, stderr="")
                            for code, text in ((3, ""), (0, "SCRIPT ERROR: oops"), (0, "")))
        for results, strict, fails in (([crash, good], True, False), ([crash, crash], False, True),
                                       ([bad], False, False), ([bad], True, True)):
            with mock.patch("godot_lockstep_mcp.session.subprocess.run", side_effect=results) as run:
                if fails:
                    with self.assertRaises(GameError):
                        GameSession(DEMO)._import(Path("godot"), strict)
                else:
                    GameSession(DEMO)._import(Path("godot"), strict)
                self.assertEqual(run.call_count, len(results))

    def test_clearing_the_profile_keeps_shader_caches(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            profile = Path(name)
            for file in ("Godot/app_userdata/x/saves/1.json", "Godot/app_userdata/x/shader_cache/a.bin"):
                (profile / file).parent.mkdir(parents=True, exist_ok=True)
                (profile / file).touch()
            clear_profile(profile)
            self.assertEqual([path.name for path in profile.rglob("*") if path.is_file()], ["a.bin"])


if __name__ == "__main__":
    unittest.main()
