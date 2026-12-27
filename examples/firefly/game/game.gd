class_name Game
extends Node2D
## Rounds: catch every firefly before dark, three hearts, faster owls each night.

const OWL: PackedScene = preload("res://game/owl.tscn")
const FIREFLY: PackedScene = preload("res://game/firefly.tscn")
const LAST_NIGHT: int = 3
const NIGHT_SECONDS: float = 40.0
const SAVE_PATH: String = "user://best.cfg"

enum State {MENU, PLAYING, OVER}

var state: State = State.MENU
var night: int = 1
var hearts: int = 3
var score: int = 0
var best: int = 0
var left: int = 0
var time_left: float = NIGHT_SECONDS

@onready var player: Player = $Player
@onready var creatures: Node2D = $Creatures
@onready var _hud: Label = $Ui/Hud
@onready var _panel: Control = $Ui/Panel
@onready var _title: Label = $Ui/Panel/Box/Title
@onready var _text: Label = $Ui/Panel/Box/Text
@onready var _button: Button = $Ui/Panel/Box/Play
@onready var _catch: AudioStreamPlayer = $Catch
@onready var _hit: AudioStreamPlayer = $Hit
@onready var _win: AudioStreamPlayer = $Win


func _ready() -> void:
	var file: ConfigFile = ConfigFile.new()
	if file.load(SAVE_PATH) == OK:
		best = file.get_value("score", "best", 0)
	_button.pressed.connect(start)
	_show("Firefly Dusk", "Catch every firefly before dark.\nThe owls want you. Move with WASD, arrows or a stick.", "Play")


func start() -> void:
	night = 1
	hearts = 3
	score = 0
	state = State.PLAYING
	_panel.hide()
	player.show()
	_begin_night()


func _begin_night() -> void:
	for creature: Node in creatures.get_children():
		creature.queue_free()
	player.position = Vector2(640, 400)
	player.light = 0.0
	player.hurt_left = 2.0
	time_left = NIGHT_SECONDS
	left = 6 + night * 2
	for index: int in left:
		var fly: Firefly = FIREFLY.instantiate()
		fly.position = Vector2(randf_range(80, 1200), randf_range(140, 650))
		fly.caught.connect(_on_caught)
		creatures.add_child(fly)
	for index: int in night:
		var owl: Owl = OWL.instantiate()
		owl.position = Vector2(200 + index * 440, 60)
		owl.speed = 120.0 + night * 25.0
		owl.prey = player
		owl.struck.connect(_on_struck)
		creatures.add_child(owl)


func _physics_process(delta: float) -> void:
	queue_redraw()
	if state != State.PLAYING:
		return
	time_left -= delta
	_hud.text = "Night %d   %s   Fireflies %d   Dark in %d   Score %d" % [night, "♥".repeat(hearts), left, ceili(time_left), score]
	if time_left <= 0.0:
		_end(false)


func _draw() -> void:
	var dusk: float = clampf(1.0 - time_left / NIGHT_SECONDS, 0.0, 1.0)
	draw_rect(Rect2(-400, -400, 2080, 1520), Color("33507a").lerp(Color("141a36"), dusk))
	draw_circle(Vector2(1080, 150), 60.0, Color(1.0, 0.95, 0.8, 0.12 + 0.5 * dusk))
	for index: int in 90:
		var spot: Vector2 = Vector2(fmod(index * 173.0, 1280.0), 100 + fmod(index * 97.0, 610.0))
		draw_line(spot, spot + Vector2(-3, -11), Color(0.35, 0.6, 0.5, 0.35), 2.0)
		draw_line(spot, spot + Vector2(4, -9), Color(0.35, 0.6, 0.5, 0.35), 2.0)


func _on_caught(at: Vector2) -> void:
	if state != State.PLAYING:
		return
	left -= 1
	score += 10 * night
	player.light += 1.0
	_catch.pitch_scale = 1.0 + player.light * 0.05
	_catch.play()
	_burst(at)
	if left == 0:
		score += ceili(time_left)
		_win.play()
		if night == LAST_NIGHT:
			_end(true)
		else:
			night += 1
			_begin_night.call_deferred()


func _on_struck() -> void:
	if state != State.PLAYING or player.hurt_left > 0.0:
		return
	hearts -= 1
	player.hurt_left = 1.5
	_hit.play()
	if hearts == 0:
		_end(false)


func _end(won: bool) -> void:
	state = State.OVER
	for creature: Node in creatures.get_children():
		creature.queue_free()
	var is_record: bool = score > best
	if is_record:
		best = score
		var file: ConfigFile = ConfigFile.new()
		file.set_value("score", "best", best)
		file.save(SAVE_PATH)
	_show("The jar glows!" if won else "Darkness fell", "Score %d   Best %d%s" % [score, best, "   New record!" if is_record else ""], "Play again")


func _show(title: String, text: String, button: String) -> void:
	_hud.text = ""
	player.hide()
	_title.text = title
	_text.text = text
	_button.text = button
	_panel.show()
	_button.grab_focus()


func _burst(at: Vector2) -> void:
	for index: int in 8:
		var spark: Polygon2D = Polygon2D.new()
		spark.polygon = [Vector2(-3, 0), Vector2(0, -3), Vector2(3, 0), Vector2(0, 3)]
		spark.color = Color("ffe98a")
		spark.position = at
		add_child(spark)
		var tween: Tween = spark.create_tween().set_parallel()
		tween.tween_property(spark, "position", at + Vector2.from_angle(TAU * index / 8.0) * 55.0, 0.45).set_ease(Tween.EASE_OUT)
		tween.tween_property(spark, "modulate:a", 0.0, 0.45)
		tween.chain().tween_callback(spark.queue_free)
