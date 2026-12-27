class_name Player
extends CharacterBody2D
## The jar-bearer: walks with a little weight, and flashes when hurt.

const SPEED: float = 330.0
const ACCELERATION: float = 2200.0
const RADIUS: float = 20.0

var light: float = 0.0
var hurt_left: float = 0.0
var _time: float = 0.0


func _physics_process(delta: float) -> void:
	var wish: Vector2 = Input.get_vector(&"left", &"right", &"up", &"down")
	velocity = velocity.move_toward(wish * SPEED, ACCELERATION * delta)
	move_and_slide()
	position = position.clamp(Vector2(40, 90), Vector2(1240, 680))
	hurt_left = maxf(hurt_left - delta, 0.0)
	_time += delta * (1.0 + velocity.length() / 60.0)
	queue_redraw()


func _draw() -> void:
	var bob: float = sin(_time * 2.0) * 2.5
	draw_circle(Vector2(0, 20), 17.0, Color(0, 0, 0, 0.25))
	for ring: int in 5:
		draw_circle(Vector2.ZERO, 40.0 + ring * 22.0 + light * 5.0, Color(1.0, 0.8, 0.4, 0.035))
	if fmod(hurt_left, 0.2) > 0.1:
		return
	draw_circle(Vector2(0, bob), RADIUS, Color("f2e3c6"))
	draw_circle(Vector2(0, -10 + bob), 15.0, Color("d9694a"))
	var look: Vector2 = velocity.limit_length(5.0)
	for side: float in [-6.0, 6.0]:
		draw_circle(Vector2(side, 3 + bob) + look, 2.6, Color("2b2440"))
	draw_circle(Vector2(20, 8 + bob), 8.0, Color(1.0, 0.85, 0.4, 0.35 + 0.05 * light))
