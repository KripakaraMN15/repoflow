"""Approximate cyclomatic complexity (ast) and git churn (git log --numstat)."""

from __future__ import annotations

import ast
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from repoflow.core.proc import run
from repoflow.core.workspace import RepoFlowError, head_commit

_BRANCH_NODES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.IfExp,
    ast.ExceptHandler,
    ast.comprehension,
    ast.Assert,
    ast.match_case,
)
_FUNC_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)
_SINCE_RE = re.compile(r"^(\d+\s*(day|week|month|year)s?(\s+ago)?|\d{4}-\d{2}-\d{2})$", re.I)


@dataclass
class FunctionComplexity:
    name: str  # qualified, e.g. "Class.method"
    line: int
    complexity: int


def _branches(node: ast.AST) -> int:
    """Decision points inside `node`, not descending into nested functions/classes."""
    count = 0
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (*_FUNC_NODES, ast.ClassDef)):
            continue
        if isinstance(child, _BRANCH_NODES):
            count += 1
            if isinstance(child, ast.comprehension):
                count += len(child.ifs)
        elif isinstance(child, ast.BoolOp):
            count += len(child.values) - 1
        count += _branches(child)
    return count


def function_complexities(tree: ast.Module) -> list[FunctionComplexity]:
    """McCabe-style complexity (1 + decision points) for every function and method."""
    out: list[FunctionComplexity] = []

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _FUNC_NODES):
                qual = f"{prefix}{child.name}"
                out.append(FunctionComplexity(qual, child.lineno, 1 + _branches(child)))
                visit(child, f"{qual}.")
            elif isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.")
            else:
                visit(child, prefix)

    visit(tree, "")
    return out


def validate_since(since: str) -> str:
    since = since.strip()
    if not _SINCE_RE.match(since):
        raise RepoFlowError(
            f"since='{since}' is not understood. Use e.g. '12 months', '6 weeks' or '2024-01-31'."
        )
    if since[0:4].isdigit() and "-" in since:
        return since
    return since if since.lower().endswith("ago") else f"{since} ago"


@dataclass
class Churn:
    commits: Counter[str]  # file -> number of commits touching it
    lines_changed: Counter[str]  # file -> added + deleted lines
    command: str


def git_churn(root: Path, since: str) -> Churn:
    cmd = [
        "git",
        "log",
        f"--since={since}",
        "--no-renames",
        "--no-merges",
        "--numstat",
        "--format=%H",
        "--",
        "*.py",
    ]
    r = run(cmd, cwd=root, timeout_s=300)
    if not r.ok:
        raise RepoFlowError(f"git log failed in {root}: {r.combined(1000)}. Is this a git clone?")
    commits: Counter[str] = Counter()
    lines: Counter[str] = Counter()
    for line in r.stdout.splitlines():
        cols = line.split("\t")
        if len(cols) != 3:
            continue
        added, deleted, path = cols
        commits[path] += 1
        if added.isdigit() and deleted.isdigit():
            lines[path] += int(added) + int(deleted)
    return Churn(commits, lines, " ".join(cmd))


def is_shallow(root: Path) -> bool:
    git_dir = root / ".git"
    if git_dir.is_dir():  # a repo is shallow exactly when $GIT_DIR/shallow exists
        return (git_dir / "shallow").is_file()
    r = run(["git", "rev-parse", "--is-shallow-repository"], cwd=root)
    return r.stdout.strip() == "true"


_SHA40 = re.compile(r"^[0-9a-f]{40}$")


def fast_head(root: Path) -> str:
    """HEAD commit read straight from .git (no subprocess); falls back to `git rev-parse HEAD`
    for worktrees, reftable or anything unusual."""
    git_dir = root / ".git"
    try:
        if git_dir.is_dir():
            head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
            if _SHA40.match(head):
                return head
            if head.startswith("ref: refs/"):
                ref = head[5:]
                loose = git_dir.joinpath(*ref.split("/"))
                if loose.is_file():
                    sha = loose.read_text(encoding="utf-8").strip()
                    if _SHA40.match(sha):
                        return sha
                else:
                    packed = git_dir / "packed-refs"
                    if packed.is_file():
                        for row in packed.read_text(encoding="utf-8").splitlines():
                            sha, _, name = row.partition(" ")
                            if name == ref and _SHA40.match(sha):
                                return sha
    except OSError:
        pass
    return head_commit(root)
