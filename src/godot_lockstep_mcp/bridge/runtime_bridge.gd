extends Node
## The game's end of the MCP server: connects out to it, runs its commands, and in stepped mode holds the
## whole game still between them.
##
## [b]Stepped mode[/b] (with [code]--fixed-fps[/code] equal to the physics rate): the main thread waits inside
## [signal SceneTree.physics_frame] until a command needs frames, then lets exactly that many through. The
## game does not move while the agent thinks, and one frame is always one physics tick.
## [br][b]Online and realtime mode:[/b] the game runs on by itself, because a server on the other end does not
## wait; a frame is a physics tick here too, however many of them share a rendered frame.
## [br][b]Protocol:[/b] one JSON object per line. Request [code]{id, method, params}[/code], answer
## [code]{id, result | error, errors}[/code].

signal frames_done

const Commands = preload("bridge_commands.gd")
const ErrorLog = preload("error_log.gd")
const JsonValues = preload("json_values.gd")
const InputDriver = preload("input_driver.gd")
const DefaultProbe = preload("default_probe.gd")

const ENV_PREFIX: String = "GODOT_LOCKSTEP_"
const HOST: String = "127.0.0.1"
const CONNECT_TIMEOUT_MS: int = 3000
const CONNECT_ATTEMPTS: int = 5
const IDLE_SLEEP_MS: int = 3

var is_stepped: bool = true
## Nobody but the agent plays: the window leaves the keyboard and mouse to whoever works on this machine.
var is_unattended: bool = true
var target_scene: String = ""
var host_scene_path: String = ""
## Frames per game second.
var fps: int = 60
var input: InputDriver = InputDriver.new()
## The project's own probe, or null.
var probe: Object = null
## The game asked for a captured mouse. The bridge gives the real mouse back to whoever works here.
var game_captures_mouse: bool = false
## Game seconds per real second in stepped mode; 0 = as fast as the machine renders.
var speed: float = 1.0
## Called once per game frame while a command lets frames through; returning true ends the wait early.
var on_frame: Callable = Callable()
## Called when the bridge is done with a physics tick and the game begins to work.
var on_work: Callable = Callable()
## True while the agent turns the view by mouse: games ignore mouse motion unless the mouse is captured.
var is_looking: bool = false

var _peer: StreamPeerTCP = StreamPeerTCP.new()
var _buffer: PackedByteArray = PackedByteArray()
var _commands: Commands
var _log: ErrorLog = ErrorLog.new()
var _is_busy: bool = false
var _frames_left: int = 0
var _is_closing: bool = false
var _last_frame_usec: int = 0
var _last_frame: int = -1
var _default_probe: DefaultProbe = DefaultProbe.new()


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	OS.add_logger(_log)
	is_stepped = _setting("MODE") == "stepped"
	is_unattended = _setting("MODE") != "realtime"
	fps = Engine.physics_ticks_per_second
	input.window = get_window()
	target_scene = _setting("SCENE")
	if target_scene.is_empty():
		target_scene = str(ProjectSettings.get_setting("application/run/main_scene", ""))
	if target_scene.begins_with("uid://"):
		target_scene = ResourceUID.uid_to_path(target_scene)
	if not _setting("PROBE").is_empty():
		var script: GDScript = load(_setting("PROBE")) as GDScript
		if script != null and script.can_instantiate():
			probe = script.new()
		else:
			push_error("Lockstep: the probe %s does not load" % _setting("PROBE"))
	_commands = Commands.new()
	_commands.setup(self)
	if not _connect_to_server():
		push_error("Lockstep: the MCP server does not answer")
		get_tree().quit(1)
		return
	if is_unattended:
		get_window().unfocusable = true
		get_window().window_input.connect(_on_window_input)
	RenderingServer.viewport_set_measure_render_time(get_viewport().get_viewport_rid(), true)
	get_window().close_requested.connect(func() -> void: _is_closing = true)
	get_tree().physics_frame.connect(_on_physics_frame)
	var current: Node = get_tree().current_scene
	if current != null:
		host_scene_path = current.scene_file_path
	var seed_text: String = _setting("SEED")
	if not seed_text.is_empty() and seed_text.is_valid_int():
		seed(seed_text.to_int())
	ask_probe(&"open_scene", [get_tree(), target_scene])


func _exit_tree() -> void:
	OS.remove_logger(_log)
	_peer.disconnect_from_host()


## Lets [param count] game frames pass.
func advance(count: int) -> void:
	if count <= 0:
		return
	_frames_left = count
	await frames_done


## Frees the real mouse if the game captured it, and remembers that it did.
func release_mouse() -> void:
	if Input.mouse_mode == Input.MOUSE_MODE_CAPTURED:
		game_captures_mouse = true
		Input.mouse_mode = Input.MOUSE_MODE_VISIBLE


## Gives the window the size the agent asked for, whatever the game's own settings made of it. Returns
## whether that changed anything.
func keep_window(size: Vector2i) -> bool:
	var window: Window = get_window()
	if window.mode == Window.MODE_WINDOWED and window.size == size:
		return false
	window.mode = Window.MODE_WINDOWED
	window.size = size
	return true


## Frames the running command still lets through.
func get_frames_left() -> int:
	return _frames_left


## Calls the project's probe if it has [param method], else the built-in one.
func ask_probe(method: StringName, arguments: Array) -> Variant:
	var asked: Object = probe if probe != null and probe.has_method(method) else _default_probe
	return asked.callv(method, arguments)


## While the agent turns the view the mouse is captured, and then the game would also get the movements of
## whoever works here. This signal comes before the game sees the event.
func _on_window_input(event: InputEvent) -> void:
	var motion: InputEventMouseMotion = event as InputEventMouseMotion
	if motion != null and is_looking and not input.is_moving_mouse:
		motion.relative = Vector2.ZERO
		motion.screen_relative = Vector2.ZERO
		motion.velocity = Vector2.ZERO
		motion.screen_velocity = Vector2.ZERO


func _setting(key: String) -> String:
	return OS.get_environment(ENV_PREFIX + key)


func _connect_to_server() -> bool:
	# Windows sometimes loses a connection attempt, even within one machine.
	for _attempt: int in CONNECT_ATTEMPTS:
		_peer.disconnect_from_host()
		if _peer.connect_to_host(HOST, _setting("PORT").to_int()) != OK:
			continue
		var give_up_ms: int = Time.get_ticks_msec() + CONNECT_TIMEOUT_MS
		while _peer.get_status() == StreamPeerTCP.STATUS_CONNECTING and Time.get_ticks_msec() < give_up_ms:
			_peer.poll()
			OS.delay_msec(IDLE_SLEEP_MS)
		if _peer.get_status() == StreamPeerTCP.STATUS_CONNECTED:
			break
	if _peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		return false
	_peer.set_no_delay(true)
	_send({"hello": _setting("TOKEN"), "pid": OS.get_process_id(), "fps": fps, "user_dir": OS.get_user_data_dir()})
	return true


func _on_physics_frame() -> void:
	_hold_or_serve()
	if on_work.is_valid():
		on_work.call()


## Start of a frame: the last one is finished and on screen.
func _hold_or_serve() -> void:
	# More than one tick in a frame, when the game changed its physics rate.
	if is_stepped and Engine.get_process_frames() == _last_frame:
		return
	_last_frame = Engine.get_process_frames()
	if _is_busy and not _is_closing:
		_peer.poll()
		if _peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
			_is_closing = true
			get_tree().quit()
			return
	if is_unattended and not is_looking:
		release_mouse()
	if _frames_left > 0:
		_frames_left -= 1
		if on_frame.is_valid() and bool(on_frame.call()):
			_frames_left = 0
		if _frames_left > 0:
			input.keep_held()
			_pace()
			return
		frames_done.emit()
	while not _is_busy and not _is_closing:
		var request: Dictionary = _next_request()
		if not request.is_empty():
			_run(request)
		elif _is_closing or not is_stepped:
			return
		else:
			DisplayServer.process_events()
			OS.delay_msec(IDLE_SLEEP_MS)


## Holds the frame back to [member speed]. Engine.max_fps does nothing under --fixed-fps.
func _pace() -> void:
	if is_stepped and speed > 0.0:
		var due_usec: int = _last_frame_usec + roundi(1000000.0 / (fps * speed))
		OS.delay_usec(maxi(due_usec - Time.get_ticks_usec(), 0))
	_last_frame_usec = Time.get_ticks_usec()


func _run(request: Dictionary) -> void:
	_is_busy = true
	var params: Dictionary = request.get("params", {})
	var answer: Dictionary = await _commands.execute(str(request.get("method", "")), params)
	on_frame = Callable()
	answer["id"] = int(request.get("id", 0))
	var errors: Array[Dictionary] = _log.take()
	if not errors.is_empty():
		answer["errors"] = errors
	_send(answer)
	_is_busy = false


## The next complete line from the server, or {}. Without a server the game has no reason to stay.
func _next_request() -> Dictionary:
	_peer.poll()
	if _peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		_is_closing = true
		get_tree().quit()
		return {}
	var waiting: int = _peer.get_available_bytes()
	if waiting > 0:
		var received: Array = _peer.get_data(waiting)
		_buffer.append_array(received[1] as PackedByteArray)
	var end: int = _buffer.find(10)
	if end < 0:
		return {}
	var line: String = _buffer.slice(0, end).get_string_from_utf8()
	_buffer = _buffer.slice(end + 1)
	var parsed: Variant = JSON.parse_string(line)
	return parsed as Dictionary if parsed is Dictionary else {}


func _send(message: Dictionary) -> void:
	# The envelope around a value does not count towards the depth limit.
	_peer.put_data((JSON.stringify(JsonValues.encode(message, -4)) + "\n").to_utf8_buffer())
