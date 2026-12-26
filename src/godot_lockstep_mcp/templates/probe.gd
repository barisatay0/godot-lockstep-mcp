extends RefCounted
## Tells the godot-lockstep MCP server about this game. Named in godot_lockstep.json; development only. Keep the
## methods you need: each one is optional and replaces the built-in behaviour.


## What the state tool answers, and what act and start return afterwards. Keep it short: an agent reads it often.
func snapshot(tree: SceneTree) -> Dictionary:
	var player: CharacterBody3D = tree.get_first_node_in_group(&"player") as CharacterBody3D
	if player == null:
		return {"scene": tree.current_scene.scene_file_path}
	return {
		"scene": tree.current_scene.scene_file_path,
		"position": player.global_position,
		"speed": player.velocity.length(),
		"on_floor": player.is_on_floor(),
	}


## How act turns the view, once per frame. Without it, act sends mouse motion in pixels. Here: degrees.
func look(amount: Vector2) -> void:
	var tree: SceneTree = Engine.get_main_loop() as SceneTree
	var camera: Camera3D = tree.root.get_camera_3d()
	if camera != null:
		camera.rotate_y(deg_to_rad(-amount.x))


## How a scene is opened. Replace it when your game has its own scene loader.
func open_scene(tree: SceneTree, path: String) -> void:
	if tree.change_scene_to_file(path) != OK:
		push_error("cannot open %s" % path)
