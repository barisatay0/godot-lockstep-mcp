extends RefCounted
## Presses input for the agent: actions of the input map ("jump"), keys ("key:W", "key:Ctrl+S"),
## mouse buttons ("mouse:left"), and gamepads ("joy:0", "axis:0+"). Everything is sent as events, so
## polled input and input callbacks both see it.

const KEY_PREFIX: String = "key:"
const MOUSE_PREFIX: String = "mouse:"
const JOY_PREFIX: String = "joy:"
const AXIS_PREFIX: String = "axis:"
const MOUSE_BUTTONS: Dictionary = {
	"left": MOUSE_BUTTON_LEFT, "right": MOUSE_BUTTON_RIGHT, "middle": MOUSE_BUTTON_MIDDLE,
	"wheel_up": MOUSE_BUTTON_WHEEL_UP, "wheel_down": MOUSE_BUTTON_WHEEL_DOWN,
}

var window: Window
## How often something other than the agent released a held input, by name.
var lost: Dictionary = {}
## True while the agent's own mouse motion goes to the game.
var is_moving_mouse: bool = false

var _held: Dictionary = {}


## Why [param input] cannot be pressed, or "".
func explain_problem(input: String) -> String:
	if input.begins_with(KEY_PREFIX):
		var parsed: Dictionary = _parse_key(input.trim_prefix(KEY_PREFIX))
		if not str(parsed["error"]).is_empty():
			return str(parsed["error"])
	elif input.begins_with(MOUSE_PREFIX):
		if not MOUSE_BUTTONS.has(input.trim_prefix(MOUSE_PREFIX)):
			return "unknown mouse button '%s'; known: %s" % [input, ", ".join(MOUSE_BUTTONS.keys())]
	elif input.begins_with(JOY_PREFIX):
		var raw_joy: String = input.trim_prefix(JOY_PREFIX)
		if not raw_joy.is_valid_int() or raw_joy.to_int() < 0:
			return "unknown joypad button '%s'; use joy:<number> such as joy:0" % input
	elif input.begins_with(AXIS_PREFIX):
		var raw_axis: String = input.trim_prefix(AXIS_PREFIX)
		if raw_axis.length() <= 1 or not (raw_axis.right(1) in ["+", "-"]) \
				or not raw_axis.left(-1).is_valid_int() or raw_axis.left(-1).to_int() < 0:
			return "unknown joypad axis '%s'; use axis:<number>+ or axis:<number>- such as axis:0+" % input
	elif not InputMap.has_action(input):
		return "unknown action '%s'; known: %s. Raw input: key:W, mouse:left, joy:0, axis:0+" % [input, ", ".join(_game_actions())]
	return ""


## Makes exactly [param wanted] (name → strength 0..1) the held inputs.
func hold(wanted: Dictionary) -> void:
	for input: String in _held.keys():
		if not wanted.has(input):
			_send(input, 0.0)
			_held.erase(input)
	for input: String in wanted:
		var strength: float = clampf(float(wanted[input]), 0.0, 1.0)
		if float(_held.get(input, -1.0)) != strength:
			_send(input, strength)
			_held[input] = strength
	Input.flush_buffered_events()


## Presses again what someone else released (a person at the keyboard, the window system).
func keep_held() -> void:
	for input: String in _held:
		if float(_held[input]) > 0.0 and not _is_down(input):
			lost[input] = int(lost.get(input, 0)) + 1
			_send(input, float(_held[input]))
	Input.flush_buffered_events()


## Moves the mouse by [param pixels], as a captured mouse would report it.
func move_mouse(pixels: Vector2) -> void:
	if pixels.is_zero_approx():
		return
	var event: InputEventMouseMotion = InputEventMouseMotion.new()
	event.position = window.size * 0.5
	event.global_position = event.position
	event.relative = pixels
	event.screen_relative = pixels
	# Motion that already waits would be merged with this one.
	Input.flush_buffered_events()
	is_moving_mouse = true
	Input.parse_input_event(event)
	Input.flush_buffered_events()
	is_moving_mouse = false


func _is_down(input: String) -> bool:
	if input.begins_with(KEY_PREFIX):
		return Input.is_physical_key_pressed(_parse_key(input.trim_prefix(KEY_PREFIX))["code"] as Key)
	if input.begins_with(MOUSE_PREFIX):
		var button: int = MOUSE_BUTTONS[input.trim_prefix(MOUSE_PREFIX)]
		# The wheel has no pressed state.
		return button in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN] or Input.is_mouse_button_pressed(button)
	if input.begins_with(JOY_PREFIX):
		return Input.is_joy_button_pressed(0, input.trim_prefix(JOY_PREFIX).to_int() as JoyButton)
	if input.begins_with(AXIS_PREFIX):
		var raw_axis: String = input.trim_prefix(AXIS_PREFIX)
		var axis: JoyAxis = raw_axis.left(-1).to_int() as JoyAxis
		var value: float = Input.get_joy_axis(0, axis)
		var threshold: float = minf(0.05, float(_held.get(input, 0.1)) * 0.5)
		return value > threshold if raw_axis.ends_with("+") else value < -threshold
	return Input.is_action_pressed(input)


func _send(input: String, strength: float) -> void:
	if input.begins_with(KEY_PREFIX):
		var parsed: Dictionary = _parse_key(input.trim_prefix(KEY_PREFIX))
		var key: InputEventKey = InputEventKey.new()
		key.physical_keycode = parsed["code"] as Key
		key.keycode = key.physical_keycode
		key.ctrl_pressed = bool(parsed["ctrl"])
		key.shift_pressed = bool(parsed["shift"])
		key.alt_pressed = bool(parsed["alt"])
		key.meta_pressed = bool(parsed["meta"])
		key.pressed = strength > 0.0
		Input.parse_input_event(key)
	elif input.begins_with(MOUSE_PREFIX):
		var button: InputEventMouseButton = InputEventMouseButton.new()
		button.button_index = MOUSE_BUTTONS[input.trim_prefix(MOUSE_PREFIX)]
		button.pressed = strength > 0.0
		button.position = window.size * 0.5
		button.global_position = button.position
		Input.parse_input_event(button)
	elif input.begins_with(JOY_PREFIX):
		var pad: InputEventJoypadButton = InputEventJoypadButton.new()
		pad.device = 0
		pad.button_index = input.trim_prefix(JOY_PREFIX).to_int() as JoyButton
		pad.pressed = strength > 0.0
		pad.pressure = strength
		Input.parse_input_event(pad)
	elif input.begins_with(AXIS_PREFIX):
		var raw_axis: String = input.trim_prefix(AXIS_PREFIX)
		var stick: InputEventJoypadMotion = InputEventJoypadMotion.new()
		stick.device = 0
		stick.axis = raw_axis.left(-1).to_int() as JoyAxis
		stick.axis_value = 0.0 if strength <= 0.0 else (strength if raw_axis.ends_with("+") else -strength)
		Input.parse_input_event(stick)
	else:
		var action: InputEventAction = InputEventAction.new()
		action.action = input
		action.pressed = strength > 0.0
		action.strength = strength
		Input.parse_input_event(action)


func _parse_key(raw: String) -> Dictionary:
	var out: Dictionary = {"code": KEY_NONE, "ctrl": false, "shift": false, "alt": false, "meta": false, "error": ""}
	if raw.contains("+") and raw != "+":
		var parts: PackedStringArray = raw.split("+")
		for index: int in parts.size() - 1:
			match parts[index].to_lower():
				"ctrl", "control":
					out["ctrl"] = true
				"shift":
					out["shift"] = true
				"alt":
					out["alt"] = true
				"meta", "cmd", "command":
					out["meta"] = true
				_:
					out["error"] = "unknown modifier '%s' in 'key:%s'; use Ctrl, Shift, Alt, Meta" % [parts[index], raw]
					return out
		out["code"] = OS.find_keycode_from_string(parts[parts.size() - 1])
	else:
		out["code"] = OS.find_keycode_from_string(raw)
	if out["code"] == KEY_NONE:
		out["error"] = "unknown key 'key:%s'; use Godot key names such as key:W, key:Space, key:Ctrl+S" % raw
	return out


func _game_actions() -> PackedStringArray:
	var out: PackedStringArray = PackedStringArray()
	for action: StringName in InputMap.get_actions():
		if not String(action).begins_with("ui_"):
			out.append(action)
	return out
