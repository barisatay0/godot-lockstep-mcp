extends RefCounted
## What the MCP server can ask of the running game. Every command answers [code]{result}[/code] or
## [code]{error}[/code]; the descriptions for the agent live in tools.py.

const RuntimeBridge = preload("runtime_bridge.gd")
const JsonValues = preload("json_values.gd")
const LiveScript = preload("live_script.gd")
const UiInspector = preload("ui_inspector.gd")
const NodeInspector = preload("node_inspector.gd")

const MAX_SAMPLES: int = 60
const PRESS_FRAMES: int = 3
const WARM_UP_FRAMES: int = 10
## A frame rate looks limited when p5 to p95 lie this close together and the work fills less than this much.
const LIMITED_SPREAD: float = 0.05
const LIMITED_WORK: float = 0.6
const JPEG_QUALITY: float = 0.85

var bridge: RuntimeBridge


func execute(method: String, params: Dictionary) -> Dictionary:
	match method:
		"ready":
			return await _wait_for_scene(params)
		"state":
			return {"result": _snapshot()}
		"act":
			return await _act(params)
		"screenshot":
			return _screenshot(params)
		"ui":
			return {"result": UiInspector.list_controls(bridge.get_window(),
					bool(params.get("interactive_only", false)), str(params.get("filter", "")))}
		"click":
			return await _click(params)
		"eval":
			return await _eval(params)
		"tree":
			return NodeInspector.inspect(bridge.get_tree().root, params)
		"perf":
			return await _measure(params)
		"quit":
			bridge.get_tree().quit.call_deferred()
			return {"result": "closing"}
	return {"error": "unknown method '%s'" % method}


# ── Time and input ───────────────────────────────────────────────────────────

func _wait_for_scene(params: Dictionary) -> Dictionary:
	bridge.speed = float(params.get("speed", 2.0))
	var wanted: String = bridge.target_scene
	var opened: Callable = func() -> bool:
		var scene: Node = bridge.get_tree().current_scene
		return scene != null and scene.scene_file_path == wanted and scene.is_node_ready()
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
		await bridge.advance(PRESS_FRAMES)
	return {"result": _snapshot()}


## Holds actions and turns the view for a stretch of game time, step after step.
func _act(params: Dictionary) -> Dictionary:
	var steps: Array = params.get("steps", [])
	var total: int = 0
	for step: Dictionary in steps:
		total += maxi(int(step.get("frames", 1)), 1)
		for action: String in step.get("hold", {}):
			var problem: String = bridge.input.explain_problem(action)
			if not problem.is_empty():
				return {"error": problem}
	var until: RefCounted = null
	if not str(params.get("until", "")).is_empty():
		until = LiveScript.compile_expression(str(params["until"]), bridge.get_tree())
		if until == null:
			return {"error": "'until' does not compile"}
	var track: RefCounted = null
	if not str(params.get("track", "")).is_empty():
		track = LiveScript.compile_expression(str(params["track"]), bridge.get_tree())
		if track == null:
			return {"error": "'track' does not compile"}
	var every: int = maxi(ceili(float(total) / MAX_SAMPLES), int(params.get("track_every_frames", 15)))
	var run: Dictionary = {"frames": 0, "met": false, "look": Vector2.ZERO}
	var samples: Array = []
	bridge.on_frame = func() -> bool:
		run["frames"] = int(run["frames"]) + 1
		if track != null and int(run["frames"]) % every == 0:
			samples.append([snappedf(float(run["frames"]) / bridge.fps, 0.01), track.call(&"run")])
		run["met"] = until != null and bool(until.call(&"run"))
		if not bool(run["met"]) and bridge.get_frames_left() > 0:
			_look(run["look"] as Vector2)
		return bool(run["met"])
	for step: Dictionary in steps:
		var frames: int = maxi(int(step.get("frames", 1)), 1)
		var look: Array = step.get("look", [0.0, 0.0])
		run["look"] = Vector2(float(look[0]), float(look[1])) / frames
		bridge.input.hold(step.get("hold", {}))
		_look(run["look"] as Vector2)
		await bridge.advance(frames)
		if bool(run["met"]):
			break
	bridge.on_frame = Callable()
	_stop_looking()
	if not bool(params.get("keep_holding", false)):
		bridge.input.hold({})
	var result: Dictionary = {
		"frames": run["frames"],
		"game_seconds": float(run["frames"]) / bridge.fps,
		"state": _snapshot(),
	}
	if not bridge.input.lost.is_empty():
		result["released_by_others"] = bridge.input.lost
		bridge.input.lost = {}
	if until != null:
		result["until_met"] = run["met"]
	if track != null:
		result["track"] = samples
	return {"result": result}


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


func _snapshot() -> Dictionary:
	return bridge.ask_probe(&"snapshot", [bridge.get_tree()])


func _click(params: Dictionary) -> Dictionary:
	var viewport: Viewport = bridge.get_window()
	var at: Vector2 = Vector2(float(params.get("x", 0.0)), float(params.get("y", 0.0)))
	var control: Control = null
	if params.has("target"):
		control = UiInspector.find_control(bridge.get_window(), str(params["target"]))
		if control == null:
			return {"error": "nothing visible matches '%s'; see the ui tool" % params["target"]}
		viewport = control.get_viewport()
		at = UiInspector.centre_of(control)
		if not viewport.get_visible_rect().has_point(at):
			return {"error": "%s is scrolled out of view" % control.get_path()}
	var motion: InputEventMouseMotion = InputEventMouseMotion.new()
	motion.position = at
	motion.global_position = at
	viewport.push_input(motion, true)
	var hit: Control = viewport.gui_get_hovered_control()
	var hit_name: String = JsonValues.describe(hit) if hit != null else "nothing"
	var blocked: bool = control != null and hit != control and (hit == null or not control.is_ancestor_of(hit))
	for pressed: bool in [true, false]:
		var button: InputEventMouseButton = InputEventMouseButton.new()
		button.button_index = MOUSE_BUTTON_LEFT
		button.button_mask = MOUSE_BUTTON_MASK_LEFT if pressed else 0
		button.pressed = pressed
		button.position = at
		button.global_position = at
		viewport.push_input(button, true)
		await bridge.advance(PRESS_FRAMES)
	for letter: String in str(params.get("text", "")):
		var key: InputEventKey = InputEventKey.new()
		key.unicode = letter.unicode_at(0)
		key.pressed = true
		viewport.push_input(key, true)
	await bridge.advance(int(params.get("settle_frames", 20)))
	var result: Dictionary = {"at": at, "hit": hit_name}
	if blocked:
		result["warning"] = "another control covers the target, so it probably did not receive the click"
	return {"result": result}


# ── Looking inside ───────────────────────────────────────────────────────────

## The last finished frame. Costs no game time.
func _screenshot(params: Dictionary) -> Dictionary:
	var image: Image = bridge.get_window().get_texture().get_image()
	if image == null or image.is_empty():
		return {"error": "no picture (headless?)"}
	var canvas: Vector2 = bridge.get_window().get_visible_rect().size
	if params.has("region"):
		var region: Array = params["region"]
		var scale: Vector2 = Vector2(image.get_size()) / canvas
		var wanted: Rect2 = Rect2(float(region[0]), float(region[1]), float(region[2]), float(region[3]))
		var cut: Rect2i = Rect2i(Rect2(wanted.position * scale, wanted.size * scale)) \
				.intersection(Rect2i(Vector2i.ZERO, image.get_size()))
		if not cut.has_area():
			return {"error": "the region is outside the canvas %s" % canvas}
		image = image.get_region(cut)
	var width: int = int(params.get("max_width", 1280))
	if image.get_width() > width:
		image.resize(width, roundi(float(image.get_height()) * width / image.get_width()), Image.INTERPOLATE_LANCZOS)
	var path: String = str(params["path"])
	var failed: Error = image.save_png(path) if path.ends_with(".png") else image.save_jpg(path, JPEG_QUALITY)
	if failed != OK:
		return {"error": "could not write %s (%s)" % [path, error_string(failed)]}
	return {"result": {"path": path, "image_size": image.get_size(), "canvas_size": canvas}}


func _eval(params: Dictionary) -> Dictionary:
	var made: RefCounted = LiveScript.compile(str(params["body"]), bridge.get_tree())
	if made == null:
		return {"error": "does not compile (script line N is your line N-%d)" % LiveScript.LINE_OFFSET}
	var value: Variant = await made.call(&"run")
	await bridge.advance(int(params.get("frames", 0)))
	return {"result": {"value": JsonValues.encode(value)}}


## Real frame times, without VSync and the game's own frame limit.
func _measure(params: Dictionary) -> Dictionary:
	var frames: int = maxi(int(params.get("frames", 300)), 10)
	var viewport: RID = bridge.get_viewport().get_viewport_rid()
	var wall_ms: Array[float] = []
	var gpu_ms: Array[float] = []
	var render_cpu_ms: Array[float] = []
	var draws: Array[float] = []
	var last_usec: Array[int] = [0]
	var seen: Array[int] = [0]
	var speed: float = bridge.speed
	var max_fps: int = Engine.max_fps
	var vsync: DisplayServer.VSyncMode = DisplayServer.window_get_vsync_mode()
	bridge.speed = 0.0
	Engine.max_fps = 0
	if vsync != DisplayServer.VSYNC_DISABLED:
		DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_DISABLED)
	var sample: Callable = func() -> bool:
		var now: int = Time.get_ticks_usec()
		seen[0] += 1
		# The first frames still carry the old limits.
		if seen[0] > WARM_UP_FRAMES:
			wall_ms.append((now - last_usec[0]) / 1000.0)
			gpu_ms.append(RenderingServer.viewport_get_measured_render_time_gpu(viewport))
			render_cpu_ms.append(RenderingServer.viewport_get_measured_render_time_cpu(viewport)
					+ RenderingServer.get_frame_setup_time_cpu())
			draws.append(Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME))
		last_usec[0] = now
		return false
	if bridge.is_stepped:
		bridge.on_frame = sample
		await bridge.advance(frames + WARM_UP_FRAMES)
	else:
		for _frame: int in frames + WARM_UP_FRAMES:
			await bridge.get_tree().process_frame
			sample.call()
	bridge.speed = speed
	Engine.max_fps = max_fps
	if vsync != DisplayServer.VSYNC_DISABLED:
		DisplayServer.window_set_vsync_mode(vsync)
	var result: Dictionary = {
		"renderer": RenderingServer.get_current_rendering_method(),
		"window": bridge.get_window().size,
		"frame_ms": _spread(wall_ms),
		"gpu_ms": _spread(gpu_ms),
		"draw_calls": _spread(draws),
		"primitives": Performance.get_monitor(Performance.RENDER_TOTAL_PRIMITIVES_IN_FRAME),
		"render_cpu_ms": _spread(render_cpu_ms),
		"nodes": Performance.get_monitor(Performance.OBJECT_NODE_COUNT),
		"orphan_nodes": Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT),
		"static_memory_mb": Performance.get_monitor(Performance.MEMORY_STATIC) / 1048576.0,
		"video_memory_mb": Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED) / 1048576.0,
	}
	if _looks_limited(result["frame_ms"], result["gpu_ms"], result["render_cpu_ms"]):
		result["warning"] = ("frame_ms looks held to a fixed rate from outside the game (graphics driver, overlay or "
				+ "frame limiter), so it does not show what the game costs; gpu_ms and render_cpu_ms still do")
	return {"result": result}


## Frames that are all equally long although the work in them takes far less.
func _looks_limited(frame: Dictionary, gpu: Dictionary, render_cpu: Dictionary) -> bool:
	var typical: float = frame["p50"]
	return float(frame["p95"]) - float(frame["p5"]) < typical * LIMITED_SPREAD \
			and maxf(float(gpu["p50"]), float(render_cpu["p50"])) < typical * LIMITED_WORK


func _spread(values: Array[float]) -> Dictionary:
	values.sort()
	var last: int = values.size() - 1
	return {"p5": values[int(last * 0.05)], "p50": values[last / 2], "p95": values[int(last * 0.95)], "p99": values[int(last * 0.99)], "max": values[last]}
