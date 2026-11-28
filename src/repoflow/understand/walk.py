"""Walk a repo's files while skipping VCS, virtualenvs, caches and build output."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

SKIP_DIRS = {
    ".git",
    ".rfvenv",
    "venv",
    ".venv",
    "env",
    "node_modules",
    "build",
    "dist",
    "__pycache__",
    ".tox",
    ".nox",
    ".eggs",
    "site-packages",
    "htmlcov",
}

TEST_DIR_NAMES = {"tests", "test", "testing"}


class FileEntry(NamedTuple):
    path: Path  # absolute (root-joined) path
    rel: str  # repo-relative, forward slashes
    size: int
    mtime_ns: int


def _skip_dir(path: Path) -> bool:
    name = path.name
    return (
        name in SKIP_DIRS
        or name.startswith(".")
        or name.endswith(".egg-info")
        or (path / "pyvenv.cfg").exists()
    )


def _skip_name(name: str) -> bool:
    return name in SKIP_DIRS or name.startswith(".") or name.endswith(".egg-info")


def iter_entries(root: Path) -> Iterator[FileEntry]:
    """Like iter_files, but with repo-relative path, size and mtime from one scandir pass.

    On Windows the stat data comes with the directory listing, so no file is opened.
    Order matches iter_files: a directory's files (sorted), then its subdirectories (sorted).
    """
    stack: list[tuple[str, str]] = [(str(root), "")]
    while stack:
        dirpath, prefix = stack.pop()
        try:
            with os.scandir(dirpath) as it:
                entries = list(it)
        except OSError:
            continue
        files, dirs = [], []
        for e in entries:
            try:
                is_dir = e.is_dir()
            except OSError:
                is_dir = False
            if is_dir:
                # Same as os.walk(followlinks=False): list but never descend into links.
                if not _skip_name(e.name) and not e.is_symlink():
                    dirs.append(e)
            else:
                files.append(e)
        for e in sorted(files, key=lambda x: x.name):
            try:
                st = e.stat()
            except OSError:
                continue
            yield FileEntry(Path(e.path), prefix + e.name, st.st_size, st.st_mtime_ns)
        keep = [
            d
            for d in sorted(dirs, key=lambda x: x.name)
            if not os.path.exists(os.path.join(d.path, "pyvenv.cfg"))
        ]
        stack.extend((d.path, f"{prefix}{d.name}/") for d in reversed(keep))


def iter_files(root: Path) -> Iterator[Path]:
    """Yield every non-skipped file under root (absolute paths)."""
    for dirpath, dirnames, filenames in os.walk(root):
        base = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if not _skip_dir(base / d))
        for f in sorted(filenames):
            yield base / f


def is_test_path(rel_path: str) -> bool:
    """True for test files: under a tests/ dir, test_*.py, *_test.py or conftest.py."""
    parts = rel_path.split("/")
    name = parts[-1]
    return (
        any(p in TEST_DIR_NAMES for p in parts[:-1])
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
    )


def line_count(data: bytes) -> int:
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


def count_lines(path: Path) -> int:
    return line_count(path.read_bytes())
