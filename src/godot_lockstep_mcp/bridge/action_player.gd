extends RefCounted
## Plays the game for the agent: clicks, typed text, held inputs and turns of the view, step after step.

const RuntimeBridge = preload("runtime_bridge.gd")
const LiveScript = preload("live_script.gd")
const UiInspector = preload("ui_inspector.gd")
const FilmStrip = preload("film_strip.gd")
const SoundListener = preload("sound_listener.gd")

const MAX_SAMPLES: int = 60
const SAMPLE_EVERY_FRAMES: int = 15
const PRESS_FRAMES: int = 3
const SCROLL_FRAMES: int = 2
## So many controls are named when a click finds nothing.
const MAX_SUGGESTIONS: int = 12
const CLICK_BUTTONS: Dictionary = {
	"left": MOUSE_BUTTON_LEFT, "right": MOUSE_BUTTON_RIGHT, "middle": MOUSE_BUTTON_MIDDLE,
}
const CLICK_MASKS: Dictionary = {
	"left": MOUSE_BUTTON_MASK_LEFT, "right": MOUSE_BUTTON_MASK_RIGHT, "middle": MOUSE_BUTTON_MASK_MIDDLE,
}

var bridge: RuntimeBridge
var ui: UiInspector


## Runs steps of [code]{click | click_at | hover | hover_at, button, double, scroll, drag_from, drag_to,
## within_frames, text, hold, look, frames, until}[/code]. Ends early when [code]until[/code] comes true,
## or with a [code]problem[/code] when a step cannot be done.
func act(params: Dictionary) -> Dictionary:
	var steps: Array = params.get("steps", [])
	var total: int = 0
	var conditions: Array[RefCounted] = []
	for index: int in steps.size():
		var step: Dictionary = steps[index]
		total += maxi(int(step.get("frames", 1)), 1)
		if step.has("button"):
			var btn_name: String = str(step["button"]).to_lower()
			if not CLICK_BUTTONS.has(btn_name):
				return {"error": "unknown mouse button '%s' in step %d; use left, right, or middle" % [step["button"], index + 1]}
		if step.has("drag_from") or step.has("drag_to"):
			var drag_from_val: Variant = step.get("drag_from")
			var drag_to_val: Variant = step.get("drag_to")
			if not (drag_from_val is Array) or (drag_from_val as Array).size() < 2 \
					or not (drag_to_val is Array) or (drag_to_val as Array).size() < 2:
				return {"error": "step %d: drag_from and drag_to must both be [x, y]" % (index + 1)}
		for action: String in step.get("hold", {}):
			var unknown: String = bridge.input.explain_problem(action)
			if not unknown.is_empty():
				return {"error": unknown}
		conditions.append(_compile(step.get("until", "")))
		if conditions[index] == null and step.has("until"):
			return {"error": "'until' of step %d does not compile" % (index + 1)}
	var until: RefCounted = _compile(params.get("until", ""))
	if until == null and params.has("until"):
		return {"error": "'until' does not compile"}
	var track: RefCounted = _compile(params.get("track", ""))
	if track == null and params.has("track"):
		return {"error": "'track' does not compile"}

	var every: int = maxi(ceili(float(total) / MAX_SAMPLES), SAMPLE_EVERY_FRAMES)
	var run: Dictionary = {"frames": 0, "met": false, "look": Vector2.ZERO, "drag": null, "condition": null, "step_met": false}
	var samples: Array = []
	var film: FilmStrip = FilmStrip.new(bridge.get_window(), int(params["film"])) if params.has("film") else null
	var sounds: SoundListener = SoundListener.new(bridge.get_tree())
	bridge.on_frame = func() -> bool:
		run["frames"] = int(run["frames"]) + 1
		sounds.listen()
		if film != null:
			film.watch(int(run["frames"]), bridge.fps)
		if track != null and int(run["frames"]) % every == 0:
			samples.append([snappedf(float(run["frames"]) / bridge.fps, 0.01), track.call(&"run")])
		run["met"] = until != null and bool(until.call(&"run"))
		var condition: RefCounted = run["condition"]
		run["step_met"] = condition != null and bool(condition.call(&"run"))
		var is_done: bool = bool(run["met"]) or bool(run["step_met"])
		if not is_done and bridge.get_frames_left() > 0:
			_look(run["look"] as Vector2)
			if run["drag"] != null:
				_step_drag(run["drag"] as Dictionary)
		return is_done

	var problem: String = ""
	var warnings: PackedStringArray = PackedStringArray()
	var record: Dictionary = {"clicks": {}, "done": 0, "extra_frames": 0}
	var stop_waiting: Callable = func() -> bool: return bool(run["met"])
	for index: int in steps.size():
		var step: Dictionary = steps[index]
		var began: int = run["frames"]
		run["look"] = Vector2.ZERO
		run["drag"] = null
		if step.has("click") or step.has("click_at") or step.has("hover") or step.has("hover_at") \
				or step.has("text") or step.has("scroll"):
			bridge.input.hold({})
			var clicked: Dictionary = await click(step, stop_waiting)
			if clicked.has("problem"):
				problem = clicked["problem"]
			elif not bool(clicked.get("stopped", false)):
				if not (clicked["record"] as Dictionary).is_empty():
					record["clicks"][str(index)] = clicked["record"]
				if clicked.has("warning"):
					warnings.append("step %d: %s" % [index + 1, clicked["warning"]])
		if problem.is_empty() and not bool(run["met"]):
			var frames: int = maxi(int(step.get("frames", 1)), 1)
			var look: Variant = step.get("look", [0.0, 0.0])
			if look is Array and (look as Array).size() >= 2:
				var look_arr: Array = look as Array
				run["look"] = Vector2(float(look_arr[0]), float(look_arr[1])) / frames
			run["condition"] = conditions[index]
			run["step_met"] = false
			bridge.input.hold(step.get("hold", {}))
			_look(run["look"] as Vector2)
			var is_drag: bool = step.has("drag_from") and step.has("drag_to")
			var drag_viewport: Viewport = bridge.get_window()
			var drag_btn_index: MouseButton = MOUSE_BUTTON_LEFT
			var drag_btn_mask: int = MOUSE_BUTTON_MASK_LEFT
			if is_drag:
				var drag_btn_name: String = str(step.get("button", "left")).to_lower()
				drag_btn_index = CLICK_BUTTONS[drag_btn_name]
				drag_btn_mask = int(CLICK_MASKS[drag_btn_name])
				var from_arr: Array = step["drag_from"] as Array
				var to_arr: Array = step["drag_to"] as Array
				var from_pos: Vector2 = Vector2(float(from_arr[0]), float(from_arr[1]))
				var to_pos: Vector2 = Vector2(float(to_arr[0]), float(to_arr[1]))
				_press(drag_viewport, from_pos, true, drag_btn_index, drag_btn_mask, false)
				var drag_state: Dictionary = {
					"viewport": drag_viewport, "from": from_pos, "to": to_pos,
					"pos": from_pos, "step": 0, "total": frames, "mask": drag_btn_mask,
				}
				run["drag"] = drag_state
				_step_drag(drag_state)
			await bridge.advance(frames)
			if is_drag:
				var drag_end: Vector2 = (run["drag"] as Dictionary)["pos"] as Vector2
				run["drag"] = null
				_press(drag_viewport, drag_end, false, drag_btn_index, drag_btn_mask, false)
				if not bool(run["met"]) and not bool(run["step_met"]):
					await bridge.advance(PRESS_FRAMES)
			run["condition"] = null
			if conditions[index] != null and not bool(run["step_met"]) and not bool(run["met"]):
				problem = "'%s' did not come true within %.1f s" % [step["until"], float(frames) / bridge.fps]
		if not problem.is_empty():
			problem = "step %d: %s" % [index + 1, problem]
			record["extra_frames"] = int(run["frames"]) - began
			break
		record["done"] = index + 1
		if bool(run["met"]):
			break
	run["drag"] = null
	bridge.on_frame = Callable()
	_stop_looking()
	if not bool(params.get("keep_holding", false)):
		bridge.input.hold({})

	var result: Dictionary = {"frames": run["frames"], "game_seconds": float(run["frames"]) / bridge.fps}
	if not problem.is_empty():
		result["problem"] = problem
	if not warnings.is_empty():
		result["warnings"] = warnings
	if until != null:
		result["until_met"] = run["met"]
	if not bridge.input.lost.is_empty():
		result["released_by_others"] = bridge.input.lost
		bridge.input.lost = {}
	if track != null:
		result["track"] = samples
	var heard: Dictionary = sounds.finish()
	if not heard.is_empty():
		result["sounds"] = heard
	if film != null and film.save(str(params["film_path"])) == OK:
		result["film_seconds"] = film.times
	result["state"] = bridge.ask_probe(&"snapshot", [bridge.get_tree()])
	return {"result": result, "record": record}


## Clicks or hovers a control or a place, scrolls and types. Waits up to [code]within_frames[/code] for
## the control to show up. Answers [code]{problem}[/code], or [code]{hit?, at?, warning?, record}[/code].
func click(params: Dictionary, should_stop: Callable = Callable()) -> Dictionary:
	var btn_name: String = str(params.get("button", "left")).to_lower()
	if not CLICK_BUTTONS.has(btn_name):
		return {"problem": "unknown mouse button '%s'; use left, right, or middle" % btn_name, "waited": 0}
	var btn_index: MouseButton = CLICK_BUTTONS[btn_name]
	var btn_mask: int = int(CLICK_MASKS[btn_name])
	var is_hover: bool = params.has("hover_at") or (params.has("hover") and (params["hover"] is String or bool(params["hover"])))
	var is_double: bool = bool(params.get("double", false)) and not is_hover
	var has_target: bool = params.has("click") or (params.has("hover") and params["hover"] is String)
	var has_pos: bool = params.has("click_at") or params.has("hover_at")
	var has_pointer: bool = has_target or has_pos

	var viewport: Viewport = bridge.get_window()
	var out: Dictionary = {"record": {}}
	var waited: int = 0
	var at: Vector2 = Vector2.ZERO
	if has_pointer:
		var control: Control = null
		if has_target:
			var target: String = str(params["hover"] if (params.has("hover") and params["hover"] is String) else params["click"])
			control = ui.find_control(target)
			while control == null and waited < int(params.get("within_frames", 0)):
				if should_stop.is_valid() and bool(should_stop.call()):
					return {"record": {}, "waited": waited, "stopped": true}
				waited += 1
				await bridge.advance(1)
				if should_stop.is_valid() and bool(should_stop.call()):
					return {"record": {}, "waited": waited, "stopped": true}
				control = ui.find_control(target)
			if control != null and ui.scroll_to(control):
				waited += SCROLL_FRAMES
				await bridge.advance(SCROLL_FRAMES)
			if control == null:
				return {"problem": "nothing visible matches '%s'%s" % [target, _suggest()], "waited": waited}
			if not _is_in_view(control):
				return {"problem": "%s is out of view" % ui.describe(control), "waited": waited}
			viewport = control.get_viewport()
			at = UiInspector.centre_of(control)
			out["record"] = _lasting_target(control, at, is_hover)
		else:
			var pos_val: Variant = params["hover_at"] if params.has("hover_at") else params["click_at"]
			if not (pos_val is Array) or (pos_val as Array).size() < 2:
				return {"problem": "position must be [x, y]", "waited": waited}
			var pos_arr: Array = pos_val as Array
			at = Vector2(float(pos_arr[0]), float(pos_arr[1]))
			out["record"] = {"hover_at": [at.x, at.y]} if is_hover else {"click_at": [at.x, at.y]}
		if is_hover:
			var hit: Control = _hover(viewport, at)
			out["at"] = at
			out["hit"] = ui.describe(hit) if hit != null else "nothing"
			if control != null and hit != control and (hit == null or not control.is_ancestor_of(hit)):
				out["warning"] = "%s covers the target, so it probably did not get the hover" % out["hit"]
			await bridge.advance(PRESS_FRAMES)
		else:
			var hit: Control = _press(viewport, at, true, btn_index, btn_mask, false)
			out["at"] = at
			out["hit"] = ui.describe(hit) if hit != null else "nothing"
			if control is BaseButton and (control as BaseButton).disabled:
				out["warning"] = "%s is disabled" % ui.describe(control)
			elif control != null and hit != control and (hit == null or not control.is_ancestor_of(hit)):
				out["warning"] = "%s covers the target, so it probably did not get the click" % out["hit"]
			await bridge.advance(PRESS_FRAMES)
			_press(viewport, at, false, btn_index, btn_mask, false)
			await bridge.advance(PRESS_FRAMES)
			if is_double and not (should_stop.is_valid() and bool(should_stop.call())):
				_press(viewport, at, true, btn_index, btn_mask, true)
				await bridge.advance(PRESS_FRAMES)
				_press(viewport, at, false, btn_index, btn_mask, false)
				await bridge.advance(PRESS_FRAMES)
	if params.has("scroll") and params["scroll"] != null:
		var scroll_amount: int = roundi(float(params["scroll"]))
		if scroll_amount != 0:
			if not has_pointer:
				at = viewport.get_visible_rect().size * 0.5
				_hover(viewport, at)
				out["at"] = at
			_scroll_wheel(viewport, at, scroll_amount)
			await bridge.advance(PRESS_FRAMES)
	if params.has("text"):
		var field: Control = viewport.gui_get_focus_owner()
		if field == null:
			for node: Node in bridge.get_tree().root.find_children("*", "SubViewport", true, false):
				var sub: SubViewport = node as SubViewport
				var sub_focus: Control = sub.gui_get_focus_owner()
				if sub_focus != null:
					viewport = sub
					field = sub_focus
					break
		if field is LineEdit:
			(field as LineEdit).select_all()
			out["record"]["secret"] = (field as LineEdit).secret
		elif field is TextEdit:
			(field as TextEdit).select_all()
		else:
			out["warning"] = "no text field has the focus, so the text probably went nowhere"
		_type(viewport, str(params["text"]))
	return out


## Moves the mouse without pressing any button; returns the control under the mouse.
func _hover(viewport: Viewport, at: Vector2) -> Control:
	var motion: InputEventMouseMotion = InputEventMouseMotion.new()
	motion.position = at
	motion.global_position = at
	viewport.push_input(motion, true)
	return viewport.gui_get_hovered_control()


## Presses or releases a mouse button; returns the control under the mouse.
func _press(viewport: Viewport, at: Vector2, pressed: bool, button_index: MouseButton = MOUSE_BUTTON_LEFT,
		button_mask: int = MOUSE_BUTTON_MASK_LEFT, double_click: bool = false) -> Control:
	if pressed:
		var motion: InputEventMouseMotion = InputEventMouseMotion.new()
		motion.position = at
		motion.global_position = at
		viewport.push_input(motion, true)
	var hit: Control = viewport.gui_get_hovered_control()
	var button: InputEventMouseButton = InputEventMouseButton.new()
	button.button_index = button_index
	button.button_mask = button_mask if pressed else 0
	button.pressed = pressed
	button.double_click = double_click and pressed
	button.position = at
	button.global_position = at
	viewport.push_input(button, true)
	return hit


func _scroll_wheel(viewport: Viewport, at: Vector2, amount: int) -> void:
	var button_index: MouseButton = MOUSE_BUTTON_WHEEL_UP if amount > 0 else MOUSE_BUTTON_WHEEL_DOWN
	var ticks: int = absi(amount)
	for _i: int in ticks:
		for pressed: bool in [true, false]:
			var event: InputEventMouseButton = InputEventMouseButton.new()
			event.button_index = button_index
			event.pressed = pressed
			event.factor = 1.0
			event.position = at
			event.global_position = at
			viewport.push_input(event, true)


func _step_drag(drag: Dictionary) -> void:
	var step_num: int = int(drag["step"]) + 1
	var total: int = maxi(int(drag["total"]), 1)
	if step_num > total:
		return
	drag["step"] = step_num
	var prev: Vector2 = drag["pos"] as Vector2
	var next: Vector2 = (drag["from"] as Vector2).lerp(drag["to"] as Vector2, float(step_num) / float(total))
	drag["pos"] = next
	var motion: InputEventMouseMotion = InputEventMouseMotion.new()
	motion.position = next
	motion.global_position = next
	motion.relative = next - prev
	motion.screen_relative = next - prev
	motion.button_mask = int(drag["mask"])
	(drag["viewport"] as Viewport).push_input(motion, true)


## Types over the selected text; a line break is the Enter key.
func _type(viewport: Viewport, text: String) -> void:
	_tap_key(viewport, KEY_BACKSPACE, 0)
	for letter: String in text:
		if letter == "\r":
			continue
		if letter == "\n":
			_tap_key(viewport, KEY_ENTER, 0)
		else:
			_tap_key(viewport, KEY_NONE, letter.unicode_at(0))


func _tap_key(viewport: Viewport, code: Key, letter: int) -> void:
	for pressed: bool in [true, false]:
		var key: InputEventKey = InputEventKey.new()
		key.keycode = code
		key.physical_keycode = code
		key.unicode = letter if pressed else 0
		key.pressed = pressed
		viewport.push_input(key, true)


## How a scenario can find the control again: ids and generated node names change from run to run.
func _lasting_target(control: Control, at: Vector2, is_hover: bool = false) -> Dictionary:
	var lasting: String = ui.lasting_name(control)
	if is_hover:
		return {"hover": lasting} if not lasting.is_empty() else {"hover_at": [at.x, at.y]}
	return {"click": lasting} if not lasting.is_empty() else {"click_at": [at.x, at.y]}


func _is_in_view(control: Control) -> bool:
	return control != null and control.get_viewport().get_visible_rect().has_point(UiInspector.centre_of(control))


func _suggest() -> String:
	var names: PackedStringArray = ui.pressable_names(MAX_SUGGESTIONS)
	return "; there is nothing to click" if names.is_empty() else "; there is: " + ", ".join(names)


func _compile(expression: Variant) -> RefCounted:
	return null if str(expression).is_empty() else LiveScript.compile_expression(str(expression), bridge.get_tree())


## One frame of turning the view: the project's own way, else mouse motion.
func _look(amount: Vector2) -> void:
	if amount.is_zero_approx():
		return
	if bridge.probe != null and bridge.probe.has_method(&"look"):
		bridge.ask_probe(&"look", [amount])
		return
	if bridge.game_captures_mouse and not bridge.is_looking:
		bridge.is_looking = true
		Input.mouse_mode = Input.MOUSE_MODE_CAPTURED
	bridge.input.move_mouse(amount)


func _stop_looking() -> void:
	if bridge.is_looking:
		bridge.is_looking = false
		# Still captured? Otherwise the game let go of it in the meantime.
		bridge.game_captures_mouse = false
		bridge.release_mouse()
