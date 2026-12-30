extends RefCounted
## What makes building scenes in code short: saving with owners, input actions, autoloads and settings.

## Added to the agent's script, so it can call these without a prefix.
const SHORTCUTS: String = """
var kit: RefCounted
func open_scene(path: String) -> Node:
	return kit.open(path, PackedScene.GEN_EDIT_STATE_MAIN)
func instance(path: String) -> Node:
	return kit.open(path, PackedScene.GEN_EDIT_STATE_INSTANCE)
func save_scene(node: Node, path: String) -> void:
	kit.save_scene(node, path)
func save(resource: Resource, path: String) -> void:
	kit.save(resource, path)
func set_setting(name: String, value: Variant) -> void:
	kit.set_setting(name, value)
func add_input(action: String, inputs: Array) -> void:
	kit.add_input(action, inputs)
func remove_input(action: String) -> void:
	kit.remove_input(action)
func add_autoload(name: String, path: String) -> void:
	kit.set_setting("autoload/" + name, "*" + path)
func remove_autoload(name: String) -> void:
	kit.remove_autoload(name)
func set_main_scene(path: String) -> void:
	kit.set_main_scene(path)
"""
const DEADZONE: float = 0.2
const MOUSE_BUTTONS: Dictionary = {
	"left": MOUSE_BUTTON_LEFT, "right": MOUSE_BUTTON_RIGHT, "middle": MOUSE_BUTTON_MIDDLE,
	"wheel_up": MOUSE_BUTTON_WHEEL_UP, "wheel_down": MOUSE_BUTTON_WHEEL_DOWN,
}

## Everything that was written.
var saved: PackedStringArray = PackedStringArray()

var _has_new_settings: bool = false


## The edit state lets Godot save only what differs from the scene that a node comes from.
func open(path: String, state: PackedScene.GenEditState) -> Node:
	var scene: PackedScene = load(path) as PackedScene
	if scene == null:
		push_error("no scene at %s" % path)
		return null
	return scene.instantiate(state)


## Saves a node with all its children as a scene, and frees it if outside the tree.
func save_scene(node: Node, path: String) -> void:
	if not path.begins_with("res://"):
		push_error("path must start with res://: %s" % path)
		return
	if str(node.name).is_empty():
		node.name = path.get_file().get_basename().to_pascal_case()
	_own(node, node)
	var scene: PackedScene = PackedScene.new()
	var failed: Error = scene.pack(node)
	if failed != OK:
		push_error("could not pack %s: %s" % [path, error_string(failed)])
	else:
		save(scene, path)
	if not node.is_inside_tree():
		node.free()


func save(resource: Resource, path: String) -> void:
	if not path.begins_with("res://"):
		push_error("path must start with res://: %s" % path)
		return
	DirAccess.make_dir_recursive_absolute(path.get_base_dir())
	# Outside the editor Godot saves without the uid, which other scenes may refer to.
	var uid: int = _uid_of(path)
	if uid == ResourceUID.INVALID_ID:
		uid = ResourceUID.create_id()
	resource.take_over_path(path)
	var failed: Error = ResourceSaver.save(resource, path)
	if failed == OK:
		failed = ResourceSaver.set_uid(path, uid)
	if failed != OK:
		push_error("could not save %s: %s" % [path, error_string(failed)])
	else:
		saved.append(path)


func set_setting(name: String, value: Variant) -> void:
	ProjectSettings.set_setting(name, value)
	_has_new_settings = true


## Inputs: "Space", "W", "mouse:left", "joy:0" (button) or "axis:0+" (stick direction).
func add_input(action: String, inputs: Array) -> void:
	var events: Array[InputEvent] = []
	for input: String in inputs:
		var event: InputEvent = _event_for(input)
		if event == null:
			push_error("unknown input '%s' for %s" % [input, action])
			return
		event.device = -1
		events.append(event)
	set_setting("input/" + action, {"deadzone": DEADZONE, "events": events})


func remove_input(action: String) -> void:
	set_setting("input/" + action, null)


func remove_autoload(name: String) -> void:
	set_setting("autoload/" + name, null)


func set_main_scene(path: String) -> void:
	if not path.begins_with("res://"):
		push_error("main_scene must start with res://: %s" % path)
		return
	if not FileAccess.file_exists(path):
		push_error("main_scene does not exist: %s" % path)
		return
	set_setting("application/run/main_scene", path)


func finish() -> void:
	if not _has_new_settings:
		return
	var failed: Error = ProjectSettings.save()
	if failed != OK:
		push_error("could not save project.godot: %s" % error_string(failed))
	else:
		saved.append("res://project.godot")


func _event_for(input: String) -> InputEvent:
	var kind: String = input.get_slice(":", 0)
	var name: String = input.get_slice(":", 1)
	if input.begins_with("mouse:"):
		if not MOUSE_BUTTONS.has(name):
			return null
		var button: InputEventMouseButton = InputEventMouseButton.new()
		button.button_index = MOUSE_BUTTONS[name]
		return button
	if input.begins_with("joy:") and name.is_valid_int():
		var pad: InputEventJoypadButton = InputEventJoypadButton.new()
		pad.button_index = name.to_int() as JoyButton
		return pad
	if kind == "axis" and name.length() > 1 and name.right(1) in ["+", "-"] and name.left(-1).is_valid_int():
		var stick: InputEventJoypadMotion = InputEventJoypadMotion.new()
		stick.axis = name.left(-1).to_int() as JoyAxis
		stick.axis_value = 1.0 if name.ends_with("+") else -1.0
		return stick
	var key_name: String = input.trim_prefix("key:") if input.begins_with("key:") else input
	var code: Key = OS.find_keycode_from_string(key_name)
	if code == KEY_NONE:
		return null
	var key: InputEventKey = InputEventKey.new()
	key.physical_keycode = code
	return key


## Godot itself knows the uid only after the next import, a text file tells it right away.
func _uid_of(path: String) -> int:
	if not FileAccess.file_exists(path):
		return ResourceUID.INVALID_ID
	if path.get_extension() in ["tscn", "tres"]:
		var file: FileAccess = FileAccess.open(path, FileAccess.READ)
		if file != null:
			var head: String = file.get_line()
			if head.contains("uid=\""):
				return ResourceUID.text_to_id(head.get_slice("uid=\"", 1).get_slice("\"", 0))
	return ResourceLoader.get_resource_uid(path)


## Godot names a nameless node "@Camera3D@3".
func _readable_name(node: Node) -> String:
	var name: String = node.get_class()
	var number: int = 1
	while node.get_parent().has_node(name):
		number += 1
		name = node.get_class() + str(number)
	return name


## Only owned nodes are saved. The inside of an instanced scene belongs to that scene.
func _own(node: Node, root: Node) -> void:
	for child: Node in node.get_children():
		if child.owner == null:
			if str(child.name).begins_with("@"):
				child.name = _readable_name(child)
			child.owner = root
		_own(child, root)
