class_name Car
extends CharacterBody3D
## A car that steers like one: it turns only while it rolls.

signal crashed

const SIZE: Vector3 = Vector3(1.8, 0.7, 4.0)
const ACCELERATION: float = 5.0
const BRAKING: float = 11.0
const ROLLING_DRAG: float = 0.6
const WHEEL_BASE: float = 2.6
const MAX_STEER: float = 0.6
const STEER_SPEED: float = 2.5

var speed: float = 0.0
var steer: float = 0.0

var _front_wheels: Array[Node3D] = []


func _init(color: Color) -> void:
	var shape: CollisionShape3D = CollisionShape3D.new()
	var box: BoxShape3D = BoxShape3D.new()
	box.size = SIZE
	shape.shape = box
	shape.position.y = 0.6
	add_child(shape)
	add_child(make_box(Vector3(0.0, 0.62, 0.0), SIZE, color))
	add_child(make_box(Vector3(0.0, 1.2, 0.25), Vector3(1.55, 0.6, 2.0), color.lightened(0.55)))
	for side: float in [-1.0, 1.0]:
		add_child(make_box(Vector3(side * 0.6, 0.7, -2.0), Vector3(0.36, 0.2, 0.06), Color("fff6cf")))
		add_child(make_box(Vector3(side * 0.6, 0.7, 2.0), Vector3(0.36, 0.2, 0.06), Color("a8322a")))
		for front: bool in [true, false]:
			var wheel: MeshInstance3D = make_box(Vector3(side * 0.86, 0.34, WHEEL_BASE * (-0.5 if front else 0.5)),
					Vector3(0.3, 0.68, 0.68), Color("2b3040"))
			add_child(wheel)
			if front:
				_front_wheels.append(wheel)


func drive(throttle: float, brake: float, turn: float, delta: float) -> void:
	steer = move_toward(steer, turn * MAX_STEER, STEER_SPEED * delta)
	speed = move_toward(speed + throttle * ACCELERATION * delta, 0.0, (ROLLING_DRAG + brake * BRAKING) * delta)
	rotate_y(speed * tan(steer) / WHEEL_BASE * delta)
	velocity = -basis.z * speed
	if move_and_slide() and speed > 0.0:
		speed = 0.0
		crashed.emit()
	for wheel: Node3D in _front_wheels:
		wheel.rotation.y = steer


## The four corners as seen from above (x, z).
func corners() -> Array[Vector2]:
	var out: Array[Vector2] = []
	for x: float in [-0.5, 0.5]:
		for z: float in [-0.5, 0.5]:
			var corner: Vector3 = transform * Vector3(SIZE.x * x, 0.0, SIZE.z * z)
			out.append(Vector2(corner.x, corner.z))
	return out


static func make_box(at: Vector3, size: Vector3, color: Color) -> MeshInstance3D:
	var mesh: BoxMesh = BoxMesh.new()
	mesh.size = size
	var material: StandardMaterial3D = StandardMaterial3D.new()
	material.albedo_color = color
	material.roughness = 0.9
	mesh.material = material
	var out: MeshInstance3D = MeshInstance3D.new()
	out.mesh = mesh
	out.position = at
	return out
