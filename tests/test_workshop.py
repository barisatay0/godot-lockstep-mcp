"""Tests for making, looking up and exporting projects, without Godot.

    python tests/test_workshop.py
"""
from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from godot_lockstep_mcp import doctor, setup, workshop  # noqa: E402
from godot_lockstep_mcp.project import GameError, find_project  # noqa: E402
from godot_lockstep_mcp.session import GameSession  # noqa: E402
from godot_lockstep_mcp.tools import run_tool  # noqa: E402

NODE = """<class name="Node" inherits="Object"><methods><method name="add_child"><return type="void"/>
<param index="0" name="node" type="Node"/><param index="1" name="internal" type="int" enum="Node.InternalMode" default="0"/></method>
</methods><members><member name="name" type="StringName"/></members></class>"""
TIMER = """<class name="Timer" inherits="Node"><methods><method name="is_stopped" qualifiers="const"><return type="bool"/></method>
</methods><members><member name="wait_time" type="float" default="1.0"/></members><signals><signal name="timeout"/></signals>
<constants><constant name="TIMER_IDLE" value="1" enum="TimerProcessCallback"/></constants></class>"""


class WorkshopTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for name, answer in (("find_godot", Path("godot")), ("godot_version", "4.7.2.stable")):
            patch = mock.patch.object(workshop, name, return_value=answer)
            patch.start()
            self.addCleanup(patch.stop)

    def make(self, folder: str = "game", name: str = "My Game") -> Path:
        workshop.create_project(self.root / folder, name, "mobile", (800, 600))
        return self.root / folder


class CreateTest(WorkshopTest):
    def test_the_new_project_is_the_one_worked_on(self) -> None:
        session = GameSession(self.root)
        answer = run_tool(session, "create_project", {"name": 'The "Ş" Game', "folder": "one"})
        self.assertEqual(Path(answer["result"]["project"]), self.root / "one")
        self.assertEqual(session.project.root, self.root / "one")
        settings = (self.root / "one" / "project.godot").read_text(encoding="utf-8")
        self.assertIn('config/name="The \\"Ş\\" Game"', settings)
        self.assertIn('PackedStringArray("4.7", "GL Compatibility")', settings)

    def test_nothing_that_exists_is_replaced(self) -> None:
        (self.root / "game").mkdir()
        (self.root / "game" / ".gitignore").write_text("mine", encoding="utf-8")
        root = self.make()
        self.assertEqual((root / ".gitignore").read_text(encoding="utf-8"), "mine")
        with self.assertRaisesRegex(GameError, "already"):
            self.make()
        with self.assertRaisesRegex(GameError, "inside the project"):
            self.make("game/inner")

    def test_the_folder_stays_below_the_start(self) -> None:
        for folder in ("../elsewhere", str(self.root.parent / "elsewhere")):
            with self.assertRaisesRegex(GameError, "inside"):
                run_tool(GameSession(self.root), "create_project", {"name": "x", "folder": folder})

    def test_a_single_project_below_is_found_later(self) -> None:
        root = self.make()
        self.assertEqual(find_project(self.root), root)
        self.make("second")
        with self.assertRaisesRegex(GameError, "create_project"):
            find_project(self.root)


class ImportTest(WorkshopTest):
    def test_only_assets_and_class_names_call_for_an_import(self) -> None:
        root = self.make()
        script, picture = root / "a.gd", root / "a.png"
        script.write_text("class_name A\nextends Node\nvar x = 1\n", encoding="utf-8")
        first = workshop.import_state(root)
        script.write_text("class_name A\nextends Node\nvar x = 2\n", encoding="utf-8")
        self.assertEqual(workshop.import_state(root), first)
        script.write_text("class_name B\nextends Node\nvar x = 2\n", encoding="utf-8")
        second = workshop.import_state(root)
        self.assertNotEqual(second, first)
        picture.write_bytes(b"1")
        third = workshop.import_state(root)
        self.assertNotEqual(third, second)
        (root / "raw").mkdir()
        (root / "raw" / ".gdignore").touch()
        (root / "raw" / "b.png").write_bytes(b"1")
        self.assertEqual(workshop.import_state(root), third)

    def test_import_files_and_extra_asset_extensions_are_tracked(self) -> None:
        root = self.make()
        state = workshop.import_state(root)
        for name, data in (("sprite.tga", b"tga"), ("messages.po", b"msgid \"hi\""), ("sprite.tga.import", b"[remap]\n")):
            (root / name).write_bytes(data)
            nxt = workshop.import_state(root)
            self.assertNotEqual(nxt, state, f"{name} should change import_state")
            state = nxt
        (root / "sprite.tga.import").write_bytes(b"[remap]\nimporter=\"texture\"\n")
        self.assertNotEqual(workshop.import_state(root), state)


class DocsTest(WorkshopTest):
    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.object(workshop, "temp_root", return_value=self.root)
        patch.start()
        self.addCleanup(patch.stop)
        self.runs = 0

        def doctool(arguments: list[str], *_: object) -> tuple[str, int]:
            self.runs += 1
            folder = Path(arguments[arguments.index("--doctool") + 1])
            (folder / "Node.xml").write_text(NODE, encoding="utf-8")
            (folder / "Timer.xml").write_text(TIMER, encoding="utf-8")
            return "", 0

        patch = mock.patch.object(workshop, "run_godot", side_effect=doctool)
        patch.start()
        self.addCleanup(patch.stop)

    def test_classes_members_and_words(self) -> None:
        docs = workshop.Docs()
        timer = docs.look_up("timer")
        self.assertIn("Timer < Node", timer)
        self.assertIn("var wait_time: float = 1.0", timer)
        self.assertIn("signal timeout()", timer)
        self.assertIn("const TimerProcessCallback.TIMER_IDLE = 1", timer)
        self.assertEqual(docs.look_up("Timer.add_child()"),
                         "Node: func add_child(node: Node, internal: Node.InternalMode = 0) -> void")
        self.assertEqual(docs.look_up("Timer.stop"), "Timer: func is_stopped() -> bool [const]")
        self.assertIn("Timer: var wait_time", docs.look_up("wait time"))
        self.assertIn("knows nothing", docs.look_up("flux_capacitor"))
        workshop.Docs().look_up("Node")
        self.assertEqual(self.runs, 1, "the reference is kept for the next time")

    def test_empty_or_punctuation_queries_give_a_hint(self) -> None:
        docs = workshop.Docs()
        for bad in ("", "   ", "()", "...", " . ", "()."):
            answer = docs.look_up(bad)
            self.assertIn("Timer", answer)
            self.assertNotIn("classes:", answer)
        self.assertEqual(self.runs, 0, "empty queries should not invoke doctool")

    def test_brief_and_member_descriptions_strip_bbcode(self) -> None:
        rich_timer = """<class name="Timer" inherits="Node">
        <brief_description>A countdown timer [Node] with [code]wait_time[/code] precision.</brief_description>
        <methods>
          <method name="start"><return type="void"/><param index="0" name="time_sec" type="float" default="-1"/>
            <description>Starts the timer. Sets [member wait_time] to [param time_sec] if [code]arr[i] &gt; 0[/code].
            Emits [signal timeout] with [enum TimerProcessCallback] and [constant TIMER_IDLE] via [method stop] on [Timer].
            [codeblocks][gdscript]start(1.0)[/gdscript][/codeblocks]</description>
          </method>
          <method name="is_stopped" qualifiers="const"><return type="bool"/>
            <description>Returns [code]true[/code] if stopped.</description>
          </method>
        </methods>
        <members><member name="wait_time" type="float" default="1.0">The wait time in [b]seconds[/b].</member></members>
        </class>"""

        def rich_doctool(arguments: list[str], *_: object) -> tuple[str, int]:
            folder = Path(arguments[arguments.index("--doctool") + 1])
            (folder / "Node.xml").write_text(NODE, encoding="utf-8")
            (folder / "Timer.xml").write_text(rich_timer, encoding="utf-8")
            return "", 0

        with mock.patch.object(workshop, "run_godot", side_effect=rich_doctool):
            docs = workshop.Docs()
            cls = docs.look_up("Timer").splitlines()
            self.assertEqual(cls[0], "Timer < Node")
            self.assertEqual(cls[1], "A countdown timer Node with `wait_time` precision.")

            start = docs.look_up("Timer.start")
            self.assertIn("Timer: func start(time_sec: float = -1) -> void", start)
            self.assertIn("  — Starts the timer. Sets wait_time to time_sec if `arr[i] > 0`.", start)
            self.assertIn("timeout with TimerProcessCallback and TIMER_IDLE via stop on Timer.", start)
            self.assertNotIn("start(1.0)", start)

            member = docs.look_up("Timer.wait_time")
            self.assertIn("  — The wait time in seconds.", member)

            fuzzy = docs.look_up("Timer.stop")
            self.assertEqual(fuzzy, "Timer: func is_stopped() -> bool [const]")

        long_text = " ".join(["word"] * 100)
        cleaned = workshop._clean_doc(long_text, limit=40)
        self.assertLessEqual(len(cleaned), 40)
        self.assertTrue(cleaned.endswith("..."))

    def test_atomic_staging_cleans_up_on_failure_and_handles_race(self) -> None:
        docs_dir = self.root / "docs" / "4.7.2.stable"

        # Failure leaves no final folder or staging directories.
        with mock.patch.object(workshop, "run_godot", return_value=("", 0)):
            with self.assertRaisesRegex(GameError, "editor build"):
                workshop.Docs().look_up("Node")
        self.assertFalse(docs_dir.exists())
        self.assertEqual(list((self.root / "docs").glob(".docs-tmp-*")), [])

        # Race: another process finishes creating docs_dir while we are running doctool into staging.
        seen_targets: list[Path] = []

        def racing_doctool(arguments: list[str], *_: object) -> tuple[str, int]:
            staging = Path(arguments[arguments.index("--doctool") + 1])
            seen_targets.append(staging)
            (staging / "Node.xml").write_text(NODE, encoding="utf-8")
            docs_dir.mkdir(parents=True, exist_ok=True)
            (docs_dir / "Node.xml").write_text(NODE, encoding="utf-8")
            (docs_dir / "Timer.xml").write_text(TIMER, encoding="utf-8")
            (docs_dir / "complete").touch()
            return "", 0

        with mock.patch.object(workshop, "run_godot", side_effect=racing_doctool):
            docs = workshop.Docs()
            self.assertIn("Timer < Node", docs.look_up("Timer"))
        self.assertNotEqual(seen_targets[0], docs_dir)
        self.assertTrue(seen_targets[0].name.startswith(".docs-tmp-"))
        self.assertEqual(list((self.root / "docs").glob(".docs-tmp-*")), [])


class ExportTest(WorkshopTest):
    def export(self, root: Path, platform: str, output: str = "", code: int = 0) -> tuple[dict, list[str]]:
        calls: list[list[str]] = []

        def godot(arguments: list[str], *_: object) -> tuple[str, int]:
            calls.append(arguments)
            if code == 0:
                Path(arguments[-1]).write_bytes(b"game")
            return output, code

        with mock.patch.object(workshop, "run_godot", side_effect=godot):
            return workshop.export(root, platform, False), calls[0]

    def test_a_wrong_configuration_is_explained_in_full(self) -> None:
        reason = "Cannot export for universal or arm64 if ETC2 ASTC texture format is disabled."
        output = ('ERROR: Cannot export project with preset "x" due to configuration errors:\n'
                  f"{reason}\n\n   at: _fs_changed (editor/editor_node.cpp:1401)\nsomething else\n")
        with self.assertRaises(GameError) as raised:
            self.export(self.make(), "macos", output, 1)
        self.assertIn(reason, str(raised.exception))
        self.assertNotIn("something else", str(raised.exception))

    def test_a_preset_is_added_once(self) -> None:
        root = self.make(name="My: Game!")
        answer, call = self.export(root, "linux")
        self.assertEqual(answer["result"], {"exported": "build/linux/My_Game.x86_64", "files": {"build/linux/My_Game.x86_64": 4},
                                            "added_preset": "lockstep linux"})
        self.assertEqual(call[3:5], ["--export-release", "lockstep linux"])
        self.assertTrue((root / "build" / ".gdignore").is_file())
        self.assertTrue((root / "build" / "linux" / ".gdignore").is_file())
        presets = (root / "export_presets.cfg").read_text(encoding="utf-8")
        self.export(root, "web")
        added = (root / "export_presets.cfg").read_text(encoding="utf-8")
        self.assertTrue(added.startswith(presets))
        self.assertIn("[preset.1.options]", added)
        self.assertNotIn("added_preset", self.export(root, "web")[0]["result"])
        self.assertEqual((root / "export_presets.cfg").read_text(encoding="utf-8"), added)

    def test_preset_numbering_handles_gaps(self) -> None:
        root = self.make()
        existing = ('[preset.0]\nname="Win"\nplatform="Windows Desktop"\n\n[preset.0.options]\n\n'
                    '[preset.2]\nname="Mac"\nplatform="macOS"\n\n[preset.2.options]\n')
        (root / "export_presets.cfg").write_text(existing, encoding="utf-8")
        self.export(root, "linux")
        presets = (root / "export_presets.cfg").read_text(encoding="utf-8")
        self.assertIn("[preset.3]", presets)
        self.assertIn("[preset.3.options]", presets)
        self.assertNotIn("[preset.1]", presets)

    def test_failed_reexport_restores_previous_build(self) -> None:
        root = self.make()
        self.export(root, "web")
        target = root / "build" / "web" / "index.html"
        target.write_bytes(b"good-build")

        def fail_with_partial(arguments: list[str], *_: object) -> tuple[str, int]:
            Path(arguments[-1]).write_bytes(b"corrupt")
            return "ERROR: export broke", 1

        with mock.patch.object(workshop, "run_godot", side_effect=fail_with_partial):
            with self.assertRaises(GameError):
                workshop.export(root, "web", False)
        self.assertEqual(target.read_bytes(), b"good-build")
        self.assertEqual(list(target.parent.glob("*.bak")), [])

        with mock.patch.object(workshop, "run_godot", side_effect=GameError("timed out")):
            with self.assertRaisesRegex(GameError, "timed out"):
                workshop.export(root, "web", False)
        self.assertEqual(target.read_bytes(), b"good-build")
        self.assertEqual(list(target.parent.glob("*.bak")), [])

    def test_malformed_config_does_not_crash_export(self) -> None:
        for bad in ("{not json", "[]", '{"probe": 123}'):
            root = self.make(folder=f"game_{abs(hash(bad))}")
            (root / "godot_lockstep.json").write_text(bad, encoding="utf-8")
            answer, _ = self.export(root, "web")
            self.assertEqual(answer["result"]["exported"], "build/web/index.html")

    def test_the_projects_own_preset_is_used(self) -> None:
        root = self.make()
        own = '[preset.0]\n\nname="Steam"\nplatform="Windows Desktop"\n\n[preset.0.options]\n'
        (root / "export_presets.cfg").write_text(own, encoding="utf-8")
        self.assertEqual(self.export(root, "windows")[1][4], "Steam")
        self.assertEqual((root / "export_presets.cfg").read_text(encoding="utf-8"), own)

    def test_missing_templates_are_explained(self) -> None:
        with self.assertRaisesRegex(GameError, "Manage Export Templates"):
            self.export(self.make(), "web", "ERROR: No export template found at the expected path:", 1)

    def test_unknown_platform_raises_game_error(self) -> None:
        with self.assertRaisesRegex(GameError, "unknown platform 'amiga'"):
            workshop.export(self.make(), "amiga", False)


class SetupAndDoctorTest(WorkshopTest):
    def test_local_server_entry_and_error_hint(self) -> None:
        self.assertEqual(setup.server_entry(True)["command"], sys.executable)
        for client in ("gemini", "roo", "windsurf"):
            self.assertIn(client, setup.CLIENTS)
        root = self.make()
        (root / ".mcp.json").write_text("{ broken", encoding="utf-8")
        with self.assertRaises(GameError) as raised:
            setup.connect(root, "claude", is_local=True)
        self.assertIn(sys.executable, str(raised.exception))
        self.assertNotIn('"uvx"', str(raised.exception))

    def test_doctor_warns_on_invalid_physics_ticks(self) -> None:
        for bad in ("0", "-60", "abc", ""):
            root = self.make(folder=f"ticks_{bad or 'empty'}")
            settings = root / "project.godot"
            settings.write_text(settings.read_text(encoding="utf-8") + f"\n[physics]\ncommon/physics_ticks_per_second={bad}\n",
                                encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as said, \
                    mock.patch.object(doctor, "find_godot", return_value=Path("godot_console")), \
                    mock.patch.object(doctor, "godot_version", return_value="4.7.2.stable"), \
                    mock.patch.dict(os.environ, {"DISPLAY": ":0"}):
                passed = doctor.examine(root, play=False)
            self.assertTrue(passed)
            self.assertIn("physics_ticks_per_second", said.getvalue())


if __name__ == "__main__":
    unittest.main()
