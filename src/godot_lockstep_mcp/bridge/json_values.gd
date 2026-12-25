extends RefCounted
## Engine values as short JSON: vectors as lists, nodes and resources as a readable tag.

const MAX_DEPTH: int = 5
const MAX_ITEMS: int = 200


static func encode(value: Variant, depth: int = 0) -> Variant:
	match typeof(value):
		TYPE_NIL, TYPE_BOOL, TYPE_INT:
			return value
		TYPE_FLOAT:
			var number: float = value
			return snappedf(number, 0.0001) if is_finite(number) else str(number)
		TYPE_STRING, TYPE_STRING_NAME, TYPE_NODE_PATH:
			return str(value)
		TYPE_VECTOR2, TYPE_VECTOR2I:
			return [encode(value.x), encode(value.y)]
		TYPE_VECTOR3, TYPE_VECTOR3I:
			return [encode(value.x), encode(value.y), encode(value.z)]
		TYPE_COLOR:
			return "#" + (value as Color).to_html()
		TYPE_OBJECT:
			return describe(value)
		TYPE_DICTIONARY:
			return _encode_dictionary(value, depth)
	if typeof(value) >= TYPE_ARRAY:
		return _encode_list(value, depth)
	return str(value)


static func describe(value: Variant) -> String:
	if not is_instance_valid(value):
		return "<freed>"
	var object: Object = value
	if object is Node:
		var node: Node = object
		return "<%s %s>" % [type_name(node), node.get_path() if node.is_inside_tree() else node.name]
	if object is Resource and not (object as Resource).resource_path.is_empty():
		return "<%s %s>" % [type_name(object), (object as Resource).resource_path]
	return "<%s>" % type_name(object)


## The script class if it has one, else the engine class.
static func type_name(object: Object) -> String:
	var script: Script = object.get_script() as Script
	while script != null:
		if not script.get_global_name().is_empty():
			return script.get_global_name()
		script = script.get_base_script()
	return object.get_class()


static func _encode_dictionary(value: Dictionary, depth: int) -> Variant:
	if depth >= MAX_DEPTH:
		return "{%d keys}" % value.size()
	var out: Dictionary = {}
	for key: Variant in value:
		if out.size() >= MAX_ITEMS:
			out["…"] = "%d more" % (value.size() - MAX_ITEMS)
			break
		out[str(key)] = encode(value[key], depth + 1)
	return out


static func _encode_list(value: Variant, depth: int) -> Variant:
	var size: int = value.size()
	if depth >= MAX_DEPTH:
		return "[%d items]" % size
	var out: Array = []
	for index: int in mini(size, MAX_ITEMS):
		out.append(encode(value[index], depth + 1))
	if size > MAX_ITEMS:
		out.append("… %d more" % (size - MAX_ITEMS))
	return out
