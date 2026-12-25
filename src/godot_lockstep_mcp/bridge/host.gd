extends Node
## First scene of a game started by the MCP server. Puts the bridge next to the autoloads and lets it open
## the scene that was asked for. Loaded from outside the project, so the project stays untouched.
## This one file has to compile without any warning; the live check runs it with all of them as errors.

const WARNINGS_SETTING: String = "debug/gdscript/warnings/enable"


func _ready() -> void:
	# A project may treat any GDScript warning as an error. That is its rule, not the bridge's.
	var warnings: Variant = ProjectSettings.get_setting(WARNINGS_SETTING, true)
	_set_warnings(false)
	var own_script: Script = get_script()
	var script: GDScript = load(own_script.resource_path.get_base_dir().path_join("runtime_bridge.gd"))
	_set_warnings(warnings)
	if script == null or not script.can_instantiate():
		push_error("Lockstep: the bridge does not load in this Godot version (4.5 or later is needed)")
		get_tree().quit(1)
		return
	var bridge: Node = script.new()
	bridge.name = &"LockstepBridge"
	get_tree().root.add_child.call_deferred(bridge)


func _set_warnings(value: Variant) -> void:
	ProjectSettings.set_setting(WARNINGS_SETTING, value)
	# The GDScript compiler reads its settings only on this signal, which otherwise comes a frame later.
	ProjectSettings.settings_changed.emit()
