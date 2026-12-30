"""The command line: the MCP server itself, and init, doctor and run for people and build machines."""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

from . import __version__
from .doctor import examine
from .project import MODES, GameError, find_project
from .scenario import FOLDER, Runner, write_report
from .server import serve
from .session import GameSession
from .setup import CLIENTS, set_up
from .tools import run_tool
from .workshop import RENDERERS, create_project


def _parser() -> argparse.ArgumentParser:
    project = argparse.ArgumentParser(add_help=False)
    project.add_argument("--project", type=Path, default=argparse.SUPPRESS,
                         help="folder of project.godot (default: GODOT_PROJECT, else the current folder or one above)")
    parser = argparse.ArgumentParser(prog="godot-lockstep-mcp", parents=[project],
                                     description="Lets an AI agent play a Godot game that is frozen in time between calls. "
                                                 "Without a command it is the MCP server, which your MCP client starts.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", metavar="command")

    init = commands.add_parser("init", parents=[project], help="connect a Godot project to your MCP client")
    init.add_argument("--client", choices=CLIENTS, default="claude", help="whose settings file to write (default: claude)")
    init.add_argument("--mode", choices=MODES, help="how the game runs by default; online for games that need a server")
    init.add_argument("--probe", action="store_true", help="add an example probe script, which tells the agent about your game")
    init.add_argument("--local", action="store_true", help="run this copy of the server instead of the published one")

    new = commands.add_parser("new", help="make an empty Godot project and connect it to your MCP client")
    new.add_argument("folder", type=Path)
    new.add_argument("--name", help="the game's title (default: the folder's name)")
    new.add_argument("--renderer", choices=RENDERERS, default="gl_compatibility")
    new.add_argument("--client", choices=CLIENTS, default="claude", help="whose settings file to write (default: claude)")
    new.add_argument("--local", action="store_true", help="run this copy of the server instead of the published one")

    doctor = commands.add_parser("doctor", parents=[project], help="check that everything the server needs is there")
    doctor.add_argument("--play", action="store_true", help="also start the game")

    run = commands.add_parser("run", parents=[project], help="play saved scenarios; exit code 1 if one fails")
    run.add_argument("scenario", nargs="*", type=Path, help=f"files (default: all in the project's {FOLDER} folder)")
    run.add_argument("--output", type=Path, help="folder for pictures and logs of failures")
    run.add_argument("--speed", type=float, help="game seconds per real second, 0 = as fast as possible")
    run.add_argument("--renderer", choices=RENDERERS, help="instead of the project's")
    run.add_argument("--filter", help="only run project scenarios whose filename contains this text (case-insensitive)")
    run.add_argument("--seed", type=int, help="fixed RNG seed passed to start")
    run.add_argument("--report", type=Path, help="write a JUnit XML (.xml) or JSON (.json) report to this file")
    return parser


def _run(start_folder: Path, arguments: argparse.Namespace) -> bool:
    if arguments.scenario:
        files = list(arguments.scenario)
        if hasattr(arguments, "project") or os.environ.get("GODOT_PROJECT"):
            project_folder = start_folder
        else:
            try:
                project_folder = find_project(start_folder)
            except GameError:
                project_folder = find_project(files[0].resolve().parent)
    else:
        project_folder = find_project(start_folder)
        files = sorted((project_folder / FOLDER).glob("*.json"))
        if not files:
            raise GameError(f"there is no scenario in the project's {FOLDER} folder; an agent saves one with save_scenario")
        if arguments.filter:
            needle = arguments.filter.lower()
            files = [path for path in files if needle in path.name.lower()]
            if not files:
                raise GameError(f"no scenario in {FOLDER} matches --filter {arguments.filter!r}")
    overrides = {
        key: value
        for key, value in (("speed", arguments.speed), ("renderer", arguments.renderer), ("seed", arguments.seed))
        if value is not None
    }
    output = arguments.output or Path(tempfile.gettempdir()) / "godot-lockstep-mcp" / "failures"
    session = GameSession(project_folder, profile="scenario-profile")
    runner = Runner(session, lambda name, a: run_tool(session, name, a), output.resolve(), overrides)
    try:
        failed = [path.stem for path in files if not runner.run(path)]
    finally:
        session.stop()
    if arguments.report:
        write_report(arguments.report, runner.results)
    print(f"{len(files) - len(failed)} of {len(files)} scenarios passed" + (f"; failed: {', '.join(failed)}" if failed else ""))
    return not failed


def main() -> None:
    arguments = _parser().parse_args()
    folder = Path(getattr(arguments, "project", None) or os.environ.get("GODOT_PROJECT") or ".").resolve()
    # Pipes get the system's own encoding otherwise, which cannot hold every letter.
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n", line_buffering=True)
    if arguments.command is None:
        if sys.stdin.isatty():
            print("This is an MCP server: it waits for an MCP client on standard input. "
                  "To set one up, run it with init; for all commands, with --help.", file=sys.stderr)
        serve(GameSession(folder), sys.stdin, sys.stdout)
        return
    try:
        if arguments.command == "init":
            set_up(find_project(folder), arguments.client, arguments.mode, arguments.probe, arguments.local)
            passed = True
        elif arguments.command == "new":
            folder = arguments.folder.resolve()
            create_project(folder, arguments.name or folder.name, arguments.renderer, (1280, 720))
            print(f"new project in {folder}")
            set_up(folder, arguments.client, None, False, arguments.local)
            passed = True
        elif arguments.command == "doctor":
            passed = examine(folder, arguments.play)
        else:
            passed = _run(folder, arguments)
    except GameError as error:
        print(f"error: {error}", file=sys.stderr)
        passed = False
    except KeyboardInterrupt:
        passed = False
    sys.exit(0 if passed else 1)
