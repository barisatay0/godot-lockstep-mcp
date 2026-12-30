"""Scenarios: what an agent played, saved as a JSON file that plays again without an agent.

A scenario holds the arguments of start and a list of steps, each {tool name: arguments}. It fails when a check is
false, an 'until' does not come true, a control is missing or the game raises an error.
"""
from __future__ import annotations

import copy
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from .project import GameError

if TYPE_CHECKING:
    from .session import GameSession

FOLDER = "lockstep"
FORMAT = 1
START_KEYS = ("scene", "mode", "renderer", "width", "height", "speed", "seed", "game_args")
STEP_TOOLS = ("act", "check", "eval", "screenshot")
CLICK_SECONDS = 0.35
"""Game time after a click, unless told otherwise: long enough for most menus to react."""
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_VARIABLE = re.compile(r"\$\{(\w+)\}")
_TARGETS = ("click", "click_at", "hover", "hover_at")

Call = Callable[[str, dict[str, Any]], dict[str, Any]]
"""Runs one tool and returns its {result, errors?}."""


class Recorder:
    """Remembers what changed the game since it was started, in a form that works in another run."""

    def __init__(self) -> None:
        self._begin(None, "", False)

    def _begin(self, start: dict[str, Any] | None, mode: str, is_fresh: bool) -> None:
        self._start, self._mode, self._began_fresh = start, mode, is_fresh
        self._steps: list[dict[str, Any]] = []
        self._errors: list[str] = []
        self._secrets = 0

    def note_time(self, frames: int, fps: int) -> None:
        """Game time that a call let pass without doing anything a scenario repeats. The steps after it count on it."""
        if frames > 0:
            self._steps.append({"act": {"steps": [{"seconds": frames / fps}]}})

    def note(self, name: str, arguments: dict[str, Any], answer: dict[str, Any], fps: int, mode: str) -> None:
        """Takes in one successful tool call and the answer of the bridge."""
        a, record = copy.deepcopy(arguments), answer.get("record", {})
        a.pop("screenshot", None)
        if name == "start":
            self._begin({key: a[key] for key in START_KEYS if key in a}, mode, bool(a.get("fresh_profile")))
        elif name == "act":
            self._add_act(a, answer, record, fps)
        elif name == "click":
            step = {key: a[key] for key in ("text", "within", "button", "double") if key in a}
            if a.get("hover") is True and "hover" not in record and "hover_at" not in record:
                record = {("hover" if key == "click" else "hover_at" if key == "click_at" else key): value
                          for key, value in record.items()}
            self._steps.append({"act": {"steps": [self._lasting(step, record) | {"seconds": a.get("wait_seconds", CLICK_SECONDS)}]}})
        elif name == "check" and answer["result"]["passed"]:
            self._steps.append({"check": a})
        elif name == "eval" and a.get("code"):
            if "frames" not in a and int(record.get("frames", 0)) > 0:
                a["frames"] = int(record["frames"])
            self._steps.append({"eval": a})
        elif name in ("eval", "perf"):
            self.note_time(int(record.get("frames", 0)), fps)
        self._errors += [str(error.get("message", "")) for error in answer.get("errors", []) if is_failure(error)]

    def _add_act(self, a: dict[str, Any], answer: dict[str, Any], record: dict[str, Any], fps: int) -> None:
        for index, step in enumerate(a["steps"]):
            if str(index) in record.get("clicks", {}):
                a["steps"][index] = self._lasting(step, record["clicks"][str(index)])
        if "problem" in answer["result"]:
            # Keep what was done, and the time that the failed step took.
            a["steps"] = a["steps"][:record["done"]]
            if record["extra_frames"]:
                a["steps"].append({"seconds": record["extra_frames"] / fps})
        if not answer["result"].get("until_met", True):
            del a["until"]
        a.pop("track", None)
        a.pop("film", None)
        if a["steps"]:
            self._steps.append({"act": a})

    def _lasting(self, step: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
        """The step with a target that another run finds, and without a typed password."""
        step = {key: value for key, value in step.items() if key not in _TARGETS or key in record}
        step |= {key: record[key] for key in _TARGETS if key in record}
        if record.get("secret"):
            self._secrets += 1
            enter = "\n" if step["text"].endswith("\n") else ""
            step["text"] = f"${{LOCKSTEP_SECRET_{self._secrets}}}{enter}"
        return step

    def save(self, root: Path, name: str, about: str = "", overwrite: bool = False) -> dict[str, Any]:
        if self._start is None:
            raise GameError("nothing is recorded yet; use start first")
        if not _NAME.fullmatch(name):
            raise GameError("name may hold letters, digits, '-' and '_'")
        path = root / FOLDER / f"{name}.json"
        if path.exists() and not overwrite:
            raise GameError(f"{FOLDER}/{name}.json exists already; pass overwrite to replace it")
        scenario: dict[str, Any] = {"format": FORMAT}
        if about:
            scenario["about"] = about
        scenario |= {"start": self._start, "steps": self._steps}
        path.parent.mkdir(exist_ok=True)
        path.write_bytes((json.dumps(scenario, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        return {"saved": f"{FOLDER}/{name}.json", "steps": len(self._steps), "notes": self._notes()}

    def _notes(self) -> list[str]:
        notes = []
        if not any("check" in step for step in self._steps):
            notes.append("no check is recorded, so it fails only on errors, missing controls and unmet 'until's")
        if not self._began_fresh:
            notes.append("the recording began with the existing test profile, but a scenario always begins with an empty one")
        if self._mode != "stepped":
            notes.append(f"{self._mode} mode runs in real time, so a replay differs in detail; rely on 'until' and checks with room")
        if self._secrets:
            notes.append("typed passwords are not saved; set LOCKSTEP_SECRET_1 and so on when you run it")
        if self._errors:
            notes.append(f"the game raised errors, which fail the scenario; fix them or list them under 'allow_errors': "
                         f"{sorted(set(self._errors))[:5]}")
        return notes


def is_failure(error: dict[str, Any]) -> bool:
    return error.get("type") != "warning"


def load(path: Path) -> dict[str, Any]:
    try:
        scenario = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise GameError(f"{path}: {error}") from error
    if not isinstance(scenario, dict) or scenario.get("format") != FORMAT:
        raise GameError(f"{path} is not a scenario of format {FORMAT}")
    start, steps = scenario.get("start", {}), scenario.get("steps")
    if not isinstance(start, dict) or not isinstance(steps, list):
        raise GameError(f"{path}: 'start' must be an object and 'steps' a list")
    for number, step in enumerate(steps, 1):
        if not isinstance(step, dict) or len(step) != 1 or next(iter(step)) not in STEP_TOOLS \
                or not isinstance(next(iter(step.values())), dict):
            raise GameError(f"{path}: step {number} must be {{tool: arguments}} with one of {', '.join(STEP_TOOLS)}")
    return scenario


def fill_in(arguments: dict[str, Any]) -> dict[str, Any]:
    """Puts environment variables into the texts to type: "${NAME}"."""
    def replace(match: re.Match[str]) -> str:
        if match[1] not in os.environ:
            raise GameError(f"the environment variable {match[1]} is not set; the scenario types its value")
        return os.environ[match[1]]

    out = copy.deepcopy(arguments)
    for step in out.get("steps", []):
        if isinstance(step.get("text"), str):
            step["text"] = _VARIABLE.sub(replace, step["text"])
    return out


def describe(tool: str, a: dict[str, Any]) -> str:
    """One line for a person."""
    if tool == "check":
        return f"check {a.get('name') or a.get('expression')}"
    if tool == "act":
        parts = []
        for step in a.get("steps", []):
            done = []
            if "click" in step or "click_at" in step:
                done.append(f"click {step.get('click') or step['click_at']}")
            if "hover" in step or "hover_at" in step:
                done.append(f"hover {step.get('hover') or step['hover_at']}")
            if "drag_from" in step or "drag_to" in step:
                done.append(f"drag {step.get('drag_from')} -> {step.get('drag_to')}")
            if "scroll" in step:
                done.append(f"scroll {step['scroll']}")
            done += [f"hold {' + '.join(step['hold'])}"] if step.get("hold") else []
            done += [f"until {step['until']}"] if step.get("until") else []
            parts.append(", ".join(done) or ("type" if "text" in step else "wait"))
        text = "act: " + "; ".join(parts)
        return text + (f"; until {a['until']}" if a.get("until") else "")
    return f"{tool} {a.get('name') or a.get('scene') or a.get('code') or a.get('expression') or ''}".strip().replace("\n", " ")


class Runner:
    """Plays scenarios one after the other and prints what happened."""

    def __init__(self, session: GameSession, call: Call, output: Path, overrides: dict[str, Any],
                 say: Callable[[str], None] = print) -> None:
        self._session, self._call, self._output, self._overrides, self._say = session, call, output, overrides, say
        self.results: list[dict[str, Any]] = []

    def run(self, path: Path) -> bool:
        began, self._name = time.monotonic(), path.stem
        self._say(self._name)
        try:
            scenario = load(path)
        except GameError as error:
            self._say(f"  FAIL  {error}")
            self.results.append({
                "name": self._name, "path": str(path), "passed": False,
                "seconds": round(time.monotonic() - began, 3), "steps": 0, "failures": [str(error)],
            })
            return False
        self._allowed = [str(text) for text in scenario.get("allow_errors", [])]
        step_failures: list[str] = []
        plan = [("start", scenario.get("start", {}) | self._overrides | {"fresh_profile": True})]
        plan += [next(iter(step.items())) for step in scenario["steps"]]
        for tool, arguments in plan:
            problem, is_fatal = self._play(tool, arguments)
            label = describe(tool, arguments)
            label = label if len(label) <= 150 else label[:147] + "..."
            self._say(f"  {'FAIL' if problem else 'ok  '}  {label}")
            if problem:
                self._say("        " + problem.replace("\n", "\n        "))
                step_failures.append(f"{label}: {problem}")
                if len(step_failures) == 1:
                    self._keep_evidence()
                if is_fatal:
                    break
        self._session.stop()
        elapsed = time.monotonic() - began
        self.results.append({
            "name": self._name, "path": str(path), "passed": not step_failures,
            "seconds": round(elapsed, 3), "steps": len(scenario["steps"]), "failures": step_failures,
        })
        self._say(f"  {'failed' if step_failures else 'passed'} in {elapsed:.1f} s\n")
        return not step_failures

    def _play(self, tool: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """What went wrong, if anything, and whether the steps after it still make sense."""
        try:
            if tool == "screenshot":
                shot_name = arguments.get("name", "shot")
                if not isinstance(shot_name, str) or not _NAME.fullmatch(shot_name):
                    raise GameError("screenshot name may hold letters, digits, '-' and '_'")
                self._output.mkdir(parents=True, exist_ok=True)
                target = self._output / f"{self._name}-{shot_name}.jpg"
                params = {key: arguments[key] for key in ("region", "max_width") if key in arguments}
                answer = self._session.request("screenshot", params | {"path": target.as_posix()})
            else:
                answer = self._call(tool, fill_in(arguments))
        except GameError as error:
            return str(error), True
        result = answer.get("result")
        if isinstance(result, dict):
            if result.get("problem"):
                return str(result["problem"]), True
            if result.get("until_met") is False:
                return f"'{arguments['until']}' did not come true", True
            if tool == "check" and not result["passed"]:
                shown = f" ({arguments['show']} is {json.dumps(result['value'], ensure_ascii=False)})" if "value" in result else ""
                return f"{arguments['expression']} is false{shown}", False
        errors = [f"{error.get('type')}: {error.get('message')} at {error.get('at')}" for error in answer.get("errors", [])
                  if is_failure(error) and not any(text in str(error.get("message")) for text in self._allowed)]
        return "\n".join(errors), False

    def _keep_evidence(self) -> None:
        self._output.mkdir(parents=True, exist_ok=True)
        picture, log = (self._output / f"{self._name}-failed.{kind}" for kind in ("jpg", "log"))
        log.write_text(self._session.tail(400) + "\n", encoding="utf-8")
        try:
            self._session.request("screenshot", {"path": picture.as_posix()})
            self._say(f"        see {picture}\n        and {log}")
        except GameError:
            self._say(f"        see {log}")


def write_report(path: Path, results: list[dict[str, Any]]) -> None:
    """Writes scenario results as JUnit XML (.xml) or pretty JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    total = len(results)
    passed = sum(1 for item in results if item["passed"])
    failed = total - passed
    if path.suffix.lower() == ".xml":
        total_time = sum(float(item.get("seconds", 0.0)) for item in results)
        suite = ET.Element("testsuite", {
            "name": "godot-lockstep",
            "tests": str(total),
            "failures": str(failed),
            "time": f"{total_time:.3f}",
        })
        for item in results:
            case = ET.SubElement(suite, "testcase", {
                "name": str(item["name"]),
                "classname": "godot-lockstep",
                "time": f"{float(item.get('seconds', 0.0)):.3f}",
            })
            if not item["passed"]:
                messages = [str(text) for text in item.get("failures", [])]
                failure = ET.SubElement(case, "failure", {"message": messages[0] if messages else "failed"})
                failure.text = "\n".join(messages)
        ET.indent(suite)
        path.write_bytes(ET.tostring(suite, encoding="utf-8", xml_declaration=True) + b"\n")
        return
    summary = {"passed": passed, "failed": failed, "total": total, "scenarios": results}
    path.write_bytes((json.dumps(summary, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
