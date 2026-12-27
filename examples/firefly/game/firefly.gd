class_name Firefly
extends Area2D
## Drifts around the place it was born.

signal caught(at: Vector2)

var _home: Vector2 = Vector2.ZERO
var _time: float = randf() * 10.0


func _ready() -> void:
	_home = position
	body_entered.connect(_on_body_entered)


func _physics_process(delta: float) -> void:
	_time += delta
	position = _home + Vector2(sin(_time * 1.3), cos(_time * 1.7)) * 26.0
	queue_redraw()


func _draw() -> void:
	var glow: float = 0.6 + 0.4 * sin(_time * 4.0)
	for ring: int in 4:
		draw_circle(Vector2.ZERO, 8.0 + ring * 7.0, Color(1.0, 0.9, 0.35, 0.10 * glow))
	draw_circle(Vector2.ZERO, 5.0, Color("fff3a8"))


func _on_body_entered(body: Node2D) -> void:
	if body is Player:
		caught.emit(global_position)
		queue_free()
