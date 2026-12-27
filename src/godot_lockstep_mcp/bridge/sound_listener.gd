extends RefCounted
## Which sounds started during a stretch of play, for an agent that cannot hear.

const PLAYERS: Array[String] = ["AudioStreamPlayer", "AudioStreamPlayer2D", "AudioStreamPlayer3D"]

var _tree: SceneTree
## Instance id of a player: its position in the sound at the last frame, or -1 when it was silent.
var _heard: Dictionary[int, float] = {}
var _started: Dictionary[String, int] = {}
var _peak_db: float = -INF


func _init(tree: SceneTree) -> void:
	_tree = tree
	for type: String in PLAYERS:
		for player: Node in tree.root.find_children("*", type, true, false):
			_heard[player.get_instance_id()] = _position_of(player)
	tree.node_added.connect(_on_node_added)


func listen() -> void:
	for id: int in _heard.keys():
		var node: Node = instance_from_id(id) as Node
		if node == null:
			_heard.erase(id)
			continue
		var now: float = _position_of(node)
		if now >= 0.0 and (_heard[id] < 0.0 or now < _heard[id]):
			var stream: AudioStream = node.get(&"stream")
			var file: String = stream.resource_path.get_file() if stream != null else ""
			var label: String = "%s (%s)" % [node.name, file if not file.is_empty() else "generated"]
			_started[label] = int(_started.get(label, 0)) + 1
		_heard[id] = now
	_peak_db = maxf(_peak_db, maxf(AudioServer.get_bus_peak_volume_left_db(0, 0), AudioServer.get_bus_peak_volume_right_db(0, 0)))


## [code]{started: {name: times}, loudest_db}[/code], or empty when nothing started.
func finish() -> Dictionary:
	_tree.node_added.disconnect(_on_node_added)
	return {} if _started.is_empty() else {"started": _started, "loudest_db": snappedf(_peak_db, 0.1)}


func _on_node_added(node: Node) -> void:
	if node.get_class() in PLAYERS:
		_heard[node.get_instance_id()] = -1.0


func _position_of(player: Node) -> float:
	return float(player.call(&"get_playback_position")) if bool(player.get(&"playing")) else -1.0
