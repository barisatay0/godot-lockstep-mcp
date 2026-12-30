"""Work on a project without playing it: create it, look up the engine's API, check, build scenes and export."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from typing import Any

from .project import GameError, find_godot, godot_version

WORKSHOP_SCENE = Path(__file__).resolve().parent / "bridge" / "workshop.tscn"
JOB_TIMEOUT_S = 180.0
EXPORT_TIMEOUT_S = 900.0
MAX_DOC_LINES = 120
MAX_HITS = 40
RENDERERS = ("forward_plus", "mobile", "gl_compatibility")
PRESET_NAME = "lockstep"
PLATFORMS = {
    "windows": ("Windows Desktop", ".exe"), "linux": ("Linux", ".x86_64"), "macos": ("macOS", ".zip"), "web": ("Web", ".html"),
}
"""Name: Godot's own name for it, and the ending of the exported file."""
_IMPORTED = {
    ".png", ".jpg", ".jpeg", ".webp", ".svg", ".hdr", ".exr", ".bmp", ".tga", ".dds", ".ktx", ".ktx2",
    ".wav", ".ogg", ".mp3", ".ttf", ".otf", ".fnt", ".woff", ".woff2",
    ".glb", ".gltf", ".obj", ".fbx", ".blend", ".dae", ".escn",
    ".csv", ".po", ".mo", ".import",
}
_CLASS_LINES = re.compile(rb"^[^\n#]*\b(?:class_name|extends)\b[^\n]*", re.MULTILINE)


def temp_root() -> Path:
    return Path(tempfile.gettempdir()).resolve() / "godot-lockstep-mcp"


# ── A new project ───────────────────────────────────────────────────────────

def create_project(folder: Path, name: str, renderer: str, size: tuple[int, int]) -> list[str]:
    """Writes an empty project that starts. Refuses where one exists already."""
    if (folder / "project.godot").exists():
        raise GameError(f"{folder} holds a project already")
    if above := next((parent for parent in folder.parents if (parent / "project.godot").exists()), None):
        raise GameError(f"{folder} is inside the project {above}")
    if not name.strip():
        raise GameError("the game needs a name")
    version = ".".join(godot_version(find_godot()).split(".")[:2])
    feature = {"forward_plus": "Forward Plus", "mobile": "Mobile", "gl_compatibility": "GL Compatibility"}[renderer]
    quoted = json.dumps(name, ensure_ascii=False)
    files = {
        "project.godot": f'''config_version=5

[application]

config/name={quoted}
run/main_scene="res://main.tscn"
config/features=PackedStringArray("{version}", "{feature}")

[display]

window/size/viewport_width={size[0]}
window/size/viewport_height={size[1]}
window/stretch/mode="canvas_items"
window/stretch/aspect="expand"

[rendering]

renderer/rendering_method="{renderer}"
textures/vram_compression/import_etc2_astc=true
''',
        "main.tscn": '[gd_scene format=3]\n\n[node name="Main" type="Node"]\n',
        ".gitignore": ".godot/\n/build/\n",
        ".gitattributes": "* text=auto eol=lf\n",
    }
    folder.mkdir(parents=True, exist_ok=True)
    made = []
    for file, text in files.items():
        if not (folder / file).exists():
            (folder / file).write_bytes(text.encode("utf-8"))
            made.append(file)
    return made


# ── Is an import due? ───────────────────────────────────────────────────────

def import_state(root: Path) -> str:
    """Changes whenever Godot has to import: with assets, and with the class names of scripts."""
    state = hashlib.sha256()
    folders = [str(root)]
    while folders:
        entries = sorted(os.scandir(folders.pop()), key=lambda entry: entry.name)
        if any(entry.name == ".gdignore" for entry in entries):
            continue
        for entry in entries:
            ending = os.path.splitext(entry.name)[1].lower()
            if entry.is_dir(follow_symlinks=False):
                if not entry.name.startswith("."):
                    folders.append(entry.path)
            elif ending in _IMPORTED:
                stat = entry.stat()
                state.update(f"{entry.path}|{stat.st_size}|{stat.st_mtime_ns}\n".encode())
            elif ending == ".gd":
                with open(entry.path, "rb") as file:
                    text = file.read()
                if b"class_name" in text:
                    state.update(entry.path.encode() + b"".join(_CLASS_LINES.findall(text)))
    return state.hexdigest()


# ── Jobs inside Godot ───────────────────────────────────────────────────────

def run_job(root: Path, profile_environment: dict[str, str], method: str, **arguments: Any) -> dict[str, Any]:
    """Runs one job of workshop_jobs.gd in a Godot without a window; returns {result, errors?}."""
    folder = temp_root() / "jobs"
    folder.mkdir(parents=True, exist_ok=True)
    stem = secrets.token_hex(8)
    job, answer = folder / f"{stem}.json", folder / f"{stem}-answer.json"
    job.write_text(json.dumps({"method": method, "answer": answer.as_posix()} | arguments), encoding="utf-8")
    try:
        output, code = run_godot(["--headless", "--path", str(root), WORKSHOP_SCENE.as_posix()], root, JOB_TIMEOUT_S,
                                 profile_environment | {"GODOT_LOCKSTEP_JOB": job.as_posix()})
        if not answer.is_file():
            raise GameError(f"Godot ended without an answer (exit {code}):\n" + "\n".join(output.splitlines()[-30:]))
        out = json.loads(answer.read_text(encoding="utf-8"))
    finally:
        job.unlink(missing_ok=True)
        answer.unlink(missing_ok=True)
    if "error" in out:
        raise GameError(out["error"] + "\n" + json.dumps(out.get("errors", []), ensure_ascii=False, indent=1))
    return out


def run_godot(arguments: list[str], folder: Path, timeout: float, environment: dict[str, str] | None = None) -> tuple[str, int]:
    try:
        done = subprocess.run([str(find_godot()), *arguments], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=timeout, cwd=folder, env=os.environ | (environment or {}))
    except subprocess.TimeoutExpired as error:
        raise GameError(f"Godot did not finish within {timeout:.0f} s") from error
    return re.sub(r"\x1b\[[0-9;]*m", "", done.stdout + done.stderr), done.returncode


# ── The API of the installed version ────────────────────────────────────────

def _clean_doc(text: str, limit: int = 240) -> str:
    """Turns Godot XML BBCode into a single concise plain-text line."""
    text = re.sub(r"\[codeblocks?\b[^\]]*\].*?\[/codeblocks?\]", " ", text, flags=re.DOTALL)
    codes: list[str] = []

    def _keep_code(match: re.Match[str]) -> str:
        codes.append(f"`{match[1]}`")
        return f"\x00{len(codes) - 1}\x00"

    text = re.sub(r"\[code\](.*?)\[/code\]", _keep_code, text, flags=re.DOTALL)
    text = re.sub(r"\[(?:param|member|method|signal|constant|enum|annotation|theme_item|constructor|operator)\s+([^\]]+)\]", r"\1", text)
    text = re.sub(r"\[/?(?:b|i|u|s|kbd|center|url|color|font|img|gdscript|csharp)(?:=[^\]]*)?\]", "", text)
    text = re.sub(r"\[([A-Za-z_@][\w.]*)\]", lambda m: {"lb": "[", "rb": "]"}.get(m[1], m[1]), text)
    text = re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m[1])], text)
    text = " ".join(text.split())
    if len(text) > limit:
        cut = text[: limit - 3].rsplit(" ", 1)[0]
        text = (cut if len(cut) >= limit // 2 else text[: limit - 3]).rstrip(" ,;:") + "..."
    return text


class Docs:
    """Signatures as the installed engine knows them, so nothing is guessed from another version."""

    def __init__(self) -> None:
        self._classes: dict[str, ElementTree.Element] = {}

    def look_up(self, query: str) -> str:
        query = query.strip().strip("()")
        if not re.search(r"\w", query):
            return "give a class name (Timer), member (Timer.start) or search words"
        if not self._classes:
            self._load()
        owner, _, member = query.rpartition(".")
        by_lower = {name.lower(): name for name in self._classes}
        if query.lower() in by_lower:
            return self._describe_class(by_lower[query.lower()])
        if owner.lower() in by_lower:
            if not member:
                return self._describe_class(by_lower[owner.lower()])
            found = self._find_member(by_lower[owner.lower()], member)
            if found:
                return "\n".join(found)
            query = member
        return self._search(query)

    def _load(self) -> None:
        folder = temp_root() / "docs" / re.sub(r"[^\w.-]", "_", godot_version(find_godot()))
        if not (folder / "complete").is_file():
            folder.parent.mkdir(parents=True, exist_ok=True)
            staging = folder.parent / f".docs-tmp-{secrets.token_hex(6)}"
            staging.mkdir(parents=True, exist_ok=True)
            try:
                run_godot(["--headless", "--doctool", str(staging), "--quit"], staging, 120.0)
                if not any(staging.rglob("Node.xml")):
                    raise GameError("Godot did not write its API reference; an editor build is needed")
                (staging / "complete").touch()
                try:
                    os.replace(staging, folder)
                except OSError:
                    if not (folder / "complete").is_file():
                        stale = folder.parent / f".docs-old-{secrets.token_hex(6)}"
                        try:
                            os.replace(folder, stale)
                            os.replace(staging, folder)
                        except OSError:
                            if not (folder / "complete").is_file():
                                raise
                        finally:
                            shutil.rmtree(stale, ignore_errors=True)
            finally:
                shutil.rmtree(staging, ignore_errors=True)
        for file in folder.rglob("*.xml"):
            root = ElementTree.parse(file).getroot()
            if root.tag == "class":
                self._classes[root.get("name", "")] = root

    def _ancestors(self, name: str) -> list[str]:
        out = []
        while name in self._classes:
            out.append(name)
            name = self._classes[name].get("inherits", "")
        return out

    def _members(self, name: str) -> list[tuple[str, str, str]]:
        """(name, line, raw_description) of everything a class has itself."""
        root, out = self._classes[name], []
        for item in root.iterfind("members/member"):
            default = f" = {item.get('default')}" if item.get("default") else ""
            desc = item.findtext("description") or item.text or ""
            out.append((item.get("name", ""), f"var {item.get('name')}: {item.get('enum') or item.get('type')}{default}", desc))
        for tag, word in (("constructors/constructor", "new"), ("methods/method", "func"), ("signals/signal", "signal"),
                          ("annotations/annotation", ""), ("operators/operator", "")):
            for item in root.iterfind(tag):
                parameters = ", ".join(f"{p.get('name')}: {p.get('enum') or p.get('type')}"
                                       + (f" = {p.get('default')}" if p.get("default") else "") for p in item.iterfind("param"))
                back = item.find("return")
                result = f" -> {back.get('enum') or back.get('type')}" if back is not None else ""
                marks = f" [{item.get('qualifiers')}]" if item.get("qualifiers") else ""
                desc = item.findtext("description") or ""
                out.append((item.get("name", ""), f"{word} {item.get('name')}({parameters}){result}{marks}".strip(), desc))
        for item in root.iterfind("theme_items/theme_item"):
            desc = item.findtext("description") or item.text or ""
            out.append((item.get("name", ""), f"theme {item.get('data_type')} {item.get('name')}: {item.get('type')}", desc))
        for item in root.iterfind("constants/constant"):
            group = f"{item.get('enum')}." if item.get("enum") else ""
            desc = item.findtext("description") or item.text or ""
            out.append((item.get("name", ""), f"const {group}{item.get('name')} = {item.get('value')}", desc))
        return out

    def _describe_class(self, name: str) -> str:
        chain = self._ancestors(name)
        brief = _clean_doc(self._classes[name].findtext("brief_description") or "")
        lines = [" < ".join(chain), *([brief] if brief else []), *(line for _, line, _ in self._members(name))]
        if len(lines) > MAX_DOC_LINES:
            lines = lines[:MAX_DOC_LINES] + [f"... {len(lines) - MAX_DOC_LINES} more; ask for {name}.<part of a name>"]
        children = sorted(child for child, root in self._classes.items() if root.get("inherits") == name)
        if children:
            lines.append("inherited by: " + ", ".join(children[:MAX_HITS]))
        if name[0] != "@":
            lines.append(f"explained at https://docs.godotengine.org/en/stable/classes/class_{name.lower()}.html")
        return "\n".join(lines)

    def _find_member(self, name: str, member: str) -> list[str]:
        """Exact matches in the class or what it inherits, else everything that contains the word."""
        every = [(owner, own, line, desc) for owner in self._ancestors(name) for own, line, desc in self._members(owner)]
        exact = [(owner, line, desc) for owner, own, line, desc in every if own == member]
        if exact:
            out: list[str] = []
            for owner, line, desc in exact:
                out.append(f"{owner}: {line}")
                if len(exact) <= 3 and (clean := _clean_doc(desc)):
                    out.append(f"  — {clean}")
            return out
        return [f"{owner}: {line}" for owner, own, line, _ in every if member.lower() in own.lower()][:MAX_HITS]

    def _search(self, query: str) -> str:
        words = query.lower().split()
        classes = [name for name in self._classes if all(word in name.lower() for word in words)]
        found = [(own.lower() != query.lower(), f"{name}: {line}") for name in self._classes for own, line, _ in self._members(name)
                 if words and all(word in own.lower() for word in words)]
        members = [line for _, line in sorted(found, key=lambda hit: hit[0])]  # Exact names first.
        lines = (["classes: " + ", ".join(sorted(classes, key=len)[:MAX_HITS])] if classes else []) + members[:MAX_HITS]
        if len(members) > MAX_HITS:
            lines.append(f"... {len(members) - MAX_HITS} more")
        return "\n".join(lines) or f"this Godot knows nothing named '{query}'"


# ── Export ──────────────────────────────────────────────────────────────────

def export(root: Path, platform: str, is_debug: bool) -> dict[str, Any]:
    """Builds the game into build/<platform>/. Uses the project's own preset for the platform if there is one."""
    platform = platform or {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    if platform not in PLATFORMS:
        raise GameError(f"unknown platform '{platform}'; use one of: {', '.join(PLATFORMS)}")
    godot_name, ending = PLATFORMS[platform]
    presets = root / "export_presets.cfg"
    text = presets.read_text(encoding="utf-8") if presets.is_file() else ""
    preset = _preset_for(text, godot_name)
    is_new = not preset
    if is_new:
        preset = f"{PRESET_NAME} {platform}"
        number = max((int(m) for m in re.findall(r"^\[preset\.(\d+)\]", text, re.M)), default=-1) + 1
        presets.write_bytes((text + _new_preset(number, preset, godot_name, root)).encode("utf-8"))
    name = re.search(r'^config/name="(.*)"', (root / "project.godot").read_text(encoding="utf-8"), re.M)
    stem = "index" if platform == "web" else re.sub(r"[^\w-]+", "_", name[1] if name else "").strip("_") or "game"
    target = root / "build" / platform / (stem + ending)
    target.parent.mkdir(parents=True, exist_ok=True)
    (root / "build" / ".gdignore").touch()
    (target.parent / ".gdignore").touch()  # Or Godot would import the exported files into the project.
    backup: Path | None = None
    if target.is_file():
        backup = target.with_name(f".{target.name}.{secrets.token_hex(4)}.bak")
        os.replace(target, backup)
    try:
        output, code = run_godot(["--headless", "--path", str(root), "--export-debug" if is_debug else "--export-release", preset,
                                  str(target)], root, EXPORT_TIMEOUT_S)
    except BaseException:
        if backup and backup.is_file():
            os.replace(backup, target)
        raise
    problems = _export_problems(output)
    if code != 0 or not target.is_file():
        if backup and backup.is_file():
            os.replace(backup, target)
        hint = ""
        if "template" in output.lower():
            hint = ("\nGodot's export templates are missing. Ask the person to install them in the editor: "
                    "Editor > Manage Export Templates > Download and Install (about 1 GB).")
        raise GameError(f"the export failed (exit {code}):\n" + "\n".join(problems[:20] or output.splitlines()[-15:]) + hint)
    if backup:
        backup.unlink(missing_ok=True)
    files = {str(file.relative_to(root).as_posix()): file.stat().st_size for file in sorted(target.parent.iterdir())
             if file.is_file() and file.name != ".gdignore"}
    result: dict[str, Any] = {"exported": target.relative_to(root).as_posix(), "files": files}
    if is_new:
        result["added_preset"] = preset
    return {"result": result} | ({"note": "\n".join(problems[:10])} if problems else {})


def _export_problems(output: str) -> list[str]:
    """The errors and warnings, with the lines in which Godot explains a wrong configuration."""
    problems: list[str] = []
    is_explaining = False
    for line in map(str.strip, output.splitlines()):
        is_explaining = bool(line) and not line.startswith("at: ") and (is_explaining or line.endswith("configuration errors:"))
        if (is_explaining or re.search(r"ERROR|WARNING|export template|not found", line)) and line not in problems:
            problems.append(line)
    return problems


def _preset_for(text: str, godot_name: str) -> str:
    for part in re.split(r"^(?=\[preset\.\d+\])", text, flags=re.M):
        platform, name = re.search(r'^platform="(.*)"', part, re.M), re.search(r'^name="(.*)"', part, re.M)
        if platform and name and platform[1] == godot_name:
            return name[1]
    return ""


def _new_preset(number: int, name: str, godot_name: str, root: Path) -> str:
    config = root / "godot_lockstep.json"
    probe = ""
    if config.is_file():
        try:
            data = json.loads(config.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("probe"), str):
                probe = data["probe"]
        except (OSError, json.JSONDecodeError):
            pass
    left_out = ", ".join(["godot_lockstep.json", "lockstep/*", *([probe.removeprefix("res://")] if probe else [])])
    options = {"Windows Desktop": "binary_format/embed_pck=true\n", "Linux": "binary_format/embed_pck=true\n",
               "macOS": 'application/bundle_identifier="com.example.game"\n', "Web": "variant/thread_support=false\n"}[godot_name]
    return f'''
[preset.{number}]

name="{name}"
platform="{godot_name}"
runnable=true
export_filter="all_resources"
include_filter=""
exclude_filter="{left_out}"
export_path=""

[preset.{number}.options]

{options}'''
