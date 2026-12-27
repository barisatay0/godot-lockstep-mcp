class_name Owl
extends Area2D
## Glides after the player, slowly turning, so it can be dodged.

signal struck

const TURN: float = 1.5

var speed: float = 135.0
var prey: Player
var _heading: Vector2 = Vector2.DOWN
var _time: float = 0.0


func _physics_process(delta: float) -> void:
	_time += delta
	var wish: float = _heading.angle_to(prey.position - position)
	_heading = _heading.rotated(clampf(wish, -TURN * delta, TURN * delta))
	position += _heading * speed * delta
	if prey.hurt_left <= 0.0 and overlaps_body(prey):
		struck.emit()
	queue_redraw()


func _draw() -> void:
	var flap: float = sin(_time * 7.0) * 9.0
	draw_circle(Vector2(0, 34), 16.0, Color(0, 0, 0, 0.2))
	for side: float in [-1.0, 1.0]:
		draw_colored_polygon([Vector2(side * 10, -8), Vector2(side * 46, -14 + flap), Vector2(side * 34, 12 + flap), Vector2(side * 8, 14)], Color("5c4a78"))
	draw_circle(Vector2.ZERO, 19.0, Color("7a659c"))
	for side: float in [-7.0, 7.0]:
		draw_circle(Vector2(side, -4), 7.0, Color("ffd65c"))
		draw_circle(Vector2(side, -4) + _heading * 2.5, 3.0, Color("1d1730"))
	draw_colored_polygon([Vector2(-3, 3), Vector2(3, 3), Vector2(0, 9)], Color("e88f3c"))
