extends Node3D
## A box that drives forward on "accelerate" or W and turns with a captured mouse, and a button. Like many
## games it applies window and frame rate settings of its own when it starts.

const SPEED: float = 6.0
const DEGREES_PER_PIXEL: float = 0.1
const MAX_FPS: int = 30

var yaw_deg: float = 0.0
var ticks: int = 0
var submitted: String = ""

@onready var _body: CharacterBody3D = $Player
@onready var _button: Button = $Ui/Collect


func _enter_tree() -> void:
	InputMap.add_action(&"accelerate")
	Input.mouse_mode = Input.MOUSE_MODE_CAPTURED


func _ready() -> void:
	get_window().size = Vector2i(800, 450)
	Engine.max_fps = MAX_FPS
	DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_ENABLED)
	var edit: LineEdit = $Ui/Name
	if _button.pressed.connect(_on_collect) != OK or edit.text_submitted.connect(_on_submitted) != OK:
		push_error("not connected")


func _physics_process(_delta: float) -> void:
	ticks += 1
	var strength: float = maxf(Input.get_action_strength(&"accelerate"), float(Input.is_physical_key_pressed(KEY_W)))
	_body.velocity = Vector3.FORWARD * SPEED * strength
	var _collided: bool = _body.move_and_slide()


func _unhandled_input(event: InputEvent) -> void:
	var motion: InputEventMouseMotion = event as InputEventMouseMotion
	if motion != null and Input.mouse_mode == Input.MOUSE_MODE_CAPTURED:
		yaw_deg += motion.relative.x * DEGREES_PER_PIXEL


func _on_submitted(text: String) -> void:
	submitted = text


func _on_collect() -> void:
	Score.points += Coin.VALUE
	Score.save()
