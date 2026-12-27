extends RefCounted
## Tells the godot-lockstep MCP server about this game.


func snapshot(tree: SceneTree) -> Dictionary:
	var game: Game = tree.current_scene as Game
	return {
		"state": Game.State.find_key(game.state), "night": game.night, "hearts": game.hearts, "fireflies_left": game.left,
		"score": game.score, "best": game.best, "time_left": game.time_left, "player": game.player.position,
	}
