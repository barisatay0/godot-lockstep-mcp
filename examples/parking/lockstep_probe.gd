extends RefCounted
## Tells the godot-lockstep MCP server about this game. Named in godot_lockstep.json.


func snapshot(tree: SceneTree) -> Dictionary:
	var game: Parking = tree.current_scene as Parking
	if game == null:
		return {}
	return {
		"driving": game.is_driving,
		"parked": game.is_parked,
		"in_bay": game.is_in_bay(),
		"crashes": game.crashes,
		"position": game.car.position,
		"heading_deg": game.car.rotation_degrees.y,
		"speed": game.car.speed,
		"bay_center": Parking.BAY.get_center(),
	}
