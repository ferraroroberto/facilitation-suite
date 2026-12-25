"""Facts that must have one home, checked on the source so a second copy fails here:

* a module-level constant collection (the loopback host set) is defined in one Python module, and the others import it;
* the quiz player's HTML escape, the guard on participant text, and its ``sleep`` live in one script that both pages import.
"""

from __future__ import annotations

import ast
import re
from collections import defaultdict

from src.configuration.config import PROJECT_ROOT
from tests.unit.webapp.node_probe import probe_module

PLAYER_STATIC = PROJECT_ROOT / "app" / "webapp" / "player" / "static"
SHARED = PLAYER_STATIC / "shared.js"
# Told by what it does, not by its name: a copy under another name is still a second escape.
JS_HOMES = {"the HTML escape": re.compile(r"""['"]&amp;['"]"""), "sleep": re.compile(r"\bconst sleep\b|\bfunction sleep\b")}


def _constant_collection(node: ast.stmt) -> tuple[str, frozenset[str]] | None:
    """``(name, members)`` of a module-level ``UPPER_CASE = (...)`` / ``[...]`` / ``{...}`` of literals."""
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target, value = node.targets[0], node.value
    elif isinstance(node, ast.AnnAssign) and node.value is not None:
        target, value = node.target, node.value
    else:
        return None
    if not (isinstance(target, ast.Name) and target.id.isupper()):
        return None
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in ("frozenset", "set", "tuple"):
        value = value.args[0] if value.args else value
    if not isinstance(value, (ast.Tuple, ast.List, ast.Set)):
        return None
    try:
        return target.id, frozenset(repr(ast.literal_eval(member)) for member in value.elts)
    except ValueError:
        return None


def test_a_constant_collection_is_defined_once() -> None:
    homes: dict[tuple[str, frozenset[str]], list[str]] = defaultdict(list)
    for root in ("app", "src"):
        for path in sorted((PROJECT_ROOT / root).rglob("*.py")):
            for node in ast.parse(path.read_text(encoding="utf-8"), filename=str(path)).body:
                found = _constant_collection(node)
                if found:
                    homes[found].append(path.relative_to(PROJECT_ROOT).as_posix())
    copies = {name: paths for (name, _), paths in homes.items() if len(paths) > 1}
    assert not copies, f"define it in one module and import it from the others: {copies}"


def test_the_player_scripts_share_one_escape_and_one_sleep() -> None:
    scripts = sorted(p for p in PLAYER_STATIC.rglob("*.js") if "fleet" not in p.parts)
    for what, pattern in JS_HOMES.items():
        homes = [path.name for path in scripts if pattern.search(path.read_text(encoding="utf-8"))]
        assert homes == [SHARED.name], f"{what} belongs in {SHARED.name} only, found in {homes}"
    for page in ("play/play.js", "form/form.js"):
        source = (PLAYER_STATIC / page).read_text(encoding="utf-8")
        assert re.search(r"^import \{ esc, sleep \} from '/play/static/shared\.js';$", source, re.M), page


def test_the_shared_escape_covers_markup_and_both_quotes() -> None:
    probed = probe_module(SHARED, """
const m = await import(process.argv[1]);
console.log(JSON.stringify({ all: m.esc(`<a b="c" d='e'>&</a>`), empty: [m.esc(null), m.esc(undefined)], number: m.esc(0) }));
""")
    assert probed == {
        "all": "&lt;a b=&quot;c&quot; d=&#39;e&#39;&gt;&amp;&lt;/a&gt;",
        "empty": ["", ""],
        "number": "0",
    }
