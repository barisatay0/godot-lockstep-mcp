extends RefCounted
## Finds what a player can see and press: visible controls with their text and place, also inside SubViewports.
## Each control gets a short id ("#7") that stays the same for as long as the control lives.

const JsonValues = preload("json_values.gd")

const MAX_LISTED: int = 150
const MAX_TEXT: int = 120
const ID_PREFIX: String = "#"
## Stands for what is typed into a password field.
const SECRET_TEXT: String = "••••"

var root: Window

var _ids: Dictionary[int, int] = {}
var _by_id: Dictionary[int, int] = {}


## One line per control: id, type, text, place and what is special about it.
func list_controls(only_interactive: bool, needle: String, with_paths: bool) -> Dictionary:
	var lines: PackedStringArray = PackedStringArray()
	var found: int = 0
	for control: Control in _visible_controls():
		var pressable: bool = is_pressable(control)
		var text: String = text_of(control)
		if not pressable and (only_interactive or text.is_empty()):
			continue
		if not needle.is_empty() and not _matches(control, text, needle):
			continue
		found += 1
		if found <= MAX_LISTED:
			lines.append(_line_for(control, with_paths))
	var canvas: Vector2 = root.get_visible_rect().size
	var out: Dictionary = {"canvas": [roundi(canvas.x), roundi(canvas.y)], "controls": lines}
	if found > MAX_LISTED:
		out["truncated"] = "%d more; use filter or interactive_only" % (found - MAX_LISTED)
	return out


## The control with an id or at a node path, or the best visible match for a text or node name: pressable
## first, exact before partial.
func find_control(target: String) -> Control:
	if target.begins_with(ID_PREFIX) and target.trim_prefix(ID_PREFIX).is_valid_int():
		var known: Variant = instance_from_id(int(_by_id.get(target.trim_prefix(ID_PREFIX).to_int(), 0)))
		var by_id: Control = known as Control
		return by_id if by_id != null and by_id.is_visible_in_tree() and _is_viewport_visible(by_id) else null
	if target.begins_with("/root"):
		var by_path: Control = root.get_node_or_null(target) as Control
		return by_path if by_path != null and by_path.is_visible_in_tree() and _is_viewport_visible(by_path) else null
	var best: Control = null
	var best_score: int = 0
	for control: Control in _visible_controls():
		var text: String = text_of(control)
		if not _matches(control, text, target):
			continue
		var is_exact: bool = target.to_lower() in [text.to_lower(), str(control.name).to_lower(), _hint_of(control).to_lower()]
		var is_disabled: bool = control is BaseButton and (control as BaseButton).disabled
		var score: int = 1 + (8 if is_pressable(control) else 0) + (4 if is_exact else 0) + (0 if is_disabled else 2)
		if score > best_score:
			best = control
			best_score = score
	return best


## What find_control finds this control by in another run of the game, or "".
func lasting_name(control: Control) -> String:
	for candidate: String in [_hint_of(control), text_of(control), str(control.name), str(control.get_path())]:
		if not candidate.is_empty() and not candidate.contains("@") and candidate != SECRET_TEXT \
				and find_control(candidate) == control:
			return candidate
	return ""


## A control in a few words: [code]#7 Button "Play"[/code].
func describe(control: Control) -> String:
	var text: String = text_of(control)
	var hint: String = _hint_of(control)
	var out: String = "%s%d %s" % [ID_PREFIX, _id_of(control), JsonValues.type_name(control)]
	if not text.is_empty():
		out += " \"%s\"" % text.replace("\n", " ").left(MAX_TEXT)
	elif hint.is_empty() and not str(control.name).begins_with("@"):
		out += " " + control.name
	return out + (" (%s)" % hint if not hint.is_empty() else "")


func pressable_names(most: int) -> PackedStringArray:
	var out: PackedStringArray = PackedStringArray()
	for control: Control in _visible_controls():
		if is_pressable(control) and out.size() < most:
			out.append(describe(control))
	return out


## Scrolls until the control can be seen. False when nothing had to move.
func scroll_to(control: Control) -> bool:
	var has_moved: bool = false
	var parent: Node = control.get_parent()
	while parent != null:
		if parent is ScrollContainer and _is_scrolled_away(control, parent):
			(parent as ScrollContainer).ensure_control_visible(control)
			has_moved = true
		parent = parent.get_parent()
	return has_moved


static func centre_of(control: Control) -> Vector2:
	return control.get_global_transform_with_canvas() * (control.size * 0.5)


static func is_pressable(control: Control) -> bool:
	return control is BaseButton or control is LineEdit or control is TextEdit or control is Slider \
			or control is ItemList or control is TabBar or control is SpinBox or control is Tree \
			or control is MenuBar


## The text a player reads on it. Empty for an empty field; see [method _hint_of].
static func text_of(control: Control) -> String:
	if control is LineEdit:
		var edit: LineEdit = control as LineEdit
		return SECRET_TEXT if edit.secret and not edit.text.is_empty() else edit.text
	if control is RichTextLabel:
		var parsed: String = (control as RichTextLabel).get_parsed_text().strip_edges()
		return parsed if not parsed.is_empty() else control.tooltip_text
	if control is TabBar:
		var bar: TabBar = control as TabBar
		var titles: PackedStringArray = PackedStringArray()
		for i: int in bar.tab_count:
			if not bar.is_tab_hidden(i):
				var title: String = bar.get_tab_title(i).strip_edges()
				if not title.is_empty():
					titles.append(control.tr(title))
		return " | ".join(titles) if not titles.is_empty() else control.tooltip_text
	for property: StringName in [&"text", &"title"]:
		if property in control:
			var text: String = str(control.get(property)).strip_edges()
			if not text.is_empty():
				return control.tr(text)
	# Buttons are often a card with labels inside.
	if control is BaseButton:
		var parts: PackedStringArray = PackedStringArray()
		for label: Node in control.find_children("*", "Label", true, false):
			if (label as Label).is_visible_in_tree() and not (label as Label).text.is_empty():
				parts.append(control.tr((label as Label).text))
		if parts.is_empty():
			for rich: Node in control.find_children("*", "RichTextLabel", true, false):
				var rich_label: RichTextLabel = rich as RichTextLabel
				var rich_text: String = rich_label.get_parsed_text().strip_edges()
				if rich_label.is_visible_in_tree() and not rich_text.is_empty():
					parts.append(rich_text)
		if not parts.is_empty():
			return " · ".join(parts)
	return control.tooltip_text


## What a text field asks for; it is found by that whatever was typed into it.
static func _hint_of(control: Control) -> String:
	if control is LineEdit:
		return control.tr((control as LineEdit).placeholder_text)
	return control.tr((control as TextEdit).placeholder_text) if control is TextEdit else ""


func _line_for(control: Control, with_path: bool) -> String:
	var rect: Rect2 = _rect_of(control)
	var out: String = "%s [%d,%d %dx%d]" % [describe(control), roundi(rect.position.x), roundi(rect.position.y),
			roundi(rect.size.x), roundi(rect.size.y)]
	if control is BaseButton:
		var button: BaseButton = control as BaseButton
		if button.toggle_mode and not button is OptionButton:
			out += " on" if button.button_pressed else " off"
		if button.disabled:
			out += " disabled"
	elif control is Range:
		out += " value=%s of %s..%s" % [(control as Range).value, (control as Range).min_value, (control as Range).max_value]
	if control.has_focus():
		out += " focused"
	var scroll: ScrollContainer = _scroll_of(control)
	if scroll != null and _is_scrolled_away(control, scroll):
		out += " scrolled away"
	if with_path:
		out += " " + str(control.get_path())
	elif control.get_viewport() != root:
		out += " in " + control.get_viewport().name
	return out


func _id_of(control: Control) -> int:
	var instance: int = control.get_instance_id()
	if not _ids.has(instance):
		_ids[instance] = _ids.size() + 1
		_by_id[_ids[instance]] = instance
	return _ids[instance]


static func _matches(control: Control, text: String, needle: String) -> bool:
	return text.containsn(needle) or str(control.name).containsn(needle) or _hint_of(control).containsn(needle)


static func _rect_of(control: Control) -> Rect2:
	return control.get_global_transform_with_canvas() * Rect2(Vector2.ZERO, control.size)


func _visible_controls() -> Array[Control]:
	var out: Array[Control] = []
	for node: Node in root.find_children("*", "Control", true, false):
		var control: Control = node as Control
		if not _is_control_visible(control):
			continue
		out.append(control)
		if control is TabContainer:
			var tab_bar: TabBar = (control as TabContainer).get_tab_bar()
			if tab_bar != null and _is_control_visible(tab_bar) and not (tab_bar in out):
				out.append(tab_bar)
	return out


static func _is_control_visible(control: Control) -> bool:
	if not control.is_visible_in_tree() or not _is_viewport_visible(control):
		return false
	if control.size.x < 1.0 or control.size.y < 1.0:
		return false
	if control.get_global_transform_with_canvas().get_scale().is_zero_approx() or _opacity(control) < 0.05:
		return false
	return control.get_viewport().get_visible_rect().intersects(_rect_of(control)) or _scroll_of(control) != null


static func _is_viewport_visible(control: Control) -> bool:
	var viewport: Viewport = control.get_viewport()
	while viewport is SubViewport:
		var parent: Node = viewport.get_parent()
		while parent != null:
			if parent is CanvasItem:
				if not (parent as CanvasItem).is_visible_in_tree():
					return false
				break
			if parent is SubViewport:
				break
			parent = parent.get_parent()
		var next_viewport: Viewport = viewport.get_parent().get_viewport() if viewport.get_parent() != null else null
		if next_viewport == viewport:
			break
		viewport = next_viewport
	return true


static func _scroll_of(control: Control) -> ScrollContainer:
	var parent: Node = control.get_parent()
	while parent != null and not parent is ScrollContainer:
		parent = parent.get_parent()
	return parent as ScrollContainer


static func _is_scrolled_away(control: Control, scroll: ScrollContainer) -> bool:
	return not _rect_of(scroll).has_point(centre_of(control))


static func _opacity(control: Control) -> float:
	var alpha: float = control.self_modulate.a
	var node: Node = control
	while node is CanvasItem:
		alpha *= (node as CanvasItem).modulate.a
		node = node.get_parent()
	return alpha
