"""Ready for Frappe's MCP server (Frappe v16.53+, /api/v2/mcp): what an AI agent connected to a site sees of this app.

Frappe's API discovery (frappe/api/discovery.py) finds every module-level @frappe.whitelist function by reading the
app's source, describes it by the first line of its docstring (search_methods), and gives its parameters with their
types (from the annotations), its HTTP methods and its whole docstring (get_method_schema). call_method runs a method
whitelisted for GET only as a GET. So every whitelisted function here has a docstring whose first line is a whole
sentence, an annotation on every parameter and on its return, and an explicit methods=.

The app's skills (skills/<name>/SKILL.md at the repo root, served as skill://accounts_intelligence/...) are checked
by the rules of frappe/mcp/skill_files.py (validate_frontmatter), re-implemented here: frappe.mcp is not on every
bench this app supports. Every method a skill names must exist and be whitelisted.

Source only: nothing is imported from the modules checked, nothing reads the database.
"""

import ast
import json
import re
from pathlib import Path

import yaml

from accounts_intelligence.tests.test_auth import FrappeTestCase

PACKAGE = Path(__file__).resolve().parents[1]
APP = PACKAGE.name
SKILLS = PACKAGE.parent / "skills"
HTTP_METHODS = {"GET", "POST", "PUT", "DELETE"}

# frappe/mcp/skill_files.py
FRONTMATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
# a method a skill names: a dotted path of this app, or a bare name followed by its arguments ("claim {doctype, …}")
DOTTED = re.compile(rf"\b{APP}(?:\.[a-z_][a-z0-9_]*)+")
BARE = re.compile(r"`([a-z_][a-z0-9_]*) \{")


def _whitelist_decorator(node) -> ast.expr | None:
	"""The @frappe.whitelist(...) decorator of a function, as discovery recognises it."""
	for decorator in node.decorator_list:
		target = decorator.func if isinstance(decorator, ast.Call) else decorator
		if isinstance(target, ast.Attribute) and target.attr == "whitelist":
			if isinstance(target.value, ast.Name) and target.value.id == "frappe":
				return decorator
		if isinstance(target, ast.Name) and target.id in ("whitelist", "whitelist_for_tests"):
			return decorator
	return None


def whitelisted() -> dict[str, tuple[Path, ast.FunctionDef, ast.expr]]:
	"""{dotted path: (file, function, decorator)} of every module-level whitelisted function outside the tests."""
	found = {}
	for path in sorted(PACKAGE.rglob("*.py")):
		relative = path.relative_to(PACKAGE)
		if "tests" in relative.parts or path.name.startswith("test_"):
			continue
		for node in ast.parse(path.read_text(), filename=str(path)).body:
			if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
				continue
			decorator = _whitelist_decorator(node)
			if decorator is None:
				continue
			parts = relative.with_suffix("").parts
			module = ".".join((APP, *(parts[:-1] if parts[-1] == "__init__" else parts)))
			found[f"{module}.{node.name}"] = (relative, node, decorator)
	return found


def _parameters(node) -> list[ast.arg]:
	args = node.args
	every = [*args.posonlyargs, *args.args, *args.kwonlyargs]
	every += [a for a in (args.vararg, args.kwarg) if a]
	return [a for a in every if a.arg not in ("self", "cls")]


def _methods(decorator) -> list[str] | None:
	"""The decorator's methods=[...] as strings, or None when it has none or it is not a literal list."""
	if not isinstance(decorator, ast.Call):
		return None
	for keyword in decorator.keywords:
		if keyword.arg == "methods":
			try:
				value = ast.literal_eval(keyword.value)
			except ValueError:
				return None
			return list(value) if isinstance(value, list | tuple) else None
	return None


def validate_frontmatter(metadata, directory_name: str) -> None:
	"""frappe.mcp.skill_files.validate_frontmatter (Frappe v16.53), raising ValueError as it does."""
	if not isinstance(metadata, dict) or not all(isinstance(key, str) for key in metadata):
		raise ValueError("frontmatter must be an object with string keys")
	name = metadata.get("name")
	if not isinstance(name, str) or len(name) > 64 or not SKILL_NAME.fullmatch(name):
		raise ValueError("invalid skill name")
	if name != directory_name:
		raise ValueError("skill name must match its directory")
	for field, maximum in (("description", 1024), ("compatibility", 500)):
		if field == "description" or field in metadata:
			value = metadata.get(field)
			if not isinstance(value, str) or not value.strip() or len(value) > maximum:
				raise ValueError(f"{field} must contain 1 to {maximum} characters")
	for field in ("license", "allowed-tools"):
		if field in metadata and not isinstance(metadata[field], str):
			raise ValueError(f"{field} must be a string")
	if "metadata" in metadata:
		values = metadata["metadata"]
		if not isinstance(values, dict) or not all(
			isinstance(key, str) and isinstance(value, str) for key, value in values.items()
		):
			raise ValueError("metadata must map strings to strings")


def frontmatter(text: str, directory_name: str) -> dict:
	"""SkillFiles.frontmatter: YAML between --- lines, valid, and JSON values only (a YAML date is not)."""
	match = FRONTMATTER.match(text)
	if match is None:
		raise ValueError("SKILL.md requires YAML frontmatter")
	metadata = yaml.safe_load(match.group(1))
	validate_frontmatter(metadata, directory_name)
	if json.loads(json.dumps(metadata, allow_nan=False)) != metadata:
		raise ValueError("frontmatter must contain JSON-compatible values")
	return metadata


class TestWhitelistedMethods(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.methods = whitelisted()

	def test_found(self):
		# a scan that finds nothing would pass every check below
		self.assertGreater(len(self.methods), 100)
		self.assertIn(f"{APP}.gst.api.verdict", self.methods)

	def test_docstring_first_line_is_a_sentence(self):
		bad = []
		for path, (_file, node, _decorator) in self.methods.items():
			docstring = ast.get_docstring(node)
			first = docstring.splitlines()[0].strip() if docstring else ""
			# discovery shows this line alone: a whole sentence, not a fragment cut where the line wrapped
			if len(first) < 25 or not first.endswith((".", ".)")):
				bad.append(f"{path}: {first!r}")
		self.assertFalse(bad, "docstring's first line must be a whole sentence:\n" + "\n".join(bad))

	def test_every_parameter_and_return_annotated(self):
		bad = []
		for path, (_file, node, _decorator) in self.methods.items():
			missing = [a.arg for a in _parameters(node) if a.annotation is None]
			if node.returns is None:
				missing.append("return")
			if missing:
				bad.append(f"{path}: {', '.join(missing)}")
		self.assertFalse(bad, "annotations missing:\n" + "\n".join(bad))

	def test_explicit_http_methods(self):
		bad = []
		for path, (_file, _node, decorator) in self.methods.items():
			methods = _methods(decorator)
			if not methods or not set(methods) <= HTTP_METHODS:
				bad.append(f"{path}: {methods}")
		self.assertFalse(bad, "methods=[...] missing or not HTTP methods:\n" + "\n".join(bad))


class TestSkills(FrappeTestCase):
	def test_skills_ship_with_the_app(self):
		self.assertTrue(SKILLS.is_dir(), f"{SKILLS} is missing")
		self.assertGreaterEqual(len(list(SKILLS.glob("*/SKILL.md"))), 2)

	def test_frontmatter_valid(self):
		for skill in sorted(SKILLS.glob("*/SKILL.md")):
			with self.subTest(skill=skill.parent.name):
				metadata = frontmatter(skill.read_text(encoding="utf-8"), skill.parent.name)
				self.assertTrue(metadata["description"].strip())

	def test_rules_rejects(self):
		# the re-implemented rules refuse what Frappe's refuse
		good = "---\nname: one-skill\ndescription: Does one thing.\n---\nBody\n"
		self.assertEqual(frontmatter(good, "one-skill")["name"], "one-skill")
		for text, folder in (
			(good, "another-skill"),  # name is not the folder's
			("no frontmatter\n", "one-skill"),
			("---\nname: One_Skill\ndescription: x\n---\n", "One_Skill"),
			("---\nname: one-skill\ndescription: ''\n---\n", "one-skill"),
			("---\nname: one-skill\ndescription: " + "x" * 1025 + "\n---\n", "one-skill"),
			("---\nname: one-skill\ndescription: x\nmetadata:\n  since: 2026-12-13\n---\n", "one-skill"),
		):
			with self.subTest(text=text[:40]), self.assertRaises((ValueError, TypeError)):
				frontmatter(text, folder)

	def test_named_methods_exist(self):
		methods = whitelisted()
		names = {path.rsplit(".", 1)[1] for path in methods}
		bad = []
		for skill in sorted(SKILLS.glob("*/SKILL.md")):
			text = skill.read_text(encoding="utf-8")
			for path in set(DOTTED.findall(text)):
				# a module named as a prefix ("accounts_intelligence.gst.api.") is not a method
				if path not in methods and not any(m.startswith(path + ".") for m in methods):
					bad.append(f"{skill.parent.name}: {path}")
			for name in set(BARE.findall(text)):
				if name not in names:
					bad.append(f"{skill.parent.name}: {name}")
		self.assertFalse(bad, "skills name methods that are not whitelisted:\n" + "\n".join(bad))
