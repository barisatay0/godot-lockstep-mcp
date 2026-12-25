extends RefCounted
## What the bridge can tell about any game. A project can replace each of these three methods with its own
## script; see "Teach it your game" in the README.


## The answer to the state tool.
func snapshot(tree: SceneTree) -> Dictionary:
	var scene: Node = tree.current_scene
	var out: Dictionary = {
		"scene": scene.scene_file_path if scene != null else "",
		"paused": tree.paused,
	}
	var camera: Camera3D = tree.root.get_camera_3d()
	if camera != null:
		out["camera"] = {"path": str(camera.get_path()), "position": camera.global_position,
				"rotation_deg": camera.global_rotation_degrees}
	var player: Node = tree.get_first_node_in_group(&"player")
	if player != null:
		var found: Dictionary = {"path": str(player.get_path())}
		for property: StringName in [&"global_position", &"velocity"]:
			if property in player:
				found[String(property)] = player.get(property)
		out["player"] = found
	return out


## Opens a scene. Replace it when the game has its own scene loader.
func open_scene(tree: SceneTree, path: String) -> void:
	tree.change_scene_to_file(path)
