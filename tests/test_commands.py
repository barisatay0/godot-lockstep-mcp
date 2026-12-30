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
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from unittest import mock

SOURCE = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SOURCE))

from godot_lockstep_mcp import __version__, cli, doctor, setup  # noqa: E402
from godot_lockstep_mcp.project import GameError, find_godot  # noqa: E402
from godot_lockstep_mcp.scenario import Recorder, Runner, describe, fill_in, load, write_report  # noqa: E402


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

    def test_seed_eval_frames_and_rich_clicks_are_recorded(self) -> None:
        recorder = Recorder()
        recorder.note("start", {"scene": "world", "seed": 42, "fresh_profile": True}, {"result": {}}, 60, "stepped")
        recorder.note("eval", {"code": "spawn()", "screenshot": True}, {"result": {}, "record": {"frames": 2}}, 60, "stepped")
        recorder.note("eval", {"code": "tick()", "frames": 5}, {"result": {}, "record": {"frames": 5}}, 60, "stepped")
        recorder.note("click", {"target": "#3", "button": "right", "double": True, "wait_seconds": 0.5},
                      {"result": {}, "record": {"click": "Inventory"}}, 60, "stepped")
        recorder.note("click", {"target": "#4", "hover": True},
                      {"result": {}, "record": {"hover": "TooltipBtn"}}, 60, "stepped")
        recorder.note("click", {"target": "#5", "hover": True},
                      {"result": {}, "record": {"click": "FallbackBtn"}}, 60, "stepped")
        recorder.note("click", {"target": "#6", "hover": True},
                      {"result": {}, "record": {"hover_at": [12, 34]}}, 60, "stepped")
        recorder.note("click", {"target": "#7", "hover": False},
                      {"result": {}, "record": {"click": "Play"}}, 60, "stepped")
        recorder.note("act", {"steps": [{"hover": "#9"}]},
                      {"result": {}, "record": {"clicks": {"0": {"hover_at": [50, 60]}}, "done": 1, "extra_frames": 0}}, 60, "stepped")
        recorder.save(self.root, "rich")
        scenario = load(self.root / "lockstep" / "rich.json")
        self.assertEqual(scenario["start"], {"scene": "world", "seed": 42})
        self.assertEqual(scenario["steps"], [
            {"eval": {"code": "spawn()", "frames": 2}},
            {"eval": {"code": "tick()", "frames": 5}},
            {"act": {"steps": [{"button": "right", "double": True, "click": "Inventory", "seconds": 0.5}]}},
            {"act": {"steps": [{"hover": "TooltipBtn", "seconds": 0.35}]}},
            {"act": {"steps": [{"hover": "FallbackBtn", "seconds": 0.35}]}},
            {"act": {"steps": [{"hover_at": [12, 34], "seconds": 0.35}]}},
            {"act": {"steps": [{"click": "Play", "seconds": 0.35}]}},
            {"act": {"steps": [{"hover_at": [50, 60]}]}},
        ])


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
        self.assertEqual(
            describe("act", {"steps": [
                {"hover": "Help"}, {"hover_at": [10, 20]}, {"drag_from": [1, 2], "drag_to": [3, 4]}, {"scroll": -3},
            ]}),
            "act: hover Help; hover [10, 20]; drag [1, 2] -> [3, 4]; scroll -3",
        )

    def test_screenshot_forwards_options_and_rejects_bad_names(self) -> None:
        class ShotSession(FakeSession):
            def __init__(self) -> None:
                super().__init__()
                self.requests: list[tuple[str, dict[str, Any]]] = []

            def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
                self.requests.append((method, params))
                return {"result": {}}

        path = self.root / "shots.json"
        path.write_text(json.dumps({"format": 1, "start": {}, "steps": [
            {"screenshot": {"name": "hud_1", "region": [10, 20, 100, 50], "max_width": 640}},
        ]}), encoding="utf-8")
        session = ShotSession()
        runner = Runner(session, lambda _n, _a: {"result": {}}, self.root / "out", {}, lambda _s: None)  # type: ignore[arg-type]
        self.assertTrue(runner.run(path))
        self.assertEqual(len(session.requests), 1)
        method, params = session.requests[0]
        self.assertEqual(method, "screenshot")
        self.assertEqual(params["region"], [10, 20, 100, 50])
        self.assertEqual(params["max_width"], 640)
        self.assertEqual(Path(params["path"]), self.root / "out" / "shots-hud_1.jpg")

        bad = self.root / "bad_shot.json"
        bad.write_text(json.dumps({"format": 1, "start": {}, "steps": [
            {"screenshot": {"name": "../evil"}},
        ]}), encoding="utf-8")
        bad_session = ShotSession()
        bad_runner = Runner(bad_session, lambda _n, _a: {"result": {}}, self.root / "out", {}, lambda _s: None)  # type: ignore[arg-type]
        self.assertFalse(bad_runner.run(bad))
        # Only evidence screenshot (bad_shot-failed.jpg) may be requested, never ../evil.
        self.assertTrue(all("evil" not in req[1].get("path", "") for req in bad_session.requests))
        self.assertIn("letters, digits", bad_runner.results[0]["failures"][0])

    def test_results_and_write_report_xml_and_json(self) -> None:
        ok_path = self.root / "alpha.json"
        ok_path.write_text(json.dumps({"format": 1, "start": {}, "steps": [{"check": {"expression": "ok"}}]}), encoding="utf-8")
        fail_path = self.root / "beta.json"
        fail_path.write_text(json.dumps({"format": 1, "start": {}, "steps": [{"check": {"expression": "nope"}}]}), encoding="utf-8")
        answers = [{"result": {}}, {"result": {"passed": True}}, {"result": {}}, {"result": {"passed": False}}]
        runner = Runner(FakeSession(), lambda _n, _a: answers.pop(0), self.root / "out", {}, lambda _s: None)  # type: ignore[arg-type]
        self.assertTrue(runner.run(ok_path))
        self.assertFalse(runner.run(fail_path))
        self.assertEqual(len(runner.results), 2)
        self.assertEqual((runner.results[0]["name"], runner.results[0]["passed"], runner.results[0]["steps"]), ("alpha", True, 1))
        self.assertEqual((runner.results[1]["name"], runner.results[1]["passed"]), ("beta", False))
        self.assertEqual(len(runner.results[1]["failures"]), 1)

        xml_path = self.root / "reports" / "junit.xml"
        write_report(xml_path, runner.results)
        suite = ET.fromstring(xml_path.read_text(encoding="utf-8"))
        self.assertEqual((suite.tag, suite.attrib["name"], suite.attrib["tests"], suite.attrib["failures"]),
                         ("testsuite", "godot-lockstep", "2", "1"))
        cases = suite.findall("testcase")
        self.assertEqual([case.attrib["name"] for case in cases], ["alpha", "beta"])
        self.assertIsNone(cases[0].find("failure"))
        failure = cases[1].find("failure")
        self.assertIsNotNone(failure)
        self.assertIn("nope is false", failure.attrib["message"])

        json_path = self.root / "reports" / "summary.json"
        write_report(json_path, runner.results)
        summary = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual((summary["passed"], summary["failed"], summary["total"]), (1, 1, 2))
        self.assertEqual([item["name"] for item in summary["scenarios"]], ["alpha", "beta"])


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

    def test_run_finds_project_from_scenario_filter_seed_and_report(self) -> None:
        lockstep = self.root / "lockstep"
        lockstep.mkdir()
        (lockstep / "Park.json").write_text(json.dumps({"format": 1, "start": {}, "steps": []}), encoding="utf-8")
        (lockstep / "Drive.json").write_text(json.dumps({"format": 1, "start": {}, "steps": []}), encoding="utf-8")

        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        outside_path = Path(outside.name).resolve()

        seen_projects: list[Path] = []
        seen_calls: list[tuple[str, dict[str, Any]]] = []

        class StubSession:
            def __init__(self, project_folder: Path, profile: str = "") -> None:
                seen_projects.append(project_folder)

            def stop(self) -> None:
                pass

        def stub_run_tool(_session: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            seen_calls.append((name, arguments))
            return {"result": {}}

        clean_env = {k: v for k, v in os.environ.items() if k != "GODOT_PROJECT"}
        # 1. Explicit scenario from outside the project root falls back to finding project from scenario's parent.
        report_xml = outside_path / "out.xml"
        args = cli._parser().parse_args(["run", str(lockstep / "Park.json"), "--seed", "7", "--report", str(report_xml)])
        with mock.patch.dict(os.environ, clean_env, clear=True), \
                mock.patch.object(cli, "GameSession", StubSession), \
                mock.patch.object(cli, "run_tool", stub_run_tool), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(cli._run(outside_path, args))
        self.assertEqual(seen_projects, [self.root])
        self.assertEqual(seen_calls, [("start", {"seed": 7, "fresh_profile": True})])
        suite = ET.fromstring(report_xml.read_text(encoding="utf-8"))
        self.assertEqual((suite.attrib["tests"], suite.attrib["failures"]), ("1", "0"))

        # 2. --filter matches project scenarios case-insensitively and writes JSON report.
        seen_projects.clear()
        seen_calls.clear()
        report_json = outside_path / "out.json"
        args = cli._parser().parse_args(["run", "--filter", "park", "--report", str(report_json)])
        with mock.patch.dict(os.environ, clean_env, clear=True), \
                mock.patch.object(cli, "GameSession", StubSession), \
                mock.patch.object(cli, "run_tool", stub_run_tool), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(cli._run(self.root, args))
        summary = json.loads(report_json.read_text(encoding="utf-8"))
        self.assertEqual([item["name"] for item in summary["scenarios"]], ["Park"])

        # 3. --filter with no matching scenarios raises GameError.
        args = cli._parser().parse_args(["run", "--filter", "nonexistent"])
        with self.assertRaisesRegex(GameError, "--filter"):
            cli._run(self.root, args)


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

    def test_local_bin_finds_godot_and_ignores_mcp_wrapper(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            local_bin = Path(home) / ".local" / "bin"
            local_bin.mkdir(parents=True)
            (local_bin / "godot-lockstep-mcp").touch()
            clean = {key: value for key, value in os.environ.items() if key != "GODOT_PATH"} | {"HOME": home}
            with mock.patch.dict(os.environ, clean, clear=True), \
                    mock.patch("godot_lockstep_mcp.project.shutil.which", return_value=None):
                with self.assertRaises(GameError):
                    find_godot()
                (local_bin / "godot").touch()
                self.assertEqual(find_godot(), local_bin / "godot")


if __name__ == "__main__":
    unittest.main()
