extends RefCounted
## The live scene tree as short text, and the script variables of one node.

const JsonValues = preload("json_values.gd")
const MAX_LINES: int = 300
const EXTRA_PROPERTIES: Array[StringName] = [&"global_position", &"visible", &"size", &"process_mode"]


static func inspect(root: Node, params: Dictionary) -> Dictionary:
	var start: Node = root.get_node_or_null(str(params.get("path", "/root")))
	if start == null:
		return {"error": "no node at %s" % params.get("path")}
	var lines: PackedStringArray = PackedStringArray()
	lines = _list(start, 0, int(params.get("depth", 3)), str(params.get("filter", "")), lines)
	var result: Dictionary = {"tree": "\n".join(lines)}
	if lines.size() >= MAX_LINES:
		result["truncated"] = "only %d lines; use path, depth or filter" % MAX_LINES
	if bool(params.get("properties", false)):
		result["properties"] = _properties_of(start)
		var groups: PackedStringArray = PackedStringArray()
		for group: StringName in start.get_groups():
			var name: String = String(group)
			if not name.begins_with("_"):
				groups.append(name)
		if not groups.is_empty():
			result["groups"] = groups
	return {"result": result}


static func _list(node: Node, level: int, depth: int, needle: String, lines: PackedStringArray) -> PackedStringArray:
	if lines.size() >= MAX_LINES:
		return lines
	var type: String = JsonValues.type_name(node)
	if needle.is_empty():
		var hidden: int = node.get_child_count() if level >= depth else 0
		lines.append("%s%s (%s)%s" % ["  ".repeat(level), node.name, type, " +%d" % hidden if hidden > 0 else ""])
		if level >= depth:
			return lines
	elif str(node.name).containsn(needle) or type.containsn(needle):
		lines.append("%s (%s)" % [node.get_path(), type])
	for child: Node in node.get_children():
		lines = _list(child, level + 1, depth, needle, lines)
	return lines


static func _properties_of(node: Node) -> Dictionary:
	var out: Dictionary = {}
	for property: Dictionary in node.get_property_list():
		if int(property["usage"]) & PROPERTY_USAGE_SCRIPT_VARIABLE:
			out[property["name"]] = JsonValues.encode(node.get(str(property["name"])), 3)
	for name: StringName in EXTRA_PROPERTIES:
		if name in node:
			out[String(name)] = JsonValues.encode(node.get(name))
	return out
