extends RefCounted
## What the MCP server can ask of the running game. Every command answers [code]{result}[/code] or
## [code]{error}[/code], some with a [code]record[/code] for the server's scenario recorder. The descriptions
## for the agent live in tools.py.

const RuntimeBridge = preload("runtime_bridge.gd")
const ActionPlayer = preload("action_player.gd")
const JsonValues = preload("json_values.gd")
const LiveScript = preload("live_script.gd")
const NodeInspector = preload("node_inspector.gd")
const PerfMeter = preload("perf_meter.gd")
const UiInspector = preload("ui_inspector.gd")

const JPEG_QUALITY: float = 0.85
const LATE_RESIZE_FRAMES: int = 3

var bridge: RuntimeBridge

var _ui: UiInspector = UiInspector.new()
var _player: ActionPlayer = ActionPlayer.new()


func setup(owner: RuntimeBridge) -> void:
	bridge = owner
	_ui.root = owner.get_window()
	_player.bridge = owner
	_player.ui = _ui


func execute(method: String, params: Dictionary) -> Dictionary:
	match method:
		"ready":
			return await _wait_for_scene(params)
		"state":
			return {"result": _snapshot()}
		"act":
			return await _player.act(params)
		"click":
			return await _click(params)
		"check":
			return _check(params)
		"screenshot":
			return _screenshot(params)
		"ui":
			return {"result": _ui.list_controls(bool(params.get("interactive_only", false)), str(params.get("filter", "")),
					bool(params.get("paths", false)))}
		"eval":
			return await _eval(params)
		"tree":
			return NodeInspector.inspect(bridge.get_tree().root, params)
		"perf":
			var meter: PerfMeter = PerfMeter.new()
			meter.bridge = bridge
			return await meter.measure(clampi(int(params.get("frames", 300)), 10, 10000))
		"quit":
			bridge.get_tree().quit.call_deferred()
			return {"result": "closing"}
	return {"error": "unknown method '%s'" % method}


func _wait_for_scene(params: Dictionary) -> Dictionary:
	bridge.speed = float(params.get("speed", 2.0))
	var wanted: String = bridge.target_scene
	if wanted.is_empty():
		return {"error": "the project has no main_scene; pass 'scene' to start"}
	var opened: Callable = func() -> bool:
		var scene: Node = bridge.get_tree().current_scene
		return scene != null and scene.is_node_ready() and (scene.scene_file_path == wanted \
				or (not bridge.host_scene_path.is_empty() and not scene.scene_file_path.is_empty() \
				and scene.scene_file_path != bridge.host_scene_path))
	if not bool(opened.call()):
		bridge.on_frame = opened
		await bridge.advance(int(params.get("max_frames", 3600)))
		bridge.on_frame = Callable()
	if not bool(opened.call()):
		return {"error": "the scene %s did not open" % wanted}
	var size: Array = params.get("window", [])
	var wanted_size: Vector2i = Vector2i(int(size[0]), int(size[1])) if size.size() == 2 else bridge.get_window().size
	bridge.keep_window(wanted_size)
	await bridge.advance(int(params.get("settle_frames", 30)))
	if bridge.keep_window(wanted_size):  # The game applied its own window settings late.
		await bridge.advance(LATE_RESIZE_FRAMES)
	return {"result": _snapshot()}


func _snapshot() -> Dictionary:
	return bridge.ask_probe(&"snapshot", [bridge.get_tree()])


func _click(params: Dictionary) -> Dictionary:
	var done: Dictionary = await _player.click(params)
	if done.has("problem"):
		return {"error": done["problem"], "record": {"frames": done["waited"]}}
	await bridge.advance(int(params.get("frames", 1)))
	var record: Dictionary = done["record"]
	done.erase("record")
	return {"result": done, "record": record}


## Whether an expression is true; a scenario repeats the question.
func _check(params: Dictionary) -> Dictionary:
	var asked: RefCounted = LiveScript.compile_expression(str(params["expression"]), bridge.get_tree())
	if asked == null:
		return {"error": "'expression' does not compile"}
	var result: Dictionary = {"passed": bool(asked.call(&"run"))}
	if params.has("show"):
		var shown: RefCounted = LiveScript.compile_expression(str(params["show"]), bridge.get_tree())
		if shown == null:
			return {"error": "'show' does not compile"}
		result["value"] = JsonValues.encode(shown.call(&"run"))
	return {"result": result}


## The last finished frame. Costs no game time.
func _screenshot(params: Dictionary) -> Dictionary:
	var image: Image = bridge.get_window().get_texture().get_image()
	if image == null or image.is_empty():
		return {"error": "no picture (headless?)"}
	var canvas: Vector2 = bridge.get_window().get_visible_rect().size
	if params.has("region"):
		var region: Variant = params["region"]
		if not (region is Array) or (region as Array).size() != 4:
			return {"error": "'region' must be [x, y, width, height]"}
		if canvas.x <= 0.0 or canvas.y <= 0.0:
			return {"error": "the canvas has zero size"}
		var rect_values: Array = region as Array
		var scale: Vector2 = Vector2(image.get_size()) / canvas
		var wanted: Rect2 = Rect2(float(rect_values[0]), float(rect_values[1]), float(rect_values[2]), float(rect_values[3]))
		var cut: Rect2i = Rect2i(Rect2(wanted.position * scale, wanted.size * scale)) \
				.intersection(Rect2i(Vector2i.ZERO, image.get_size()))
		if not cut.has_area():
			return {"error": "the region is outside the canvas %s" % canvas}
		image = image.get_region(cut)
	var save_as: String = str(params["save_as"]) if params.has("save_as") and params["save_as"] != null else ""
	if not save_as.is_empty():
		var save_failed: Error = _save_image(image, save_as)
		if save_failed != OK:
			return {"error": "could not write %s (%s)" % [save_as, error_string(save_failed)]}
	var width: int = maxi(int(params.get("max_width", 1280)), 1)
	if image.get_width() > width:
		image.resize(width, maxi(roundi(float(image.get_height()) * width / image.get_width()), 1), Image.INTERPOLATE_LANCZOS)
	var path: String = str(params["path"])
	var failed: Error = _save_image(image, path)
	if failed != OK:
		return {"error": "could not write %s (%s)" % [path, error_string(failed)]}
	var result: Dictionary = {"path": path, "image_size": image.get_size(), "canvas_size": canvas}
	if not save_as.is_empty():
		result["saved_as"] = save_as
	return {"result": result}


static func _save_image(image: Image, path: String) -> Error:
	return image.save_png(path) if path.to_lower().ends_with(".png") else image.save_jpg(path, JPEG_QUALITY)


func _eval(params: Dictionary) -> Dictionary:
	var made: RefCounted = LiveScript.compile(str(params["body"]), bridge.get_tree())
	if made == null:
		return {"error": "does not compile (script line N is your line N-%d)" % LiveScript.LINE_OFFSET}
	var value: Variant = await made.call(&"run")
	var frames: int = int(params.get("frames", 0))
	await bridge.advance(frames)
	return {"result": {"value": JsonValues.encode(value)}, "record": {"frames": frames}}
