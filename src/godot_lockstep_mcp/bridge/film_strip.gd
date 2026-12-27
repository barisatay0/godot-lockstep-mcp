extends RefCounted
## Pictures of a stretch of play side by side in one image, because one frame does not show a movement.

const CELL_WIDTH: int = 400
const JPEG_QUALITY: float = 0.85

## Game seconds of the pictures, in reading order.
var times: Array[float] = []

var _window: Window
var _wanted: int = 6
var _every: int = 1
var _pictures: Array[Image] = []


func _init(window: Window, wanted: int) -> void:
	_window = window
	_wanted = maxi(wanted, 2)


## How long the play takes is not known, so when there are too many pictures every second one goes.
func watch(frame: int, fps: int) -> void:
	if frame % _every != 0:
		return
	var picture: Image = _window.get_texture().get_image()
	if picture == null or picture.is_empty():
		return
	picture.resize(CELL_WIDTH, maxi(roundi(float(picture.get_height()) * CELL_WIDTH / picture.get_width()), 1),
			Image.INTERPOLATE_BILINEAR)
	picture.convert(Image.FORMAT_RGB8)
	_pictures.append(picture)
	times.append(snappedf(float(frame) / fps, 0.01))
	if _pictures.size() > _wanted:
		_every *= 2
		var kept: Array[Image] = []
		var kept_times: Array[float] = []
		# Frames count from 1, so the ones to keep are the multiples of the new distance.
		for index: int in range(1, _pictures.size(), 2):
			kept.append(_pictures[index])
			kept_times.append(times[index])
		_pictures = kept
		times = kept_times


func save(path: String) -> Error:
	if _pictures.is_empty():
		return ERR_UNAVAILABLE
	var cell: Vector2i = _pictures[0].get_size()
	var columns: int = ceili(sqrt(_pictures.size()))
	var sheet: Image = Image.create_empty(cell.x * columns, cell.y * ceili(float(_pictures.size()) / columns), false, Image.FORMAT_RGB8)
	for index: int in _pictures.size():
		if _pictures[index].get_size() == cell:
			sheet.blit_rect(_pictures[index], Rect2i(Vector2i.ZERO, cell), Vector2i(index % columns, index / columns) * cell)
	return sheet.save_jpg(path, JPEG_QUALITY)
