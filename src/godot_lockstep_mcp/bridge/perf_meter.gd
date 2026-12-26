extends RefCounted
## Measures real frames, without VSync and the game's own frame limit.

const RuntimeBridge = preload("runtime_bridge.gd")

## The first frames still carry the old limits.
const WARM_UP_FRAMES: int = 10
const MIN_FRAMES: int = 10
## A frame that lasts longer than the work in it, by this share of it and this many milliseconds, was waiting.
const WAITING_SHARE: float = 0.4
const WAITING_MS: float = 1.0

var bridge: RuntimeBridge

var _seen: int = 0
var _last_usec: int = 0
## When the main thread began to work on this frame; 0 = not yet.
var _began_usec: int = 0
var _frame_ms: Array[float] = []
var _main_ms: Array[float] = []
var _gpu_ms: Array[float] = []
var _render_cpu_ms: Array[float] = []
var _draws: Array[float] = []


func measure(wanted_frames: int) -> Dictionary:
	var frames: int = maxi(wanted_frames, MIN_FRAMES) + WARM_UP_FRAMES
	var tree: SceneTree = bridge.get_tree()
	var speed: float = bridge.speed
	var max_fps: int = Engine.max_fps
	var vsync: DisplayServer.VSyncMode = DisplayServer.window_get_vsync_mode()
	bridge.speed = 0.0
	Engine.max_fps = 0
	if vsync != DisplayServer.VSYNC_DISABLED:
		DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_DISABLED)
	bridge.on_work = _on_work_began
	tree.process_frame.connect(_on_work_began)
	RenderingServer.frame_pre_draw.connect(_on_work_done)
	if bridge.is_stepped:
		bridge.on_frame = _sample
		await bridge.advance(frames)
	else:
		for _frame: int in frames:
			await tree.process_frame
			_sample()
	bridge.on_work = Callable()
	tree.process_frame.disconnect(_on_work_began)
	RenderingServer.frame_pre_draw.disconnect(_on_work_done)
	bridge.speed = speed
	Engine.max_fps = max_fps
	if vsync != DisplayServer.VSYNC_DISABLED:
		DisplayServer.window_set_vsync_mode(vsync)
	return _summarize(frames)


func _on_work_began() -> void:
	if _began_usec == 0:
		_began_usec = Time.get_ticks_usec()


func _on_work_done() -> void:
	if _began_usec > 0 and _seen > WARM_UP_FRAMES:
		_main_ms.append((Time.get_ticks_usec() - _began_usec) / 1000.0)
	_began_usec = 0


func _sample() -> bool:
	var now: int = Time.get_ticks_usec()
	_seen += 1
	if _seen > WARM_UP_FRAMES:
		var viewport: RID = bridge.get_viewport().get_viewport_rid()
		_frame_ms.append((now - _last_usec) / 1000.0)
		_gpu_ms.append(RenderingServer.viewport_get_measured_render_time_gpu(viewport))
		_render_cpu_ms.append(RenderingServer.viewport_get_measured_render_time_cpu(viewport)
				+ RenderingServer.get_frame_setup_time_cpu())
		_draws.append(Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME))
	_last_usec = now
	return false


func _summarize(frames: int) -> Dictionary:
	var result: Dictionary = {
		"renderer": RenderingServer.get_current_rendering_method(),
		"window": bridge.get_window().size,
		"frame_ms": _spread(_frame_ms),
		"main_ms": _spread(_main_ms),
		"render_cpu_ms": _spread(_render_cpu_ms),
		"gpu_ms": _spread(_gpu_ms),
		"draw_calls": _spread(_draws),
		"primitives": Performance.get_monitor(Performance.RENDER_TOTAL_PRIMITIVES_IN_FRAME),
		"nodes": Performance.get_monitor(Performance.OBJECT_NODE_COUNT),
		"orphan_nodes": Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT),
		"static_memory_mb": Performance.get_monitor(Performance.MEMORY_STATIC) / 1048576.0,
		"video_memory_mb": Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED) / 1048576.0,
	}
	var frame: float = result["frame_ms"]["p50"]
	var gpu: float = result["gpu_ms"]["p50"]
	var work: float = maxf(gpu, float(result["main_ms"]["p50"]) + float(result["render_cpu_ms"]["p50"]))
	var is_waiting: bool = frame - work > maxf(frame * WAITING_SHARE, WAITING_MS)
	if is_waiting and is_zero_approx(gpu):
		result["warning"] = ("this system does not tell the GPU time. frame_ms is much longer than the other work in a "
				+ "frame, about %.1f ms, which can be the GPU or a frame limit outside the game") % work
	elif is_waiting:
		result["warning"] = ("frame_ms is much longer than the work measured in a frame, about %.1f ms. Something outside "
				+ "the game holds it back, such as a frame limit of the graphics driver, an overlay or the compositor, so "
				+ "judge by main_ms, render_cpu_ms and gpu_ms") % work
	return {"result": result, "record": {"frames": frames}}


func _spread(values: Array[float]) -> Dictionary:
	if values.is_empty():
		return {"p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
	values.sort()
	var last: int = values.size() - 1
	return {"p50": values[last / 2], "p95": values[int(last * 0.95)], "p99": values[int(last * 0.99)], "max": values[last]}
