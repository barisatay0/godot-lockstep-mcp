"""Tests for the MCP server without Godot: protocol, argument checks and the game connection (a fake game).

    python tests/test_server.py
"""
from __future__ import annotations

import base64
import io
import json
import os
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
from godot_lockstep_mcp.session import ENV_PREFIX, GameSession, _needs_initial_import, clear_profile  # noqa: E402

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

    def test_non_object_params_and_arguments_return_invalid_params(self) -> None:
        replies = self.ask(
            {"id": 1, "method": "tools/call", "params": [1, 2]},
            {"id": 2, "method": "initialize", "params": "bad"},
            {"id": 3, "method": "tools/call", "params": {"name": "state", "arguments": ["bad"]}},
            {"id": 4, "method": "tools/call", "params": {"name": "state", "arguments": 42}},
            {"id": 5, "method": "ping", "params": None},
        )
        self.assertEqual([reply.get("error", {}).get("code") for reply in replies],
                         [server.INVALID_PARAMS, server.INVALID_PARAMS, server.INVALID_PARAMS, server.INVALID_PARAMS, None])
        self.assertIn("params must be an object", replies[0]["error"]["message"])
        self.assertIn("arguments must be an object", replies[2]["error"]["message"])

    def test_tool_annotations_are_complete(self) -> None:
        by_name = {tool["name"]: tool["annotations"] for tool in tools.TOOLS}
        for name, annotations in by_name.items():
            self.assertEqual(set(annotations), {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}, name)
            self.assertFalse(annotations["openWorldHint"], name)
        for name in ("state", "screenshot", "ui", "check", "tree", "docs", "check_project", "logs"):
            self.assertEqual(by_name[name], {"readOnlyHint": True, "destructiveHint": False,
                                             "idempotentHint": True, "openWorldHint": False}, name)
        for name in ("build", "eval", "export", "create_project", "save_scenario"):
            self.assertTrue(by_name[name]["destructiveHint"], name)
            self.assertFalse(by_name[name]["readOnlyHint"], name)
        self.assertTrue(by_name["stop"]["idempotentHint"])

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

    def test_act_forwards_new_input_fields_and_omits_film_path_without_film(self) -> None:
        session, seen = connected_session(self, [{"result": {}}])
        tools.call_tool(session, "act", {"steps": [
            {"hover": "Tooltip", "scroll": -2},
            {"hover_at": [10, 20], "within": 0.5},
            {"click": "Item", "button": "right", "double": True},
            {"drag_from": [1, 2], "drag_to": [30, 40], "button": "middle", "seconds": 0.5},
        ]})
        params = seen[0]["params"]
        self.assertNotIn("film_path", params)
        self.assertEqual(params["steps"], [
            {"hover": "Tooltip", "scroll": -2, "frames": 21, "within_frames": 60},
            {"hover_at": [10, 20], "frames": 21, "within_frames": 30},
            {"click": "Item", "button": "right", "double": True, "frames": 21, "within_frames": 60},
            {"drag_from": [1, 2], "drag_to": [30, 40], "button": "middle", "frames": 30},
        ])

    def test_click_forwards_button_double_hover(self) -> None:
        session, seen = connected_session(self, [{"result": {}}])
        tools.call_tool(session, "click", {"target": "Btn", "button": "right", "double": True, "hover": True})
        self.assertEqual(seen[0]["params"], {
            "click": "Btn", "button": "right", "double": True, "hover": True, "frames": 21, "within_frames": 60,
        })

    def test_act_slow_motion_scales_timeout(self) -> None:
        session = GameSession(DEMO)
        session.speed = 0.25
        with mock.patch.object(session, "request", return_value={"result": {}}) as req:
            tools.run_tool(session, "act", {"steps": [{"seconds": 10}]})
        self.assertAlmostEqual(req.call_args.kwargs["timeout"], 60.0 + (10.0 / 0.25) * 4.0)

    def test_screenshot_single_request_save_as_and_temp_cleanup_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            (root / "project.godot").write_text("config_version=5\n", encoding="utf-8")
            session = GameSession(root)
            session.open_project()

            # When not running, save_as must not create directories in the user's project.
            with self.assertRaisesRegex(GameError, "not running"):
                tools.run_tool(session, "screenshot", {"save_as": "not_created/snap.png"})
            self.assertFalse((root / "not_created").exists())

            session._process = FakeProcess()  # type: ignore[assignment]
            session._socket = object()  # type: ignore[assignment]
            calls: list[dict[str, Any]] = []

            def fake_request(method: str, params: dict[str, Any], **_kw: Any) -> dict[str, Any]:
                calls.append({"method": method, "params": params})
                Path(params["path"]).write_bytes(b"JPEG")
                return {"result": {"path": params["path"], "saved_as": params["save_as"]}}

            with mock.patch.object(session, "request", side_effect=fake_request):
                answer = tools.run_tool(session, "screenshot", {"save_as": "shots/snap.png", "max_width": 640})
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["params"]["save_as"], (root / "shots" / "snap.png").as_posix())
            self.assertEqual(answer["image"], b"JPEG")
            self.assertFalse(Path(calls[0]["params"]["path"]).exists())
            self.assertNotIn("path", answer["result"])
            self.assertEqual(answer["result"]["saved_as"], (root / "shots" / "snap.png").as_posix())

            # Temp file is cleaned up even if request fails after writing it.
            shot_paths: list[Path] = []

            def failing_request(_method: str, params: dict[str, Any], **_kw: Any) -> dict[str, Any]:
                p = Path(params["path"])
                shot_paths.append(p)
                p.write_bytes(b"PARTIAL")
                raise GameError("failed")

            with mock.patch.object(session, "request", side_effect=failing_request):
                with self.assertRaises(GameError):
                    tools.run_tool(session, "screenshot", {})
            self.assertFalse(shot_paths[0].exists())

    def test_call_tool_returns_both_film_and_screenshot_images(self) -> None:
        session = GameSession(DEMO)

        def fake_request(method: str, params: dict[str, Any], **_kw: Any) -> dict[str, Any]:
            if method == "act":
                Path(params["film_path"]).write_bytes(b"FILM")
                return {"result": {}}
            if method == "screenshot":
                Path(params["path"]).write_bytes(b"SHOT")
                return {"result": {"path": params["path"]}}
            raise AssertionError(method)

        with mock.patch.object(session, "request", side_effect=fake_request):
            content = tools.call_tool(session, "act", {"steps": [{"seconds": 0.5}], "film": 4, "screenshot": True})
        self.assertEqual([item["type"] for item in content], ["image", "image", "text"])
        self.assertEqual(base64.b64decode(content[0]["data"]), b"FILM")
        self.assertEqual(base64.b64decode(content[1]["data"]), b"SHOT")

    def test_start_passes_seed_and_updates_speed(self) -> None:
        session = GameSession(DEMO)
        captured_env: dict[str, str] = {}

        def fake_popen(_cmd: list[str], **kwargs: Any) -> FakeProcess:
            captured_env.update(kwargs["env"])
            proc = FakeProcess()
            proc.stdout = io.StringIO("")  # type: ignore[attr-defined]
            return proc

        with mock.patch("godot_lockstep_mcp.session.find_godot", return_value=Path("godot")), \
                mock.patch.object(session, "_import_if_due"), \
                mock.patch("godot_lockstep_mcp.session.subprocess.Popen", side_effect=fake_popen), \
                mock.patch.object(session, "_accept"), \
                mock.patch.object(session, "request", return_value={"result": {}}) as req:
            tools.run_tool(session, "start", {"seed": 12345, "speed": 0.5})
        self.assertEqual(captured_env.get(ENV_PREFIX + "SEED"), "12345")
        self.assertEqual(session.speed, 0.5)
        self.assertEqual(req.call_args.args[:2], ("ready", {"speed": 0.5, "window": (1280, 720)}))
        session.stop()

    def test_input_validation_errors(self) -> None:
        session = GameSession(DEMO)
        bad_calls: list[tuple[str, dict[str, Any]]] = [
            # act
            ("act", {"steps": []}),
            ("act", {"steps": "nope"}),
            ("act", {"steps": [{"seconds": -1}]}),
            ("act", {"steps": [{"seconds": float("nan")}]}),
            ("act", {"steps": [{"seconds": float("inf")}]}),
            ("act", {"steps": [{"click": "Play", "within": -0.5}]}),
            ("act", {"steps": [{"drag_from": [0, 0]}]}),
            ("act", {"steps": [{"drag_to": [10, 10]}]}),
            ("act", {"steps": [{"drag_from": [0], "drag_to": [1, 2]}]}),
            ("act", {"steps": [{"click_at": [1, float("nan")]}]}),
            ("act", {"steps": [{"hover_at": ["a", "b"]}]}),
            ("act", {"steps": [{"look": [1, True]}]}),
            ("act", {"steps": [{"click": "Play", "button": "side"}]}),
            ("act", {"steps": [{"hover": True}]}),
            ("act", {"steps": [{"click": 123}]}),
            ("act", {"steps": [{"text": 42}]}),
            ("act", {"steps": [{"until": True}]}),
            ("act", {"steps": [{"hold": {"jump": float("inf")}}]}),
            ("act", {"steps": [{"hold": "jump"}]}),
            ("act", {"steps": [{"scroll": float("nan")}]}),
            ("act", {"steps": [{}], "film": 1}),
            ("act", {"steps": [{}], "film": 13}),
            ("act", {"steps": [{}], "film": True}),
            # click
            ("click", {"x": float("nan"), "y": 10}),
            ("click", {"target": "Play", "within": -1}),
            ("click", {"target": "Play", "wait_seconds": float("inf")}),
            ("click", {"target": "Play", "button": "thumb"}),
            ("click", {"target": "Play", "hover": "yes"}),
            # screenshot
            ("screenshot", {"max_width": 0}),
            ("screenshot", {"max_width": True}),
            ("screenshot", {"region": [0, 0, 10]}),
            ("screenshot", {"region": [0, 0, 0, 10]}),
            ("screenshot", {"region": [0, 0, 10, -5]}),
            ("screenshot", {"region": [float("nan"), 0, 10, 10]}),
            # eval
            ("eval", {"expression": "1", "frames": -1}),
            ("eval", {"expression": "1", "frames": True}),
            # perf
            ("perf", {"frames": 0}),
            ("perf", {"frames": 10001}),
            ("perf", {"frames": True}),
            # start
            ("start", {"width": 0}),
            ("start", {"height": -10}),
            ("start", {"speed": -1}),
            ("start", {"speed": float("nan")}),
            ("start", {"mode": "warp"}),
            ("start", {"renderer": "vulkan"}),
            ("start", {"seed": True}),
            # export
            ("export", {"platform": "amiga"}),
            ("export", {"platform": 123}),
            ("export", {"debug": "yes"}),
        ]
        for tool_name, arguments in bad_calls:
            with self.subTest(tool=tool_name, arguments=arguments):
                with self.assertRaises(GameError):
                    tools.run_tool(session, tool_name, arguments)

    def test_stop_joins_log_thread(self) -> None:
        session = GameSession(DEMO)
        done = threading.Event()
        proc = FakeProcess()
        session._process = proc  # type: ignore[assignment]
        thread = threading.Thread(target=done.wait, args=(0.05,))
        thread.start()
        session._log_thread = thread
        session.stop()
        self.assertIsNone(session._log_thread)
        self.assertFalse(thread.is_alive())


class HelperTest(unittest.TestCase):
    def test_script_body_uses_tabs(self) -> None:
        code = "\n    for i in 3:\n        print(i)\n\n    return 1\n"
        self.assertEqual(tools.to_script_body(code), "\tfor i in 3:\n\t\tprint(i)\n\n\treturn 1")
        self.assertEqual(tools.to_script_body("if a:\n\treturn 1"), "\tif a:\n\t\treturn 1")
        # 2-space indentation produces pure tabs with zero spaces in indentation.
        two_space = "for i in 3:\n  if i > 0:\n    print(i)\n"
        self.assertEqual(tools.to_script_body(two_space), "\tfor i in 3:\n\t\tif i > 0:\n\t\t\tprint(i)")
        # 2-space indentation with base indent and blank lines with spaces.
        two_space_base = "\n    if a:\n      \n      return 1\n"
        self.assertEqual(tools.to_script_body(two_space_base), "\tif a:\n\n\t\treturn 1")
        # Literal tab character inside a string literal must not be expanded to spaces.
        with_tab_str = 'var s = "a\tb"\nif true:\n  return s'
        self.assertEqual(tools.to_script_body(with_tab_str), '\tvar s = "a\tb"\n\tif true:\n\t\treturn s')

    def test_zero_physics_ticks_is_clamped(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "project.godot").write_text("config_version=5\ncommon/physics_ticks_per_second=0\n", encoding="utf-8")
            self.assertEqual(load_project(root).ticks_per_second, 1)

    def test_import_if_due_detects_unimported_asset_and_newer_class_name_without_stamp(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            (root / "project.godot").write_text("config_version=5\n", encoding="utf-8")
            cache = root / ".godot" / "global_script_class_cache.cfg"
            cache.parent.mkdir()
            cache.write_text("list=[]\n", encoding="utf-8")
            os.utime(cache, (1000, 1000))

            # Clean project with already-imported asset whose .import sidecar is newer than the asset,
            # even when both are newer than global_script_class_cache.cfg: no import needed.
            old_png = root / "old.png"
            old_import = root / "old.png.import"
            old_png.write_bytes(b"png")
            old_import.write_text("[remap]\n", encoding="utf-8")
            os.utime(old_png, (1500, 1500))
            os.utime(old_import, (1600, 1600))
            self.assertFalse(_needs_initial_import(root))

            # Asset modified after its .import sidecar DOES trigger initial import.
            os.utime(old_png, (1700, 1700))
            self.assertTrue(_needs_initial_import(root))
            os.utime(old_png, (1500, 1500))
            self.assertFalse(_needs_initial_import(root))

            # Ignored folder should not trigger import.
            ignored = root / "raw"
            ignored.mkdir()
            (ignored / ".gdignore").touch()
            (ignored / "unimported.png").write_bytes(b"png")
            self.assertFalse(_needs_initial_import(root))

            # Unimported asset lacking .import triggers _import_if_due even with no stamp yet.
            new_png = root / "new.png"
            new_png.write_bytes(b"png")
            os.utime(new_png, (900, 900))
            self.assertTrue(_needs_initial_import(root))
            session = GameSession(root)
            session.open_project()
            stamp = session.work_dir() / "imported"
            stamp.unlink(missing_ok=True)
            with mock.patch.object(session, "_import") as imp:
                session._import_if_due(Path("godot"))
                self.assertEqual(imp.call_count, 1)
                # Second call with stamp present and unchanged state does not re-import.
                session._import_if_due(Path("godot"))
                self.assertEqual(imp.call_count, 1)
            stamp.unlink(missing_ok=True)
            new_png.unlink()

            # Newer class_name script triggers initial import.
            script = root / "hero.gd"
            script.write_text("class_name Hero\nextends Node\n", encoding="utf-8")
            os.utime(script, (2000, 2000))
            self.assertTrue(_needs_initial_import(root))
            with mock.patch.object(session, "_import") as imp:
                session._import_if_due(Path("godot"))
                self.assertEqual(imp.call_count, 1)
            stamp.unlink(missing_ok=True)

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
