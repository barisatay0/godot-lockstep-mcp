extends Node
## The jobs of the workshop. The description comes as JSON in a file, the answer goes to another one:
## [code]{result | error, errors}[/code].

const ErrorLog = preload("error_log.gd")
const JsonValues = preload("json_values.gd")
const LiveScript = preload("live_script.gd")
const BuildKit = preload("build_kit.gd")

const JOB_VARIABLE: String = "GODOT_LOCKSTEP_JOB"
const CHECKED: Array[String] = ["gd", "tscn", "scn", "tres", "res", "gdshader"]

var _log: ErrorLog = ErrorLog.new()


func _ready() -> void:
	OS.add_logger(_log)
	var job_path: String = OS.get_environment(JOB_VARIABLE)
	var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(job_path)) if not job_path.is_empty() else null
	if not (parsed is Dictionary):
		push_error("Lockstep: invalid workshop job at %s" % job_path)
		OS.remove_logger(_log)
		get_tree().quit(1)
		return
	var job: Dictionary = parsed as Dictionary
	var answer: Dictionary = {}
	match str(job.get("method", "")):
		"check":
			answer = _check()
		"build":
			answer = await _build(str(job.get("body", "")))
		_:
			answer = {"error": "unknown workshop method '%s'" % str(job.get("method", ""))}
	var errors: Array[Dictionary] = _log.take()
	if not errors.is_empty():
		answer["errors"] = errors
	var answer_path: String = str(job["answer"]) if job.has("answer") and job["answer"] != null else ""
	var file: FileAccess = FileAccess.open(answer_path, FileAccess.WRITE) if not answer_path.is_empty() else null
	if file == null:
		push_error("Lockstep: could not write workshop answer to %s" % answer_path)
		OS.remove_logger(_log)
		get_tree().quit(1)
		return
	file.store_string(JSON.stringify(JsonValues.encode(answer, -4)))
	file.close()
	OS.remove_logger(_log)
	get_tree().quit()


## Loads every script, scene, resource and shader of the project; what is wrong with them lands in the log.
func _check() -> Dictionary:
	var paths: PackedStringArray = _files_in("res://", PackedStringArray())
	var broken: PackedStringArray = PackedStringArray()
	for path: String in paths:
		var errors_before: int = _log.count_errors()
		var loaded: Resource = ResourceLoader.load(path, "", ResourceLoader.CACHE_MODE_REUSE)
		if loaded == null or _log.count_errors() > errors_before or (loaded is GDScript and not _compiles(loaded as GDScript)):
			broken.append(path)
	var main_scene: String = str(ProjectSettings.get_setting("application/run/main_scene", ""))
	if not main_scene.is_empty() and not ResourceLoader.exists(main_scene):
		push_error("application/run/main_scene points to missing resource: %s" % main_scene)
		if not (main_scene in broken):
			broken.append(main_scene)
	for property: Dictionary in ProjectSettings.get_property_list():
		var setting: String = str(property["name"])
		if not setting.begins_with("autoload/"):
			continue
		var raw_value: Variant = ProjectSettings.get_setting(setting, "")
		if raw_value == null:
			continue
		var autoload_path: String = str(raw_value).trim_prefix("*")
		if not autoload_path.is_empty() and not ResourceLoader.exists(autoload_path):
			push_error("%s points to missing resource: %s" % [setting, autoload_path])
			if not (autoload_path in broken):
				broken.append(autoload_path)
	return {"result": {"checked": paths.size(), "broken": broken}}


func _compiles(script: GDScript) -> bool:
	return script.can_instantiate() or script.is_abstract()


func _files_in(folder: String, found: PackedStringArray) -> PackedStringArray:
	if FileAccess.file_exists(folder.path_join(".gdignore")):
		return found
	for file: String in DirAccess.get_files_at(folder):
		if file.get_extension() in CHECKED:
			found.append(folder.path_join(file))
	for child: String in DirAccess.get_directories_at(folder):
		if not child.begins_with(".") and folder.path_join(child) != "res://addons":
			found = _files_in(folder.path_join(child), found)
	return found


func _build(body: String) -> Dictionary:
	var kit: BuildKit = BuildKit.new()
	var made: RefCounted = LiveScript.compile(body, get_tree(), BuildKit.SHORTCUTS)
	if made == null:
		return {"error": "does not compile (script line N is your line N-%d)" % LiveScript.LINE_OFFSET}
	made.set(&"kit", kit)
	var value: Variant = await made.call(&"run")
	kit.finish()
	return {"result": {"value": JsonValues.encode(value), "saved": kit.saved}}
