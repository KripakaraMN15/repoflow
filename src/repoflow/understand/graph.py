"""Intra-repo Python import graph built with `ast` (no regex), plus cycle detection.

Per-file facts (line count, raw imports, function complexities) are cached in memory by
(path, size, mtime), so repeated tool calls and new commits only re-read changed files.
The ast trees themselves are not kept, which bounds memory on large repos.
"""

from __future__ import annotations

import ast
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from .metrics import FunctionComplexity, function_complexities
from .walk import FileEntry, is_test_path, iter_entries, line_count

# ("import", name) or ("from", level, module, (names...))
RawImport = tuple


@dataclass
class ModuleNode:
    name: str  # dotted module name, e.g. "pkg.sub.mod"
    path: str  # repo-relative file path
    lines: int
    is_test: bool
    parsed: bool = True  # False when the file does not parse
    imports: set[str] = field(default_factory=set)
    complexities: list[FunctionComplexity] = field(default_factory=list)
    raw_imports: tuple[RawImport, ...] = ()


@dataclass
class ImportGraph:
    modules: dict[str, ModuleNode]
    unparsable: list[str]
    line_counts: dict[str, int] = field(default_factory=dict)  # rel path -> lines, every .py file

    def production(self) -> dict[str, ModuleNode]:
        return {n: m for n, m in self.modules.items() if not m.is_test}


def module_name(rel_path: str, root: Path, init_dirs: set[str] | None = None) -> str:
    """Dotted name importable from the top-most package's parent directory.

    Walks up from the file while directories contain __init__.py, so both flat
    and src/ layouts resolve to the name users actually import. `init_dirs` (repo-relative
    dirs that hold an __init__.py) avoids a filesystem check per level.
    """
    parts = rel_path.removesuffix(".py").split("/")
    dirs = parts[:-1]
    top = len(dirs)

    def has_init(n: int) -> bool:
        if init_dirs is not None:
            return "/".join(dirs[:n]) in init_dirs
        return (root.joinpath(*dirs[:n]) / "__init__.py").exists()

    while top > 0 and has_init(top):
        top -= 1
    name_parts = parts[top:]
    if name_parts and name_parts[-1] == "__init__":
        name_parts.pop()
    return ".".join(name_parts)


def _parse_bytes(data: bytes, filename: str) -> ast.Module | None:
    try:
        return ast.parse(data, filename=filename)
    except (SyntaxError, ValueError):
        return None


def _raw_imports(tree: ast.Module) -> tuple[RawImport, ...]:
    out: list[RawImport] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.extend(("import", a.name) for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            out.append(("from", node.level, node.module, tuple(a.name for a in node.names)))
    return tuple(out)


@dataclass(frozen=True)
class FileFacts:
    lines: int
    parsed: bool
    raw_imports: tuple[RawImport, ...]
    complexities: tuple[FunctionComplexity, ...]


_FACTS: dict[tuple[str, int, int], FileFacts] = {}
_FACTS_LIMIT = 50_000
_LOCK = threading.Lock()


def file_facts(entry: FileEntry) -> FileFacts:
    """Read and parse one .py file once; cached by (path, size, mtime_ns)."""
    key = (str(entry.path), entry.size, entry.mtime_ns)
    hit = _FACTS.get(key)
    if hit is not None:
        return hit
    data = entry.path.read_bytes()
    tree = _parse_bytes(data, str(entry.path))
    if tree is None:
        facts = FileFacts(line_count(data), False, (), ())
    else:
        facts = FileFacts(line_count(data), True, _raw_imports(tree), tuple(function_complexities(tree)))
    with _LOCK:
        if len(_FACTS) >= _FACTS_LIMIT:
            _FACTS.clear()
        _FACTS[key] = facts
    return facts


def _resolve(name: str, known: dict[str, ModuleNode]) -> str | None:
    """Longest prefix of `name` that is an internal module."""
    parts = name.split(".")
    for i in range(len(parts), 0, -1):
        candidate = ".".join(parts[:i])
        if candidate in known:
            return candidate
    return None


def _from_base(level: int, module: str | None, mod: ModuleNode) -> str:
    if not level:
        return module or ""
    package = mod.name.split(".")
    if not mod.path.endswith("__init__.py"):
        package = package[:-1]
    keep = len(package) - (level - 1)
    base = package[: max(keep, 0)]
    if module:
        base.append(module)
    return ".".join(base)


def _imports_of(mod: ModuleNode, known: dict[str, ModuleNode]) -> set[str]:
    found: set[str] = set()
    for raw in mod.raw_imports:
        if raw[0] == "import":
            targets = [raw[1]]
        else:
            base = _from_base(raw[1], raw[2], mod)
            targets = [f"{base}.{n}" if base else n for n in raw[3]]
        found.update(t for t in (_resolve(x, known) for x in targets) if t)
    found.discard(mod.name)
    return found


_GRAPHS: OrderedDict[tuple, ImportGraph] = OrderedDict()
_GRAPHS_LIMIT = 8


def build_graph(root: Path, entries: list[FileEntry] | None = None) -> ImportGraph:
    """Import graph of every .py file under root. Cached by the (path, size, mtime) of all .py
    files, so an unchanged tree returns the same graph without reading anything.
    Callers must treat the result as read-only."""
    if entries is None:
        entries = list(iter_entries(root))
    py = [e for e in entries if e.rel.endswith(".py")]
    key = (str(root), tuple((e.rel, e.size, e.mtime_ns) for e in py))
    with _LOCK:
        cached = _GRAPHS.get(key)
        if cached is not None:
            _GRAPHS.move_to_end(key)
            return cached
    graph = _assemble(py)
    with _LOCK:
        _GRAPHS[key] = graph
        while len(_GRAPHS) > _GRAPHS_LIMIT:
            _GRAPHS.popitem(last=False)
    return graph


def _assemble(py: list[FileEntry]) -> ImportGraph:
    init_dirs = {e.rel.rpartition("/")[0] for e in py if e.rel.rpartition("/")[2] == "__init__.py"}
    modules: dict[str, ModuleNode] = {}
    unparsable: list[str] = []
    line_counts: dict[str, int] = {}
    for e in py:
        facts = file_facts(e)
        line_counts[e.rel] = facts.lines
        name = module_name(e.rel, Path(), init_dirs)
        if not name or name in modules:
            continue
        if not facts.parsed:
            unparsable.append(e.rel)
        modules[name] = ModuleNode(
            name,
            e.rel,
            facts.lines,
            is_test_path(e.rel),
            facts.parsed,
            complexities=list(facts.complexities),
            raw_imports=facts.raw_imports,
        )
    for mod in modules.values():
        if mod.parsed:
            mod.imports = _imports_of(mod, modules)
    return ImportGraph(modules, unparsable, line_counts)


def find_cycles(edges: dict[str, set[str]]) -> list[list[str]]:
    """Strongly connected components with more than one module (Tarjan, iterative)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    cycles: list[list[str]] = []
    counter = 0

    for start in sorted(edges):
        if start in index:
            continue
        work = [(start, iter(sorted(edges.get(start, ()))))]
        index[start] = low[start] = counter
        counter += 1
        stack.append(start)
        on_stack.add(start)
        while work:
            node, children = work[-1]
            child = next(children, None)
            if child is not None:
                if child not in index:
                    index[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(sorted(edges.get(child, ())))))
                elif child in on_stack:
                    low[node] = min(low[node], index[child])
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                comp = []
                while True:
                    top = stack.pop()
                    on_stack.discard(top)
                    comp.append(top)
                    if top == node:
                        break
                if len(comp) > 1:
                    cycles.append(sorted(comp))
    return sorted(cycles, key=len, reverse=True)
