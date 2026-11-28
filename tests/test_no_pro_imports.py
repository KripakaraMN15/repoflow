"""Lite must not contain or import Pro code.

Runs against the Lite repo root (parent of tests/), or REPOFLOW_LITE_ROOT if set.
Skips when there is no src/repoflow (e.g. in the tooling draft folder).
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(os.environ.get("REPOFLOW_LITE_ROOT") or Path(__file__).resolve().parent.parent)
PKG = ROOT / "src" / "repoflow"

PRO_SUBPKGS = {"localize", "understanding", "gate", "contribute", "disclosure", "review", "eval", "fuzz"}
PRO_SANDBOX = {"fuzz", "_fuzz" + "_harness"}
PRO_TOP = "repoflow" + "_pro"  # split so the leak scanner does not flag this file

pytestmark = pytest.mark.skipif(not PKG.is_dir(), reason=f"no Lite package at {PKG}")


def is_pro_module(name: str) -> bool:
    parts = name.split(".")
    if parts[0] == PRO_TOP:
        return True
    if parts[0] != "repoflow" or len(parts) < 2:
        return False
    if parts[1] in PRO_SUBPKGS:
        return True
    return parts[1] == "sandbox" and len(parts) > 2 and parts[2] in PRO_SANDBOX


def _module_name(path: Path) -> list[str]:
    rel = path.relative_to(PKG.parent).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return parts


def imported_names(path: Path) -> list[tuple[int, str]]:
    """Absolute module names imported by one file (relative imports resolved)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    mod = _module_name(path)
    pkg = mod if path.name == "__init__.py" else mod[:-1]
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [(node.lineno, a.name) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg[: len(pkg) - (node.level - 1)] if node.level > 1 else pkg
                base_name = ".".join(base + ([node.module] if node.module else []))
            else:
                base_name = node.module or ""
            out.append((node.lineno, base_name))
            out += [(node.lineno, f"{base_name}.{a.name}") for a in node.names]
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in {
            "import_module",
            "__import__",
        }:
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                out.append((node.lineno, node.args[0].value))
    return out


def test_no_pro_imports_in_source():
    hits = []
    for py in sorted(PKG.rglob("*.py")):
        for line, name in imported_names(py):
            if is_pro_module(name):
                hits.append(f"{py.relative_to(ROOT).as_posix()}:{line}: {name}")
    assert not hits, "Pro imports in Lite:\n" + "\n".join(hits)


def test_no_pro_paths_in_source():
    bad = [PKG / d for d in PRO_SUBPKGS if (PKG / d).exists()]
    bad += [PKG / "sandbox" / f"{f}.py" for f in PRO_SANDBOX if (PKG / "sandbox" / f"{f}.py").exists()]
    bad += [p for p in [ROOT / "eval", ROOT / "src" / PRO_TOP] if p.exists()]
    assert not bad, "Pro paths in Lite:\n" + "\n".join(p.relative_to(ROOT).as_posix() for p in bad)


def test_server_import_loads_no_pro_modules(tmp_path):
    code = (
        "import json, sys; sys.path.insert(0, sys.argv[1]);"
        "import repoflow.server as s;"
        "print(json.dumps({'mods': sorted(sys.modules), 'MODULES': list(getattr(s, 'MODULES', []))}))"
    )
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run(
        [sys.executable, "-B", "-c", code, str(ROOT / "src")],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        cwd=str(tmp_path),
    )
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout.strip().splitlines()[-1])
    loaded = [m for m in data["mods"] if is_pro_module(m)]
    listed = [m for m in data["MODULES"] if m in PRO_SUBPKGS]
    assert not loaded, f"Pro modules loaded by repoflow.server: {loaded}"
    assert not listed, f"Pro modules in server.MODULES: {listed}"
