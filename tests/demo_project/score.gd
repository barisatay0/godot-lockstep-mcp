extends Node

var points: int = 0
var save_path: String = "user://save.txt"


func save() -> void:
	var file: FileAccess = FileAccess.open(save_path, FileAccess.WRITE)
	if not file.store_line(str(points)):
		push_error("not saved")


func has_save() -> bool:
	return FileAccess.file_exists(save_path)
