#!/usr/bin/env python3
"""Which tests a change needs (user, 2026-12-05: "only relevant areas need to be identified for regression instead of full system's
regression because it takes a lot of time"; then "Yes, adopt it").

Reads the files changed since `main` (committed on the branch, not yet committed, and new files) and prints:
  - FULL, with the reason, when a change touches what everything depends on: DocTypes, patches, hooks, install, the shared and
    money modules (HIGH_RISK). Then the full regression (e2e/regression.sh) runs. A shared module changed only inside functions
    that one area uses (CONTAINED, v1.4.1: the control site's reports in mis_more) is tested as that area instead;
  - otherwise "targeted", with the test modules to run, each with why: the changed module's own tests, the tests that import or
    name it, and the tests of the modules that import it (one level). The whole end-to-end and browser suites run as well (about
    3 minutes; a card count changed in increment 74 broke an end-to-end case that no module test covered).

Usage (in ~/frappe-bench):  env/bin/python apps/utility_billing/e2e/impact.py [base]      (base: default main)
  --names   the module names alone, one per line (impact.sh reads them)
Standard library only, so it runs with any Python."""

import os
import re
import subprocess
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # the app's repository
PKG = "utility_billing"

# Modules every bill, payment, report or screen goes through: a change to one of them gets the full regression.
HIGH_RISK = ("account", "account_engine", "allocation", "bill_engine", "billing", "gl", "mis", "mis_more", "periods", "rights", "access",
             "security", "settlement", "tariff_engine", "tax_engine", "testing")
FULL_RULES = (
	(r"(^|/)doctype/[^/]+/[^/]+\.json$", "a DocType's fields or settings (database change)"),
	(rf"^{PKG}/patches(/|\.txt$)", "a patch (data or database change)"),
	(rf"^{PKG}/hooks\.py$", "the hooks (events, scheduler, every page)"),
	(rf"^{PKG}/install\.py$", "install and migrate (indexes, defaults)"),
	(rf"^{PKG}/fixtures/", "fixtures loaded at migrate"),
	(rf"^{PKG}/{PKG}/({'|'.join(HIGH_RISK)})\.py$", "a shared or money module every bill, payment or report uses"),
	(r"^(pyproject\.toml|requirements.*\.txt|package\.json)$", "dependencies or the platform version"),
)
# Functions in a shared module that only one part of the product uses (user, 2026-12-05: "the regression should touch only relevant
# areas"; then "update impact.py as you proposed"). When every changed line of a shared module lies inside these functions, the
# change is targeted, not FULL: it gets the tests of the module named here (and what imports it), as if that module had changed.
# A changed line anywhere else in the file (an import, a helper, a comment between functions) still makes it FULL.
CONTAINED = {
	f"{PKG}/{PKG}/mis_more.py": {"licence_receivables": "licensing", "licence_revenue": "licensing"},  # the control site's reports
}
NO_TESTS = (r"\.(md|txt|png|jpg|jpeg|svg|webp|ico|docx|pdf)$", r"^e2e/", r"^\.github/", r"^server/")  # e2e and docs: the suites run anyway


def git(*args) -> list[str]:
	out = subprocess.run(["git", "-C", APP, *args], capture_output=True, text=True, check=True).stdout
	return [line.strip() for line in out.splitlines() if line.strip()]


def changed_files(base: str) -> list[str]:
	files = git("diff", "--name-only", f"{base}...HEAD") + git("diff", "--name-only", "HEAD") + git("ls-files", "--others", "--exclude-standard")
	return sorted(set(files))


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.M)


def changed_lines(base: str, path: str) -> set[int]:
	"""Line numbers of the file as it is now that were added or changed since the branch left `base` (committed or not). A deletion
	counts as the lines on both sides of where it was."""
	fork = git("merge-base", base, "HEAD")[0]
	diff = subprocess.run(["git", "-C", APP, "diff", "-U0", fork, "--", path], capture_output=True, text=True, check=True).stdout
	lines = set()
	for _a, _b, start, count in HUNK.findall(diff):
		start, count = int(start), int(count or 1)
		lines.update(range(start, start + count) if count else (start, start + 1))
	return lines


def contained_in(base: str, path: str) -> str:
	"""For a shared module in CONTAINED: the module whose tests cover the change, when every changed line is inside one of its listed
	functions (their decorators included); otherwise ""."""
	import ast  # noqa: PLC0415

	allowed = CONTAINED.get(path)
	if not allowed or not os.path.exists(os.path.join(APP, path)):
		return ""
	with open(os.path.join(APP, path), encoding="utf-8") as fh:
		tree = ast.parse(fh.read())
	spans = {}
	for node in tree.body:
		if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
			first = min([d.lineno for d in node.decorator_list] + [node.lineno])
			spans[node.name] = (first, node.end_lineno)
	owners = set()
	for line in changed_lines(base, path):
		name = next((n for n, (a, b) in spans.items() if a <= line <= b), None)
		if name not in allowed:
			return ""
		owners.add(allowed[name])
	return owners.pop() if len(owners) == 1 else ""


def dotted(path: str) -> str:
	return path[:-3].replace("/", ".") if path.endswith(".py") else ""


IMPORT_FROM = re.compile(r"^\s*from\s+([\w.]+)\s+import\s+\(?([\w\s,]+)", re.M)
IMPORT = re.compile(r"^\s*import\s+([\w.]+)", re.M)


def imports_of(text: str) -> set[str]:
	"""The dotted names a file imports: `from a.b import c, d` gives a.b, a.b.c and a.b.d (c may be a module or a name in a.b)."""
	names = set()
	for parent, items in IMPORT_FROM.findall(text):
		names.add(parent)
		names.update(f"{parent}.{n.strip()}" for n in items.replace("\n", ",").split(",") if n.strip() and n.strip() != "as")
	names.update(IMPORT.findall(text))
	return names


def python_files() -> dict[str, str]:
	out = {}
	for root, dirs, files in os.walk(os.path.join(APP, PKG)):
		dirs[:] = [d for d in dirs if d not in ("node_modules", "__pycache__", "public")]
		for f in files:
			if f.endswith(".py"):
				path = os.path.relpath(os.path.join(root, f), APP).replace(os.sep, "/")
				with open(os.path.join(root, f), encoding="utf-8") as fh:
					out[path] = fh.read()
	return out


def is_test(path: str) -> bool:
	return os.path.basename(path).startswith("test_")


def module_of(path: str, sources: dict) -> str:
	"""The Python module a changed file belongs to: itself, or for a page or form (login.html, a DocType's .js) the .py beside it."""
	if path.endswith(".py"):
		return path
	stem = os.path.splitext(path)[0] + ".py"
	if stem in sources:
		return stem
	folder = os.path.dirname(path)
	beside = f"{folder}/{os.path.basename(folder)}.py"  # doctype/meter/meter.js -> doctype/meter/meter.py
	return beside if beside in sources else ""


def tests_for(module_path: str, sources: dict, imports: dict) -> dict[str, str]:
	"""{test module: why} for one changed module."""
	name, stem = dotted(module_path), os.path.basename(module_path)[:-3]
	found = {}
	own = f"{os.path.dirname(module_path)}/test_{stem}.py"
	if own in sources:
		found[own] = f"the tests of {stem}"
	for path, text in sources.items():
		if is_test(path) and path not in found and (name in imports[path] or name in text):
			found[path] = f"imports or names {stem}"
	return found


def analyse(base: str):
	files = changed_files(base)
	sources = python_files()
	imports = {p: imports_of(t) for p, t in sources.items()}
	full, tests, notes = [], {}, []
	for path in files:
		owner = contained_in(base, path)
		if owner:
			notes.append(f"{path}: changed only inside {', '.join(sorted(CONTAINED[path]))}, tested as {owner}")
			path = f"{PKG}/{PKG}/{owner}.py"
		for rule, why in FULL_RULES:
			if re.search(rule, path):
				full.append(f"{path}: {why}")
				break
		else:
			if any(re.search(r, path) for r in NO_TESTS):
				continue
			if is_test(path) and path.endswith(".py"):
				tests.setdefault(path, "changed test")
				continue
			module = module_of(path, sources)
			if not module:
				notes.append(f"{path}: no Python module (screens and assets): covered by the browser and end-to-end suites")
				continue
			for t, why in tests_for(module, sources, imports).items():
				tests.setdefault(t, f"{why} ({path})")
			# one level up: the modules that import this one, and their tests
			name = dotted(module)
			for user, used in imports.items():
				if user != module and not is_test(user) and name in used:
					for t, why in tests_for(user, sources, imports).items():
						tests.setdefault(t, f"{why}, which uses {os.path.basename(module)[:-3]} ({path})")
	return files, full, tests, notes


def main():
	args = [a for a in sys.argv[1:] if not a.startswith("--")]
	base = args[0] if args else "main"
	files, full, tests, notes = analyse(base)
	names = sorted(dotted(t) for t in tests)
	if "--names" in sys.argv:
		print("FULL" if full else "\n".join(names))
		return
	print(f"Changed since {base}: {len(files)} file(s)")
	for f in files:
		print(f"  {f}")
	if full:
		print("\nVERDICT: FULL regression (e2e/regression.sh), because:")
		for line in full:
			print(f"  {line}")
		return
	print(f"\nVERDICT: targeted. {len(names)} test module(s), then the whole end-to-end and browser suites:")
	for t in sorted(tests):
		print(f"  {dotted(t)}  <- {tests[t]}")
	for n in notes:
		print(f"  note: {n}")


if __name__ == "__main__":
	main()
