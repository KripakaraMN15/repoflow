"""Builds the RepoMap, hotspot ranking and architecture summary. Tools in tools.py are thin wrappers."""

from __future__ import annotations

import json
import threading
import time
from collections import Counter, OrderedDict
from pathlib import Path

from repoflow.core.models import ModuleInfo, RepoMap
from repoflow.core.store import FindingStore
from repoflow.core.workspace import RepoFlowError, parse_repo

from . import scan
from .graph import ImportGraph, build_graph, find_cycles
from .metrics import Churn, fast_head, git_churn, is_shallow, validate_since
from .walk import iter_entries

MAP_ARTIFACT = "repo_map.json"
TOP_MODULES = 25
TOP_LIST = 15


def _modules(graph: ImportGraph) -> list[ModuleInfo]:
    prod = sorted(graph.production().values(), key=lambda m: m.lines, reverse=True)
    return [ModuleInfo(m.path, m.lines, sorted(m.imports)) for m in prod[:TOP_MODULES]]


def build_repo_map(repo: str, root: Path, commit: str | None = None) -> RepoMap:
    entries = list(iter_entries(root))
    files = [e.path for e in entries]
    graph = build_graph(root, entries)
    pyproject = scan.load_pyproject(root)
    languages = scan.language_lines(
        files, {e.path: graph.line_counts[e.rel] for e in entries if e.rel in graph.line_counts}
    )
    framework, command, notes = scan.detect_tests(files, root, pyproject)
    native = scan.native_code_note(languages, root)
    if native:
        notes.append(native)
    if graph.unparsable:
        shown = ", ".join(graph.unparsable[:5])
        notes.append(
            f"{len(graph.unparsable)} Python file(s) failed to parse (Python 2 or templates?): {shown}"
        )
    if "Python" not in languages:
        notes.append("No Python code found: RepoFlow v1 only supports Python repos.")
    return RepoMap(
        repo=parse_repo(repo),
        commit=commit or fast_head(root),
        root=str(root),
        languages=languages,
        packages=scan.top_level_packages(files, root),
        entry_points=scan.entry_points(files, root, pyproject),
        test_framework=framework,
        test_command=command,
        modules=_modules(graph),
        readme_summary=scan.readme_excerpt(root),
        notes=notes,
    )


def cached_map(repo: str) -> dict | None:
    p = FindingStore(repo).artifact_path(MAP_ARTIFACT)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def load_or_build_map(repo: str, root: Path, refresh: bool) -> tuple[dict, bool]:
    """Return (map dict, was_cached). Cache is keyed by HEAD commit."""
    cached = cached_map(repo)
    head = fast_head(root)
    if cached and not refresh and cached.get("commit") == head:
        return cached, True
    data = build_repo_map(repo, root, head).to_dict()
    p = FindingStore(repo).artifact_path(MAP_ARTIFACT)
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data, False


_CHURN: OrderedDict[tuple[str, str, str], tuple[float, Churn]] = OrderedDict()
_CHURN_TTL_S = 600  # relative windows ("12 months ago") drift with the clock
_CHURN_LIMIT = 32
_CHURN_LOCK = threading.Lock()


def cached_churn(root: Path, git_since: str, head: str) -> Churn:
    """git_churn, memoized per (clone, HEAD commit, window) for a few minutes."""
    key = (str(root), head, git_since)
    now = time.monotonic()
    with _CHURN_LOCK:
        hit = _CHURN.get(key)
        if hit and now - hit[0] < _CHURN_TTL_S and head != "unknown":
            return hit[1]
    churn = git_churn(root, git_since)
    with _CHURN_LOCK:
        _CHURN[key] = (now, churn)
        while len(_CHURN) > _CHURN_LIMIT:
            _CHURN.popitem(last=False)
    return churn


def hotspots(root: Path, top: int, since: str) -> dict:
    git_since = validate_since(since)
    head = fast_head(root)
    churn = cached_churn(root, git_since, head)
    graph = build_graph(root)
    rows = []
    for mod in graph.production().values():
        commits = churn.commits.get(mod.path, 0)
        if not commits or not mod.parsed:
            continue
        funcs = sorted(mod.complexities, key=lambda f: f.complexity, reverse=True)
        total = sum(f.complexity for f in funcs)
        rows.append(
            {
                "file": mod.path,
                "churn": commits,
                "lines_changed": churn.lines_changed.get(mod.path, 0),
                "complexity_total": total,
                "complexity_max": funcs[0].complexity if funcs else 0,
                "lines": mod.lines,
                "top_functions": [
                    {"name": f.name, "line": f.line, "complexity": f.complexity} for f in funcs[:3]
                ],
            }
        )
    max_churn = max((r["churn"] for r in rows), default=1)
    max_cx = max((r["complexity_total"] for r in rows), default=1) or 1
    for r in rows:
        r["score"] = round((r["churn"] / max_churn) * (r["complexity_total"] / max_cx), 3)
    rows.sort(key=lambda r: (r["score"], r["churn"]), reverse=True)
    notes = []
    if not rows:
        notes.append(f"No Python files changed since '{since}'. Try a longer window, e.g. since='3 years'.")
    if is_shallow(root):
        notes.append("Shallow clone: churn only covers the fetched history and may be undercounted.")
    return {
        "commit": head,
        "since": since,
        "files_considered": len(rows),
        "hotspots": [{"rank": i + 1, **r} for i, r in enumerate(rows[:top])],
        "method": "score = (churn / max churn) x (total cyclomatic complexity / max total), test files excluded",
        "evidence_command": churn.command,
        "notes": notes,
    }


def architecture(root: Path) -> dict:
    graph = build_graph(root)
    prod = graph.production()
    if not prod:
        raise RepoFlowError(
            "No non-test Python modules found. Check the repo is Python and run analyze_repo."
        )
    edges = {n: {d for d in m.imports if d in prod} for n, m in prod.items()}
    fan_in: Counter[str] = Counter(d for deps in edges.values() for d in deps)

    def entry(name: str, **extra: int) -> dict:
        return {"module": name, "path": prod[name].path, **extra}

    core = [entry(n, imported_by=c) for n, c in fan_in.most_common(TOP_LIST)]
    leaves = sorted((n for n, deps in edges.items() if not deps and fan_in[n]), key=lambda n: -fan_in[n])
    fan_out = sorted(edges, key=lambda n: len(edges[n]), reverse=True)
    cycles = find_cycles(edges)
    return {
        "commit": fast_head(root),
        "module_count": len(prod),
        "import_edges": sum(len(d) for d in edges.values()),
        "core_modules": core,
        "leaf_modules": [entry(n, imported_by=fan_in[n]) for n in leaves[:TOP_LIST]],
        "most_dependent": [entry(n, imports=len(edges[n])) for n in fan_out[:TOP_LIST] if edges[n]],
        "isolated_modules": sum(1 for n in prod if not edges[n] and not fan_in[n]),
        "import_cycles": [c[:10] for c in cycles[:10]],
        "cycle_count": len(cycles),
        "method": "Static ast import analysis of non-test modules; dynamic imports are not seen.",
    }
