"""Static facts about a repo: languages, packages, entry points, test setup, README."""

from __future__ import annotations

import ast
import configparser
import re
import tomllib
from collections import Counter
from pathlib import Path

from repoflow.core.workspace import rel as _resolved_rel

from .walk import count_lines, is_test_path

LANGUAGES = {
    ".py": "Python",
    ".pyi": "Python",
    ".pyx": "Cython",
    ".pxd": "Cython",
    ".c": "C",
    ".h": "C",
    ".cpp": "C++",
    ".cc": "C++",
    ".hpp": "C++",
    ".rs": "Rust",
    ".js": "JavaScript",
    ".ts": "TypeScript",
    ".md": "Markdown",
    ".rst": "reStructuredText",
    ".toml": "TOML",
    ".cfg": "INI",
    ".ini": "INI",
    ".yml": "YAML",
    ".yaml": "YAML",
    ".json": "JSON",
    ".sh": "Shell",
    ".html": "HTML",
    ".css": "CSS",
}
_NATIVE = {"C", "C++", "Cython", "Rust"}
_ENTRY_RE = re.compile(r"^\s*[\w.-]+\s*=\s*[\w.]+(:[\w.]+)?\s*$")
_BADGE_RE = re.compile(r"^\s*(\[!\[|!\[|\.\. image::|\.\. \|)|^\s*:(target|alt):")
README_LINES = 40
README_CHARS = 1500


def rel(path: Path, root: Path) -> str:
    """Repo-relative, forward slashes. Paths from the walkers are already under `root`, so
    skip the two (slow on Windows) resolve() calls unless that fails."""
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return _resolved_rel(path, root)


def load_pyproject(root: Path) -> dict:
    p = root / "pyproject.toml"
    if not p.exists():
        return {}
    try:
        return tomllib.loads(p.read_text(encoding="utf-8", errors="replace"))
    except tomllib.TOMLDecodeError:
        return {}


def _load_ini(path: Path) -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read_string(path.read_text(encoding="utf-8", errors="replace"))
    except (configparser.Error, FileNotFoundError):
        pass
    return cp


def language_lines(files: list[Path], known: dict[Path, int] | None = None) -> dict[str, int]:
    """Lines per language. `known` maps paths to line counts already computed (skips a re-read)."""
    counts: Counter[str] = Counter()
    known = known or {}
    for f in files:
        lang = LANGUAGES.get(f.suffix.lower())
        if lang:
            n = known.get(f)
            counts[lang] += count_lines(f) if n is None else n
    return dict(counts.most_common())


def top_level_packages(files: list[Path], root: Path) -> list[str]:
    """Dirs with __init__.py whose parent is not a package, e.g. 'flask (src/flask)'."""
    out = []
    for f in files:
        if f.name != "__init__.py":
            continue
        pkg = f.parent
        if pkg == root or (pkg.parent / "__init__.py").exists():
            continue
        rp = rel(pkg, root)
        if not is_test_path(rp + "/x.py"):
            out.append(pkg.name if rp == pkg.name else f"{pkg.name} ({rp})")
    return sorted(out)


def _setup_py_entries(root: Path) -> list[str]:
    p = root / "setup.py"
    if not p.exists():
        return []
    try:
        tree = ast.parse(p.read_bytes())
    except (SyntaxError, ValueError):
        return []
    return [
        n.value.strip()
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and _ENTRY_RE.match(n.value)
    ]


def entry_points(files: list[Path], root: Path, pyproject: dict) -> list[str]:
    out: list[str] = []
    project = pyproject.get("project", {})
    for table in ("scripts", "gui-scripts"):
        out += [f"{k} = {v}" for k, v in project.get(table, {}).items()]
    poetry = pyproject.get("tool", {}).get("poetry", {}).get("scripts", {})
    out += [f"{k} = {v}" for k, v in poetry.items() if isinstance(v, str)]
    cfg = _load_ini(root / "setup.cfg")
    if cfg.has_option("options.entry_points", "console_scripts"):
        raw = cfg.get("options.entry_points", "console_scripts")
        out += [ln.strip() for ln in raw.splitlines() if ln.strip()]
    out += _setup_py_entries(root)
    for f in files:
        rp = rel(f, root)
        if f.name == "__main__.py" and not is_test_path(rp):
            pkg = rel(f.parent, root).removeprefix("src/").replace("/", ".")
            out.append(f"python -m {pkg}  ({rp})")
    return list(dict.fromkeys(out))


def _mentions_pytest(root: Path, pyproject: dict) -> bool:
    if (root / "pytest.ini").exists() or (root / "conftest.py").exists():
        return True
    if "pytest" in pyproject.get("tool", {}):
        return True
    if _load_ini(root / "setup.cfg").has_section("tool:pytest"):
        return True
    if _load_ini(root / "tox.ini").has_section("pytest"):
        return True
    for name in (
        "pyproject.toml",
        "requirements-dev.txt",
        "requirements-test.txt",
        "test-requirements.txt",
        "dev-requirements.txt",
        "setup.py",
        "setup.cfg",
    ):
        p = root / name
        if p.exists() and "pytest" in p.read_text(encoding="utf-8", errors="replace"):
            return True
    return False


def _uses_unittest(test_files: list[Path]) -> bool:
    for f in test_files[:50]:
        text = f.read_text(encoding="utf-8", errors="replace")
        if "import unittest" in text or "from unittest" in text:
            return True
    return False


def detect_tests(files: list[Path], root: Path, pyproject: dict) -> tuple[str | None, str | None, list[str]]:
    """Return (framework, suggested command, notes)."""
    test_files = [
        f for f in files if f.suffix == ".py" and is_test_path(rel(f, root)) and f.name != "conftest.py"
    ]
    notes: list[str] = []
    if (root / "tox.ini").exists():
        notes.append("tox.ini present: CI likely runs `tox`; RepoFlow runs the test command directly.")
    if (root / "noxfile.py").exists():
        notes.append("noxfile.py present: CI likely runs `nox`; RepoFlow runs the test command directly.")
    if not test_files:
        notes.append("No tests found: bug discovery must rely on static analysis and fuzzing.")
        return None, None, notes
    if _mentions_pytest(root, pyproject):
        return "pytest", "python -m pytest -q", notes
    if _uses_unittest(test_files):
        start = "tests" if (root / "tests").is_dir() else "."
        return "unittest", f"python -m unittest discover -s {start}", notes
    return (
        "pytest",
        "python -m pytest -q",
        notes + ["Test framework unclear; pytest also runs plain test functions."],
    )


def readme_excerpt(root: Path) -> str:
    """First ~40 meaningful README lines, without badges or blank runs."""
    for name in ("README.md", "README.rst", "README.txt", "README"):
        p = root / name
        if p.exists():
            break
    else:
        return ""
    kept: list[str] = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        if _BADGE_RE.match(line) or line.lstrip().startswith("<"):
            continue
        if not line.strip() and (not kept or not kept[-1].strip()):
            continue
        kept.append(line.rstrip())
        if len(kept) >= README_LINES:
            break
    text = "\n".join(kept).strip()
    return text if len(text) <= README_CHARS else text[:README_CHARS] + " ..."


def native_code_note(languages: dict[str, int], root: Path) -> str | None:
    native = sorted(_NATIVE & languages.keys())
    setup = root / "setup.py"
    ext = setup.exists() and "Extension(" in setup.read_text(encoding="utf-8", errors="replace")
    if native or ext:
        what = ", ".join(native) or "setup.py Extension()"
        return f"Uses C extensions / native code ({what}): a build toolchain may be needed to install."
    return None
