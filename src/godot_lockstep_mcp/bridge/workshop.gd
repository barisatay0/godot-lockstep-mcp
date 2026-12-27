extends Node
## Work on a project without playing it: runs one job, writes the answer to a file and quits. Like host.gd, this
## file has to compile without any warning.

const WARNINGS_SETTING: String = "debug/gdscript/warnings/enable"


func _ready() -> void:
	var warnings: Variant = ProjectSettings.get_setting(WARNINGS_SETTING, true)
	_set_warnings(false)
	var own_script: Script = get_script()
	var script: GDScript = load(own_script.resource_path.get_base_dir().path_join("workshop_jobs.gd"))
	_set_warnings(warnings)
	if script == null or not script.can_instantiate():
		get_tree().quit(1)
		return
	var jobs: Node = script.new()
	add_child(jobs)


func _set_warnings(value: Variant) -> void:
	ProjectSettings.set_setting(WARNINGS_SETTING, value)
	ProjectSettings.settings_changed.emit()
