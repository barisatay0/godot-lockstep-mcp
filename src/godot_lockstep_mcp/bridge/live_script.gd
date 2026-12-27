extends RefCounted
## Compiles GDScript sent by the agent. It sees [code]tree[/code], [code]root[/code], [code]scene[/code],
## every autoload and every class_name of the project.

## Lines before the agent's first line, to translate positions in compile errors.
const LINE_OFFSET: int = 3
const HEAD: String = "extends RefCounted\n%s\nfunc run() -> Variant:\n"
const TAIL: String = "\n\treturn null\nvar tree: SceneTree\nvar root: Window:\n\tget: return tree.root\nvar scene: Node:\n\tget: return tree.current_scene\n"
const WARNINGS: String = "debug/gdscript/warnings/"

static var _ignore_line: String = ""


## An object with [code]run()[/code], or null when it does not compile. [param body] is indented by tabs;
## [param extra] is more code for the class.
static func compile(body: String, tree: SceneTree, extra: String = "") -> RefCounted:
	var script: GDScript = GDScript.new()
	script.source_code = HEAD % _ignore_warnings() + body + TAIL + extra
	if script.reload() != OK:
		return null
	var made: RefCounted = script.new()
	made.set(&"tree", tree)
	return made


static func compile_expression(expression: String, tree: SceneTree) -> RefCounted:
	return compile("\treturn (%s)" % expression, tree)


## A project may treat any warning as an error; quick code from an agent should run all the same. The names
## come from the running engine, because an unknown one would itself be an error.
static func _ignore_warnings() -> String:
	if _ignore_line.is_empty():
		var names: PackedStringArray = PackedStringArray()
		for property: Dictionary in ProjectSettings.get_property_list():
			var setting: String = property["name"]
			if setting.begins_with(WARNINGS) and int(property["type"]) == TYPE_INT:
				names.append("\"%s\"" % setting.trim_prefix(WARNINGS))
		_ignore_line = "@warning_ignore_start(%s)" % ", ".join(names)
	return _ignore_line
