extends Logger
## Collects script errors, engine errors and warnings with their script position, so every answer of the
## bridge can carry what went wrong during it. Called from any thread.

const MAX_KEPT: int = 500

var _mutex: Mutex = Mutex.new()
var _entries: Array[Dictionary] = []


func _log_error(function: String, file: String, line: int, code: String, rationale: String,
		_editor_notify: bool, error_type: int, script_backtraces: Array[ScriptBacktrace]) -> void:
	var entry: Dictionary = {
		"type": ["error", "warning", "script_error", "shader_error"][clampi(error_type, 0, 3)],
		"message": rationale if not rationale.is_empty() else code,
		"at": "%s:%d %s" % [file, line, function],
	}
	for trace: ScriptBacktrace in script_backtraces:
		if trace.get_frame_count() > 0:
			entry["stack"] = trace.format().split("\n", false).slice(0, 8)
			break
	_mutex.lock()
	if _entries.size() < MAX_KEPT:
		_entries.append(entry)
	_mutex.unlock()


## Errors so far, without warnings.
func count_errors() -> int:
	_mutex.lock()
	var count: int = 0
	for entry: Dictionary in _entries:
		count += int(entry["type"] != "warning")
	_mutex.unlock()
	return count


## Everything since the last call. The same message is listed once, with a count.
func take() -> Array[Dictionary]:
	_mutex.lock()
	var taken: Array[Dictionary] = _entries
	_entries = []
	_mutex.unlock()
	var merged: Dictionary[String, Dictionary] = {}
	for entry: Dictionary in taken:
		var key: String = "%s|%s" % [entry["at"], entry["message"]]
		if merged.has(key):
			merged[key]["count"] = int(merged[key].get("count", 1)) + 1
		else:
			merged[key] = entry
	return merged.values()
