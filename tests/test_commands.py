"""Tests for scenarios, init, doctor and the command line, without Godot.

    python tests/test_commands.py
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

SOURCE = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SOURCE))

from godot_lockstep_mcp import __version__, doctor, setup  # noqa: E402
from godot_lockstep_mcp.project import GameError, find_godot  # noqa: E402
from godot_lockstep_mcp.scenario import Recorder, Runner, describe, fill_in, load  # noqa: E402


class FolderTest(unittest.TestCase):
    """Every test gets an empty Godot project."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / "project.godot").write_text('run/main_scene="res://main.tscn"\n', encoding="utf-8")

    def read(self, name: str) -> dict[str, Any]:
        return json.loads((self.root / name).read_text(encoding="utf-8"))


class RecorderTest(FolderTest):
    def record(self, *calls: tuple[str, dict[str, Any], dict[str, Any]], mode: str = "stepped", fresh: bool = True) -> dict[str, Any]:
        recorder = Recorder()
        recorder.note("start", {"scene": "world", "fresh_profile": fresh, "screenshot": True}, {"result": {}}, 60, mode)
        for name, arguments, answer in calls:
            recorder.note(name, arguments, answer, 60, mode)
        self.summary = recorder.save(self.root, "test", "Tries things.")
        return load(self.root / "lockstep" / "test.json")

    def test_only_what_changes_the_game_is_kept(self) -> None:
        scenario = self.record(
            ("state", {}, {"result": {}}), ("eval", {"expression": "1"}, {"result": {}}), ("ui", {}, {"result": {}}),
            ("eval", {"code": "a()", "screenshot": True}, {"result": {}}), ("eval", {"expression": "1", "frames": 6}, {"result": {}, "record": {"frames": 6}}),
            ("check", {"expression": "ok", "name": "fine"}, {"result": {"passed": True}}),
            ("check", {"expression": "bad"}, {"result": {"passed": False}}), ("perf", {}, {"result": {}, "record": {"frames": 90}}))
        self.assertEqual(scenario["start"], {"scene": "world"})
        self.assertEqual(scenario["steps"], [
            {"eval": {"code": "a()"}}, {"act": {"steps": [{"seconds": 0.1}]}}, {"check": {"expression": "ok", "name": "fine"}},
            {"act": {"steps": [{"seconds": 1.5}]}}])
        self.assertEqual(self.summary["notes"], [])

    def test_clicks_get_a_target_that_lasts(self) -> None:
        scenario = self.record(
            ("click", {"target": "#7", "text": "secret\n", "wait_seconds": 1}, {"result": {}, "record": {"click": "Password", "secret": True}}),
            ("act", {"steps": [{"click": "#2"}, {"hold": {"jump": 1}}], "track": "x"},
             {"result": {}, "record": {"clicks": {"0": {"click_at": [3, 4]}}, "done": 2, "extra_frames": 0}}))
        self.assertEqual(scenario["steps"], [
            {"act": {"steps": [{"text": "${LOCKSTEP_SECRET_1}\n", "click": "Password", "seconds": 1}]}},
            {"act": {"steps": [{"click_at": [3, 4]}, {"hold": {"jump": 1}}]}}])
        self.assertIn("passwords", " ".join(self.summary["notes"]))

    def test_a_failed_step_becomes_the_time_it_took(self) -> None:
        steps = [{"seconds": 1}, {"until": "x", "seconds": 2}, {"click": "Play"}]
        scenario = self.record(
            ("act", {"steps": steps}, {"result": {"problem": "step 2"}, "record": {"clicks": {}, "done": 1, "extra_frames": 120}}),
            ("act", {"steps": [{"seconds": 1}], "until": "never"}, {"result": {"until_met": False}, "record": {"clicks": {}, "done": 1}}))
        self.assertEqual(scenario["steps"], [{"act": {"steps": [{"seconds": 1}, {"seconds": 2.0}]}}, {"act": {"steps": [{"seconds": 1}]}}])

    def test_the_notes_warn_about_what_may_not_repeat(self) -> None:
        self.record(("act", {"steps": [{}]}, {"result": {}, "record": {"clicks": {}}, "errors": [
            {"type": "script_error", "message": "boom"}, {"type": "warning", "message": "meh"}]}), mode="online", fresh=False)
        notes = " ".join(self.summary["notes"])
        for part in ("no check", "existing test profile", "online mode", "boom"):
            self.assertIn(part, notes)
        self.assertNotIn("meh", notes)

    def test_save_guards_names_and_files(self) -> None:
        with self.assertRaises(GameError):
            Recorder().save(self.root, "early")
        recorder = Recorder()
        recorder.note("start", {}, {"result": {}}, 60, "stepped")
        for name in ("../x", "a/b", "", "-x", "a.json"):
            with self.assertRaises(GameError):
                recorder.save(self.root, name)
        recorder.save(self.root, "x")
        with self.assertRaises(GameError):
            recorder.save(self.root, "x")
        recorder.save(self.root, "x", overwrite=True)


class FakeSession:
    def __init__(self) -> None:
        self.stops = 0

    def stop(self) -> None:
        self.stops += 1

    def tail(self, _count: int) -> str:
        return "last words"

    def request(self, _method: str, _params: dict[str, Any]) -> dict[str, Any]:
        raise GameError("no picture")


class RunnerTest(FolderTest):
    def play(self, steps: list[dict[str, Any]], answers: list[Any], **extra: Any) -> tuple[bool, str, list[tuple[str, dict[str, Any]]]]:
        path = self.root / "test.json"
        path.write_text(json.dumps({"format": 1, "start": {"speed": 3}, "steps": steps} | extra), encoding="utf-8")
        calls: list[tuple[str, dict[str, Any]]] = []
        said: list[str] = []
        answers = [{"result": {}}, *answers]

        def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append((name, arguments))
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        session = FakeSession()
        passed = Runner(session, call, self.root / "out", {"speed": 0}, said.append).run(path)  # type: ignore[arg-type]
        self.assertEqual(session.stops, 1)
        return passed, "\n".join(said), calls

    def test_everything_fine(self) -> None:
        passed, said, calls = self.play([{"check": {"expression": "a", "name": "A holds"}}],
                                        [{"result": {"passed": True}, "errors": [{"type": "warning", "message": "meh"}]}])
        self.assertTrue(passed)
        self.assertIn("ok    check A holds", said)
        self.assertEqual(calls[0], ("start", {"speed": 0, "fresh_profile": True}))

    def test_a_false_check_fails_but_the_rest_still_runs(self) -> None:
        passed, said, calls = self.play([{"check": {"expression": "a > 2", "show": "a"}}, {"check": {"expression": "b"}}],
                                        [{"result": {"passed": False, "value": 1}}, {"result": {"passed": True}}])
        self.assertFalse(passed)
        self.assertIn("a > 2 is false (a is 1)", said)
        self.assertEqual(len(calls), 3)
        self.assertEqual((self.root / "out" / "test-failed.log").read_text(encoding="utf-8"), "last words\n")

    def test_what_ends_a_scenario(self) -> None:
        act = {"act": {"steps": [{}], "until": "won"}}
        for answer in ({"result": {"problem": "step 1: gone"}}, {"result": {"until_met": False}}, GameError("crashed")):
            passed, _, calls = self.play([act, act], [answer, {"result": {}}])
            self.assertFalse(passed)
            self.assertEqual(len(calls), 2)

    def test_game_errors_fail_unless_allowed(self) -> None:
        answer = {"result": {}, "errors": [{"type": "script_error", "message": "no luck today", "at": "a.gd:1"}]}
        self.assertFalse(self.play([{"act": {"steps": [{}]}}], [answer])[0])
        self.assertTrue(self.play([{"act": {"steps": [{}]}}], [answer], allow_errors=["no luck"])[0])

    def test_bad_files_are_named(self) -> None:
        path = self.root / "bad.json"
        for text in ("{", "[]", "{}", '{"format": 1}', '{"format": 1, "steps": [{"stop": {}}]}', '{"format": 1, "steps": [{"act": 1}]}'):
            path.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(GameError, "bad.json"):
                load(path)

    def test_texts_can_come_from_the_environment(self) -> None:
        arguments = {"steps": [{"click": "${HOME_X}", "text": "a ${WHO_X}!"}, {"seconds": 1}]}
        with mock.patch.dict(os.environ, {"WHO_X": "Ada"}):
            self.assertEqual(fill_in(arguments)["steps"][0], {"click": "${HOME_X}", "text": "a Ada!"})
        with self.assertRaisesRegex(GameError, "WHO_X"):
            fill_in(arguments)

    def test_steps_are_described_in_words(self) -> None:
        self.assertEqual(describe("act", {"steps": [{"click": "Play"}, {"hold": {"gas": 1, "left": 1}, "until": "won"}, {}]}),
                         "act: click Play; hold gas + left, until won; wait")


class InitTest(FolderTest):
    def set_up(self, client: str = "claude", mode: str | None = None, probe: bool = False, local: bool = False) -> str:
        with contextlib.redirect_stdout(io.StringIO()) as said:
            setup.set_up(self.root, client, mode, probe, local)
        return said.getvalue()

    def test_each_client_gets_its_own_file(self) -> None:
        for client, (name, key) in setup.CLIENTS.items():
            self.set_up(client)
            entry = self.read(name)[key]["godot-lockstep"]
            self.assertEqual(entry["command"], "uvx")
            self.assertTrue(entry["args"][1].endswith(f"@v{__version__}"))
        self.assertFalse((self.root / "godot_lockstep.json").exists())

    def test_what_was_there_stays(self) -> None:
        (self.root / ".mcp.json").write_text(json.dumps({"other": 1, "mcpServers": {
            "mine": {"command": "x"}, "godot-lockstep": {"command": "old", "env": {"GODOT_PATH": "g", "PYTHONPATH": "p"}}}}), encoding="utf-8")
        self.assertIn("updated", self.set_up())
        settings = self.read(".mcp.json")
        self.assertEqual((settings["other"], settings["mcpServers"]["mine"]), (1, {"command": "x"}))
        self.assertEqual(settings["mcpServers"]["godot-lockstep"]["env"], {"GODOT_PATH": "g"})
        self.assertIn("up to date", self.set_up())

    def test_a_file_that_is_not_json_is_left_alone(self) -> None:
        (self.root / ".mcp.json").write_text("{ // a comment\n}", encoding="utf-8")
        with self.assertRaisesRegex(GameError, "uvx"):
            self.set_up()
        self.assertEqual((self.root / ".mcp.json").read_text(encoding="utf-8"), "{ // a comment\n}")

    def test_mode_and_probe_go_into_the_config(self) -> None:
        self.set_up(mode="online", probe=True, local=True)
        self.assertEqual(self.read("godot_lockstep.json"), {"mode": "online", "probe": "res://tools/lockstep_probe.gd"})
        self.assertIn("func snapshot", (self.root / "tools/lockstep_probe.gd").read_text(encoding="utf-8"))
        self.assertEqual(self.read(".mcp.json")["mcpServers"]["godot-lockstep"]["env"]["PYTHONPATH"], SOURCE.as_posix())
        (self.root / "tools/lockstep_probe.gd").write_text("mine", encoding="utf-8")
        self.set_up(probe=True)
        self.assertEqual((self.root / "tools/lockstep_probe.gd").read_text(encoding="utf-8"), "mine")

    def test_a_networked_game_gets_a_hint(self) -> None:
        self.assertNotIn("--mode online", self.set_up())
        for folder in ("addons", ".hidden"):
            (self.root / folder).mkdir()
            (self.root / folder / "a.gd").write_text("var p := WebSocketPeer.new()", encoding="utf-8")
        self.assertNotIn("--mode online", self.set_up())
        (self.root / "net.gd").write_text("var p := WebSocketPeer.new()", encoding="utf-8")
        self.assertIn("--mode online", self.set_up())


class DoctorTest(FolderTest):
    def examine(self, version: str = "4.7.2.stable") -> tuple[bool, str]:
        with contextlib.redirect_stdout(io.StringIO()) as said, mock.patch.object(doctor, "find_godot", return_value=Path("godot_console")), \
                mock.patch.object(doctor, "godot_version", return_value=version), mock.patch.dict(os.environ, {"DISPLAY": ":0"}):
            return doctor.examine(self.root, play=False), said.getvalue()

    def test_a_good_project(self) -> None:
        passed, said = self.examine()
        self.assertTrue(passed, said)
        self.assertIn("run this with init", said)

    def test_what_fails(self) -> None:
        self.assertIn("4.5 or later", self.examine("4.4.1.stable")[1])
        (self.root / "godot_lockstep.json").write_text('{"probe": "res://p.gd", "scenes": {"a": "res://a.tscn"}}', encoding="utf-8")
        passed, said = self.examine()
        self.assertFalse(passed)
        self.assertIn("res://p.gd does not exist", said)
        self.assertIn("res://a.tscn does not exist", said)


class CommandLineTest(FolderTest):
    def run_it(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "godot_lockstep_mcp", *arguments], capture_output=True, encoding="utf-8",
                              stdin=subprocess.DEVNULL, env=os.environ | {"PYTHONPATH": str(SOURCE)}, cwd=self.root)

    def test_version_and_server(self) -> None:
        self.assertEqual(self.run_it("--version").stdout.strip(), __version__)
        self.assertEqual((self.run_it().returncode, self.run_it().stdout), (0, ""))
        project = (SOURCE.parent / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'version = "{__version__}"', project)

    def test_errors_are_one_line(self) -> None:
        done = self.run_it("run", "--project", str(self.root))
        self.assertEqual(done.returncode, 1)
        self.assertTrue(done.stderr.startswith("error: there is no scenario"), done.stderr)
        self.assertEqual(self.run_it("--project", str(self.root), "init").returncode, 0)
        self.assertTrue((self.root / ".mcp.json").is_file())


class FindGodotTest(unittest.TestCase):
    def test_the_newest_version_wins(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            places = (("$LOCKSTEP_TEST_PLACE", "Godot_v*"),)
            for version in ("4.9", "4.10.1", "4.10"):
                Path(name, f"Godot_v{version}-stable_win64").touch()
            clean = {key: value for key, value in os.environ.items() if key != "GODOT_PATH"} | {"LOCKSTEP_TEST_PLACE": name}
            with mock.patch("godot_lockstep_mcp.project._USUAL_PLACES", places), mock.patch.dict(os.environ, clean, clear=True), \
                    mock.patch("godot_lockstep_mcp.project.shutil.which", return_value=None):
                self.assertEqual(find_godot().name, "Godot_v4.10.1-stable_win64")


if __name__ == "__main__":
    unittest.main()
