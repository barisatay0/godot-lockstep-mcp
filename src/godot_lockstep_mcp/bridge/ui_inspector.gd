extends RefCounted
## Finds and presses what a player can see: visible controls with their text and place, also inside
## SubViewports such as the phone.

const MAX_LISTED: int = 150
## Stands for what is typed into a password field.
const SECRET_TEXT: String = "••••"


static func list_controls(root: Window, only_interactive: bool, needle: String) -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	for control: Control in _visible_controls(root):
		var pressable: bool = is_pressable(control)
		var text: String = text_of(control)
		if (only_interactive and not pressable) or (not only_interactive and not pressable and text.is_empty()):
			continue
		if not needle.is_empty() and not _matches(control, text, needle):
			continue
		var rect: Rect2 = _rect_of(control)
		var entry: Dictionary = {
			"path": str(control.get_path()),
			"type": control.get_class(),
			"rect": [roundi(rect.position.x), roundi(rect.position.y), roundi(rect.size.x), roundi(rect.size.y)],
		}
		if not text.is_empty():
			entry["text"] = text
		if pressable:
			entry["pressable"] = true
		if control is BaseButton and (control as BaseButton).disabled:
			entry["disabled"] = true
		if control.has_focus():
			entry["focused"] = true
		if control.get_viewport() != root:
			entry["viewport"] = str(control.get_viewport().get_path())
		out.append(entry)
		if out.size() >= MAX_LISTED:
			break
	return out


## The control at a node path, or the best visible match for a text: pressable first, exact before partial.
static func find_control(root: Window, target: String) -> Control:
	if target.begins_with("/root"):
		return root.get_node_or_null(target) as Control
	var best: Control = null
	var best_score: int = 0
	for control: Control in _visible_controls(root):
		var text: String = text_of(control)
		if not _matches(control, text, target):
			continue
		var score: int = 1 + (4 if is_pressable(control) else 0) + (2 if text.to_lower() == target.to_lower() else 0)
		if score > best_score:
			best = control
			best_score = score
	return best


static func centre_of(control: Control) -> Vector2:
	return control.get_global_transform_with_canvas() * (control.size * 0.5)


static func is_pressable(control: Control) -> bool:
	return control is BaseButton or control is LineEdit or control is TextEdit or control is Slider \
			or control is ItemList or control is TabBar


static func text_of(control: Control) -> String:
	if control is LineEdit:
		var edit: LineEdit = control as LineEdit
		if edit.text.is_empty():
			return edit.tr(edit.placeholder_text)
		if edit.secret:
			return SECRET_TEXT
	for property: StringName in [&"text", &"title"]:
		if property in control:
			var text: String = str(control.get(property)).strip_edges()
			if not text.is_empty():
				return control.tr(text)
	# Buttons here are often a card with labels inside.
	if control is BaseButton:
		var parts: PackedStringArray = PackedStringArray()
		for label: Node in control.find_children("*", "Label", true, false):
			if (label as Label).is_visible_in_tree() and not (label as Label).text.is_empty():
				parts.append(control.tr((label as Label).text))
		if not parts.is_empty():
			return " · ".join(parts)
	return control.tooltip_text


static func _matches(control: Control, text: String, needle: String) -> bool:
	# A field that was filled in is still found by its placeholder.
	if control is LineEdit and control.tr((control as LineEdit).placeholder_text).containsn(needle):
		return true
	return text.containsn(needle) or str(control.name).containsn(needle)


static func _rect_of(control: Control) -> Rect2:
	return control.get_global_transform_with_canvas() * Rect2(Vector2.ZERO, control.size)


static func _visible_controls(root: Window) -> Array[Control]:
	var out: Array[Control] = []
	for node: Node in root.find_children("*", "Control", true, false):
		var control: Control = node as Control
		if not control.is_visible_in_tree() or control.size.x < 1.0 or control.size.y < 1.0:
			continue
		if control.get_global_transform_with_canvas().get_scale().is_zero_approx() or _opacity(control) < 0.05:
			continue
		if control.get_viewport().get_visible_rect().intersects(_rect_of(control)):
			out.append(control)
	return out


static func _opacity(control: Control) -> float:
	var alpha: float = control.self_modulate.a
	var node: Node = control
	while node is CanvasItem:
		alpha *= (node as CanvasItem).modulate.a
		node = node.get_parent()
	return alpha
