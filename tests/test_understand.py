"""Tests for repoflow.understand: no network, tiny git repos built in tmp_path."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import commit_all, copy_repo, run_git
from repoflow.core.workspace import RepoFlowError, repo_path
from repoflow.understand import tools
from repoflow.understand.graph import find_cycles, module_name
from repoflow.understand.metrics import function_complexities, validate_since

REPO = "demo/proj"

FILES = {
    "pyproject.toml": (
        '[project]\nname = "proj"\ndependencies = []\n'
        '[project.scripts]\nproj = "proj.cli:main"\n'
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\n"
    ),
    "README.md": "[![CI](https://x/badge.svg)](https://x)\n\n# Proj\n\nDoes useful things.\n",
    "src/proj/__init__.py": "from .core import run\n",
    "src/proj/__main__.py": "from proj.cli import main\nmain()\n",
    "src/proj/core.py": (
        "from . import util\n\n"
        "def run(x):\n"
        "    if x > 1 and x < 10:\n"
        "        for i in range(x):\n"
        "            if i % 2:\n"
        "                return util.helper(i)\n"
        "    return 0\n"
    ),
    "src/proj/util.py": "def helper(i):\n    return i * 2\n",
    "src/proj/cli.py": "import proj.core\nfrom proj import util\n\ndef main():\n    print(proj.core.run(3))\n",
    "src/proj/a.py": "from proj import b\n",
    "src/proj/b.py": "from proj import a\n",
    "tests/test_core.py": "from proj.core import run\n\ndef test_run():\n    assert run(0) == 0\n",
}


def _git(root: Path, *args: str) -> None:
    run_git(root, *args)


def _build(root: Path) -> None:
    for rel_path, text in FILES.items():
        p = root / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (root / ".rfvenv" / "lib").mkdir(parents=True)
    (root / ".rfvenv" / "lib" / "junk.py").write_text("import os\n" * 1000, encoding="utf-8")
    _git(root, "init", "-q")
    commit_all(root, "init")
    (root / "src/proj/core.py").write_text(FILES["src/proj/core.py"] + "\n# tweak\n", encoding="utf-8")
    _git(root, "commit", "-q", "-am", "tweak core")


@pytest.fixture
def repo(tmp_path, monkeypatch, repo_template) -> Path:
    monkeypatch.setenv("REPOFLOW_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("REPOFLOW_SANDBOX", "local")
    template, _ = repo_template("understand", _build)
    return copy_repo(template, repo_path(REPO))


def test_analyze_repo_builds_map(repo):
    m = tools.analyze_repo(REPO)
    assert m["cached"] is False
    assert m["repo"] == REPO and len(m["commit"]) == 40
    assert m["languages"]["Python"] < 1000  # .rfvenv skipped
    assert m["packages"] == ["proj (src/proj)"]
    assert "proj = proj.cli:main" in m["entry_points"]
    assert any(e.startswith("python -m proj") for e in m["entry_points"])
    assert m["test_framework"] == "pytest" and m["test_command"] == "python -m pytest -q"
    paths = {mod["path"]: mod for mod in m["modules"]}
    assert "tests/test_core.py" not in paths
    assert paths["src/proj/cli.py"]["imports"] == ["proj.core", "proj.util"]
    assert paths["src/proj/core.py"]["imports"] == ["proj.util"]
    assert "badge" not in m["readme_summary"] and "# Proj" in m["readme_summary"]


def test_analyze_repo_caches_by_commit(repo):
    tools.analyze_repo(REPO)
    assert tools.analyze_repo(REPO)["cached"] is True
    assert tools.analyze_repo(REPO, refresh=True)["cached"] is False
    (repo / "src/proj/new.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "new")
    assert tools.analyze_repo(REPO)["cached"] is False


def test_resource_requires_analysis_then_returns_json(repo):
    with pytest.raises(RepoFlowError, match="analyze_repo"):
        tools.repo_map_resource("demo", "proj")
    tools.analyze_repo(REPO)
    assert json.loads(tools.repo_map_resource("demo", "proj"))["repo"] == REPO


def test_no_tests_note(repo):
    for f in (repo / "tests").iterdir():
        f.unlink()
    m = tools.analyze_repo(REPO, refresh=True)
    assert m["test_framework"] is None
    assert any("No tests found" in n for n in m["notes"])


def test_find_hotspots_ranks_churn_times_complexity(repo):
    r = tools.find_hotspots(REPO, top=5, since="12 months")
    top = r["hotspots"][0]
    assert top["file"] == "src/proj/core.py"
    assert top["churn"] == 2 and top["score"] == 1.0
    assert top["top_functions"][0] == {"name": "run", "line": 3, "complexity": 5}
    assert all(not h["file"].startswith("tests/") for h in r["hotspots"])
    assert "git log" in r["evidence_command"]


def test_find_hotspots_rejects_bad_since(repo):
    with pytest.raises(RepoFlowError, match="since"):
        tools.find_hotspots(REPO, since="; rm -rf /")


def test_get_architecture(repo):
    a = tools.get_architecture(REPO)
    core = {c["module"]: c["imported_by"] for c in a["core_modules"]}
    assert core["proj.util"] == 2 and core["proj.core"] >= 2
    assert ["proj.a", "proj.b"] in a["import_cycles"]
    assert any(leaf["module"] == "proj.util" for leaf in a["leaf_modules"])


def test_module_name_layouts(tmp_path):
    (tmp_path / "src/pkg/sub").mkdir(parents=True)
    (tmp_path / "src/pkg/__init__.py").touch()
    (tmp_path / "src/pkg/sub/__init__.py").touch()
    assert module_name("src/pkg/sub/mod.py", tmp_path) == "pkg.sub.mod"
    assert module_name("src/pkg/__init__.py", tmp_path) == "pkg"
    assert module_name("scripts/tool.py", tmp_path) == "tool"


def test_complexity_counts_branches_and_nesting():
    import ast

    src = (
        "class C:\n"
        "    def m(self, x):\n"
        "        try:\n            pass\n        except ValueError:\n            pass\n"
        "        return [i for i in x if i] or None\n"
        "    def inner(self):\n        def f():\n            if 1:\n                pass\n        return f\n"
    )
    got = {f.name: f.complexity for f in function_complexities(ast.parse(src))}
    assert got == {"C.m": 5, "C.inner": 1, "C.inner.f": 2}


def test_find_cycles_and_since():
    assert find_cycles({"a": {"b"}, "b": {"c"}, "c": {"a"}, "d": {"a"}}) == [["a", "b", "c"]]
    assert validate_since("6 weeks") == "6 weeks ago"
    assert validate_since("2024-01-31") == "2024-01-31"


def test_register_exposes_tools_and_resource():
    from mcp.server.mcpserver import MCPServer

    srv = MCPServer("t")
    tools.register(srv)
    import asyncio

    names = {t.name for t in asyncio.run(srv.list_tools())}
    assert {"analyze_repo", "find_hotspots", "get_architecture"} <= names


def test_graph_cache_sees_uncommitted_edits(repo):
    a = tools.get_architecture(REPO)
    assert tools.get_architecture(REPO) == a  # served from the in-memory cache
    (repo / "src/proj/b.py").write_text("x = 1\n", encoding="utf-8")  # breaks the a<->b cycle
    assert tools.get_architecture(REPO)["import_cycles"] == []
    (repo / "src/proj/core.py").write_text(
        "def run(x):\n    if x:\n        if x > 1:\n            return 1\n    return 0\n", encoding="utf-8"
    )
    top = tools.find_hotspots(REPO)["hotspots"][0]
    assert top["file"] == "src/proj/core.py" and top["complexity_total"] == 3


def test_walkers_agree_and_fast_head_matches_git(repo):
    from repoflow.understand.metrics import fast_head, is_shallow
    from repoflow.understand.walk import iter_entries, iter_files

    assert [e.path for e in iter_entries(repo)] == list(iter_files(repo))
    assert all(e.rel == e.path.relative_to(repo).as_posix() for e in iter_entries(repo))
    head = run_git(repo, "rev-parse", "HEAD")
    assert fast_head(repo) == head
    run_git(repo, "pack-refs", "--all")  # branch now only in packed-refs
    assert fast_head(repo) == head
    run_git(repo, "checkout", "-q", "--detach", "HEAD~1")
    assert fast_head(repo) == run_git(repo, "rev-parse", "HEAD") != head
    assert is_shallow(repo) is False
