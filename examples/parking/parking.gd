class_name Parking
extends Node3D
## Drive up the street and stop inside the free bay without touching anything. The whole scene is built here
## from boxes, so the example is two short scripts.

const BAY: Rect2 = Rect2(3.5, -30.4, 3.0, 5.8)
const STOPPED: float = 0.05
const ASPHALT: Color = Color("4b5263")
const PAINT: Color = Color("f4f1e8")
const GRASS: Color = Color("8fb57c")
const PARKED_CARS: Dictionary[Vector3, Color] = {
	Vector3(5.0, 0.0, -14.3): Color("5b8fd6"), Vector3(5.0, 0.0, -34.1): Color("f0b84a"),
	Vector3(-5.0, 0.0, -14.3): Color("7cc3b2"), Vector3(-5.0, 0.0, -27.5): Color("b48bd0"),
}

var car: Car
var crashes: int = 0
var is_driving: bool = false
var is_parked: bool = false

var _camera: Camera3D = Camera3D.new()
var _menu: Control = VBoxContainer.new()
var _name: LineEdit = LineEdit.new()
var _message: Label = Label.new()


func _ready() -> void:
	_add_input(&"throttle", KEY_W)
	_add_input(&"brake", KEY_S)
	_add_input(&"left", KEY_A)
	_add_input(&"right", KEY_D)
	_build_street()
	car = Car.new(Color("e8604c"))
	car.crashed.connect(func() -> void: crashes += 1)
	add_child(car)
	_build_menu()
	_follow(1.0)


func _physics_process(delta: float) -> void:
	_follow(1.0 - exp(-4.0 * delta))
	if not is_driving:
		return
	car.drive(Input.get_action_strength(&"throttle"), Input.get_action_strength(&"brake"),
			Input.get_axis(&"right", &"left"), delta)
	if not is_parked and is_in_bay() and absf(car.speed) < STOPPED:
		is_parked = true
		_message.text = "Parked! Well done, %s." % _name.text
	elif not is_parked:
		_message.text = "%d km/h" % roundi(car.speed * 3.6)


## The whole car is inside the lines.
func is_in_bay() -> bool:
	return car.corners().all(func(corner: Vector2) -> bool: return BAY.has_point(corner))


func _on_start() -> void:
	if _name.text.is_empty():
		_name.grab_focus()
		return
	_menu.hide()
	_name.release_focus()
	is_driving = true


func _follow(weight: float) -> void:
	var goal: Vector3 = car.position + Vector3(-1.5, 11.0, 11.0)
	_camera.position = goal if weight >= 1.0 else _camera.position.lerp(goal, weight)


func _add_input(action: StringName, key: Key) -> void:
	var event: InputEventKey = InputEventKey.new()
	event.physical_keycode = key
	InputMap.add_action(action)
	InputMap.action_add_event(action, event)


func _build_menu() -> void:
	var layer: CanvasLayer = CanvasLayer.new()
	add_child(layer)
	_message.position = Vector2(40, 28)
	_message.add_theme_font_size_override(&"font_size", 44)
	_message.add_theme_constant_override(&"outline_size", 12)
	_message.add_theme_color_override(&"font_outline_color", Color("2b3040"))
	_message.text = "Parking"
	layer.add_child(_message)
	_menu.position = Vector2(44, 110)
	_menu.custom_minimum_size = Vector2(300, 0)
	_menu.add_theme_constant_override(&"separation", 12)
	layer.add_child(_menu)
	_name.placeholder_text = "Your name"
	_name.text_submitted.connect(func(_text: String) -> void: _on_start())
	var start: Button = Button.new()
	start.text = "Start"
	start.pressed.connect(_on_start)
	for control: Control in [_name, start]:
		control.custom_minimum_size = Vector2(300, 52)
		control.add_theme_font_size_override(&"font_size", 24)
		_menu.add_child(control)


func _build_street() -> void:
	var sky: Environment = Environment.new()
	sky.background_mode = Environment.BG_COLOR
	sky.background_color = Color("bfe3f0")
	sky.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	sky.ambient_light_color = Color("cfdcf0")
	sky.ambient_light_energy = 0.4
	var world: WorldEnvironment = WorldEnvironment.new()
	world.environment = sky
	add_child(world)
	var sun: DirectionalLight3D = DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-52.0, -38.0, 0.0)
	sun.light_color = Color("fff0d8")
	sun.light_energy = 0.6
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 60.0
	add_child(sun)
	_camera.rotation_degrees = Vector3(-42.0, -8.0, 0.0)
	_camera.fov = 50.0
	add_child(_camera)

	_add_box(Vector3(0.0, -0.1, -20.0), Vector3(80.0, 0.1, 90.0), GRASS)
	_add_box(Vector3(0.0, -0.05, -20.0), Vector3(14.0, 0.1, 90.0), ASPHALT)
	for side: float in [-1.0, 1.0]:
		_add_box(Vector3(side * 7.6, 0.05, -20.0), Vector3(1.2, 0.3, 90.0), Color("c9c4b8"))
		for index: int in 9:
			_add_tree(Vector3(side * (10.0 + index % 3), 0.0, 12.0 - index * 8.0), 1.0 + 0.25 * (index % 2))
		# The bays: a line between every two of them.
		for index: int in 7:
			_add_box(Vector3(side * 5.0, 0.01, 0.8 - index * 6.6 - 5.2), Vector3(3.2, 0.02, 0.14), PAINT)
	for index: int in 14:
		_add_box(Vector3(0.0, 0.01, 14.0 - index * 5.0), Vector3(0.16, 0.02, 2.2), PAINT)
	_add_box(Vector3(BAY.get_center().x, 0.005, BAY.get_center().y), Vector3(BAY.size.x, 0.02, BAY.size.y), Color("6fcf97"))
	for place: Vector3 in PARKED_CARS:
		var parked: Car = Car.new(PARKED_CARS[place])
		parked.position = place
		add_child(parked)


func _add_box(at: Vector3, size: Vector3, color: Color) -> void:
	add_child(Car.make_box(at, size, color))


func _add_tree(at: Vector3, size: float) -> void:
	_add_box(at + Vector3.UP * 0.5 * size, Vector3(0.35, 1.0, 0.35) * size, Color("8a6248"))
	_add_box(at + Vector3.UP * 1.9 * size, Vector3(1.9, 1.9, 1.9) * size, Color("5fa067"))
	_add_box(at + Vector3.UP * 3.1 * size, Vector3(1.2, 1.0, 1.2) * size, Color("74b574"))
