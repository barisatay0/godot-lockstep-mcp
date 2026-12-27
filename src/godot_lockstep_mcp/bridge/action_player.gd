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

var bridge: RuntimeBridge
var ui: UiInspector


## Runs steps of [code]{click | click_at, within_frames, text, hold, look, frames, until}[/code]. Ends early when
## [code]until[/code] comes true, or with a [code]problem[/code] when a step cannot be done.
func act(params: Dictionary) -> Dictionary:
	var steps: Array = params.get("steps", [])
	var total: int = 0
	var conditions: Array[RefCounted] = []
	for index: int in steps.size():
		var step: Dictionary = steps[index]
		total += maxi(int(step.get("frames", 1)), 1)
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
	var run: Dictionary = {"frames": 0, "met": false, "look": Vector2.ZERO, "condition": null, "step_met": false}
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
		return is_done

	var problem: String = ""
	var warnings: PackedStringArray = PackedStringArray()
	var record: Dictionary = {"clicks": {}, "done": 0, "extra_frames": 0}
	for index: int in steps.size():
		var step: Dictionary = steps[index]
		var began: int = run["frames"]
		run["look"] = Vector2.ZERO
		if step.has("click") or step.has("click_at") or step.has("text"):
			bridge.input.hold({})
			var clicked: Dictionary = await click(step)
			if clicked.has("problem"):
				problem = clicked["problem"]
			else:
				record["clicks"][str(index)] = clicked["record"]
				if clicked.has("warning"):
					warnings.append("step %d: %s" % [index + 1, clicked["warning"]])
		if problem.is_empty() and not bool(run["met"]):
			var frames: int = maxi(int(step.get("frames", 1)), 1)
			var look: Array = step.get("look", [0.0, 0.0])
			run["look"] = Vector2(float(look[0]), float(look[1])) / frames
			run["condition"] = conditions[index]
			run["step_met"] = false
			bridge.input.hold(step.get("hold", {}))
			_look(run["look"] as Vector2)
			await bridge.advance(frames)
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


## Clicks a control or a place and types. Waits up to [code]within_frames[/code] for the control to show up.
## Answers [code]{problem}[/code], or [code]{hit?, at?, warning?, record}[/code].
func click(params: Dictionary) -> Dictionary:
	var viewport: Viewport = bridge.get_window()
	var out: Dictionary = {"record": {}}
	var waited: int = 0
	if params.has("click") or params.has("click_at"):
		var control: Control = null
		var at: Vector2 = Vector2.ZERO
		if params.has("click"):
			var target: String = str(params["click"])
			control = ui.find_control(target)
			while control == null and waited < int(params.get("within_frames", 0)):
				waited += 1
				await bridge.advance(1)
				control = ui.find_control(target)
			if control != null and ui.scroll_to(control):
				await bridge.advance(SCROLL_FRAMES)
			if control == null:
				return {"problem": "nothing visible matches '%s'%s" % [target, _suggest()], "waited": waited}
			if not _is_in_view(control):
				return {"problem": "%s is out of view" % ui.describe(control), "waited": waited}
			viewport = control.get_viewport()
			at = UiInspector.centre_of(control)
			out["record"] = _lasting_target(control, at)
		else:
			at = Vector2(float(params["click_at"][0]), float(params["click_at"][1]))
			out["record"] = {"click_at": [at.x, at.y]}
		var hit: Control = _press(viewport, at, true)
		out["at"] = at
		out["hit"] = ui.describe(hit) if hit != null else "nothing"
		if control != null and hit != control and (hit == null or not control.is_ancestor_of(hit)):
			out["warning"] = "%s covers the target, so it probably did not get the click" % out["hit"]
		await bridge.advance(PRESS_FRAMES)
		_press(viewport, at, false)
		await bridge.advance(PRESS_FRAMES)
	if params.has("text"):
		var field: Control = viewport.gui_get_focus_owner()
		if field is LineEdit:
			(field as LineEdit).select_all()
			out["record"]["secret"] = (field as LineEdit).secret
		elif field is TextEdit:
			(field as TextEdit).select_all()
		else:
			out["warning"] = "no text field has the focus, so the text probably went nowhere"
		_type(viewport, str(params["text"]))
	return out


## Presses or releases the left button; returns the control under the mouse.
func _press(viewport: Viewport, at: Vector2, pressed: bool) -> Control:
	if pressed:
		var motion: InputEventMouseMotion = InputEventMouseMotion.new()
		motion.position = at
		motion.global_position = at
		viewport.push_input(motion, true)
	var hit: Control = viewport.gui_get_hovered_control()
	var button: InputEventMouseButton = InputEventMouseButton.new()
	button.button_index = MOUSE_BUTTON_LEFT
	button.button_mask = MOUSE_BUTTON_MASK_LEFT if pressed else 0
	button.pressed = pressed
	button.position = at
	button.global_position = at
	viewport.push_input(button, true)
	return hit


## Types over the selected text; a line break is the Enter key.
func _type(viewport: Viewport, text: String) -> void:
	_tap_key(viewport, KEY_BACKSPACE, 0)
	for letter: String in text:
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
func _lasting_target(control: Control, at: Vector2) -> Dictionary:
	var lasting: String = ui.lasting_name(control)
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
