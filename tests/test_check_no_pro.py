"""Tests for scripts/check_no_pro.py. Pro words are built with rot13 so this file is clean."""

from __future__ import annotations

import codecs
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_no_pro.py"
_spec = importlib.util.spec_from_file_location("check_no_pro", SCRIPT)
cnp = importlib.util.module_from_spec(_spec)
sys.modules["check_no_pro"] = cnp
_spec.loader.exec_module(cnp)


def r13(s: str) -> str:
    return codecs.decode(s, "rot13")


PRO_TOOL = r13("perngr_chyy_erdhrfg")  # a Pro tool name
PRO_CONCEPT = r13("haqrefgnaqvat tngr")  # a two-word Pro concept
PRO_IMPORT = r13("sebz ercbsybj.tngr vzcbeg yrqtre")
PRO_PKG = r13("ercbsybj_ceb")


def make(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def run(root: Path, *args: str) -> tuple[int, list[str]]:
    hits = cnp.scan(root, list(args) or None, allow=cnp.load_allow(root / cnp.ALLOW_FILE))
    return (1 if hits else 0), [str(h) for h in hits]


# --- hits -----------------------------------------------------------------------


def test_clean_tree_passes(tmp_path):
    make(
        tmp_path,
        {
            "src/repoflow/core/models.py": 'FindingSource = Literal["test", "fuzz"]\n',
            "README.md": "Contribute and review code. Use dry_run. Run guards.\n",
        },
    )
    assert run(tmp_path) == (0, [])


def test_pro_import_hit(tmp_path):
    make(tmp_path, {"src/repoflow/policy/tools.py": f"x = 1\n{PRO_IMPORT}\n"})
    code, hits = run(tmp_path)
    assert code == 1
    assert any(h.startswith("src/repoflow/policy/tools.py:2: [I1]") for h in hits)


@pytest.mark.parametrize(
    "line",
    [
        r13("sebz .shmm vzcbeg shmm"),
        r13("vzcbeg ercbsybj.fnaqobk.shmm"),
        f"import {PRO_PKG}",
        r13("sebz ercbsybj.fnaqobk vzcbeg qbpxre, shmm"),
        r13("sebz ercbsybj vzcbeg tngr"),
        r13("sebz . vzcbeg shmm"),
    ],
)
def test_other_import_patterns(tmp_path, line):
    make(tmp_path, {"src/repoflow/sandbox/tools.py": line + "\n"})
    assert run(tmp_path)[0] == 1


def test_lite_imports_ok(tmp_path):
    make(
        tmp_path,
        {
            "src/repoflow/sandbox/tools.py": "from repoflow.sandbox import docker\nfrom . import tools\n"
            "from repoflow.core.models import FindingSource\n"
        },
    )
    assert run(tmp_path) == (0, [])


def test_imports_only_checked_in_py(tmp_path):
    make(tmp_path, {"notes.txt": r13("sebz .shmm vzcbeg k\n")})
    assert run(tmp_path) == (0, [])


def test_word_hits_case_insensitive_and_multiword(tmp_path):
    make(tmp_path, {"README.md": f"use {PRO_TOOL.upper()}\nthe {PRO_CONCEPT.replace(' ', '  ')}\n"})
    code, hits = run(tmp_path)
    assert code == 1
    assert [h.split(":")[1] for h in hits] == ["1", "2"]


def test_word_boundaries(tmp_path):
    make(tmp_path, {"a.py": f"my_{PRO_TOOL}_helper = 1\n", "b.md": "top-10 list, $99 total\n"})
    assert run(tmp_path) == (0, [])


def test_run_id_hit(tmp_path):
    make(tmp_path, {"log.md": "resumed " + "wf" + "_85c2fa1e-411\n"})
    assert run(tmp_path)[0] == 1


@pytest.mark.parametrize(
    "rel",
    [
        "src/repoflow/gate/__init__.py",
        "src/repoflow/sandbox/fuzz.py",
        r13("fep/ercbsybj/fnaqobk/_shmm_unearff.cl"),
        "eval/run.py",
        "tests/test_gate.py",
        "tests/test_review_triage.py",
        "tests/test_guardrail_regressions_x.py",
        "CLAUDE.md",
        "split-plan.md",
        "LICENSE-PRO",
        ".env",
        "pkg.egg-info/PKG-INFO",
    ],
)
def test_forbidden_paths(tmp_path, rel):
    make(tmp_path, {rel: "\n"})
    code, hits = run(tmp_path)
    assert code == 1 and any("forbidden path" in h for h in hits)


def test_forbidden_dir_reported_once_not_entered(tmp_path):
    make(tmp_path, {"src/__pycache__/a.pyc": "x", "src/__pycache__/b.pyc": "y"})
    _, hits = run(tmp_path)
    assert hits == ["src/__pycache__/:0: [P5] forbidden path"]


def test_lite_paths_ok(tmp_path):
    make(
        tmp_path,
        {
            "src/repoflow/sandbox/docker.py": "\n",
            "tests/test_policy.py": "\n",
            "tests/test_sandbox.py": "\n",
            "src/repoflow/teach/cards.py": "\n",
        },
    )
    assert run(tmp_path) == (0, [])


def test_binary_files_skipped(tmp_path):
    (tmp_path / "img.png").write_bytes(b"\x89PNG\0\0" + PRO_TOOL.encode())
    assert run(tmp_path) == (0, [])


def test_explicit_file_list(tmp_path):
    make(tmp_path, {"a.md": PRO_TOOL, "b.md": "fine"})
    assert run(tmp_path, str(tmp_path / "b.md")) == (0, [])
    assert run(tmp_path, str(tmp_path / "a.md"))[0] == 1


def test_scanner_and_draft_are_clean():
    root = SCRIPT.parent.parent
    hits = cnp.scan(
        root,
        [
            str(p)
            for p in root.rglob("*")
            if p.is_file() and not any(x in p.parts for x in ("__pycache__", ".pytest_cache"))
        ],
        allow=cnp.load_allow(root / cnp.ALLOW_FILE),
    )
    assert hits == []


# --- allow-list -----------------------------------------------------------------


def test_allow_by_rule_id(tmp_path):
    make(tmp_path, {"docs/x.md": PRO_TOOL})
    rule = run(tmp_path)[1][0].split("[")[1].split("]")[0]
    make(tmp_path, {"scripts/leak_allow.txt": f"# ok\ndocs/*.md | {rule} | quoting upstream\n"})
    assert run(tmp_path) == (0, [])


def test_allow_by_word_is_path_scoped(tmp_path):
    make(
        tmp_path,
        {
            "docs/x.md": PRO_TOOL,
            "src/y.py": PRO_TOOL,
            "scripts/leak_allow.txt": f"docs/* | {PRO_TOOL.upper()} | reason\n",
        },
    )
    code, hits = run(tmp_path)
    assert code == 1 and len(hits) == 1 and hits[0].startswith("src/y.py")


def test_bad_allow_line_is_usage_error(tmp_path):
    make(tmp_path, {"scripts/leak_allow.txt": "docs/* | W1\n"})
    with pytest.raises(ValueError):
        cnp.load_allow(tmp_path / cnp.ALLOW_FILE)


# --- CLI exit codes ---------------------------------------------------------------


def cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True, cwd=cwd)


def test_cli_exit_0_clean(tmp_path):
    make(tmp_path, {"a.md": "hello"})
    r = cli("--root", str(tmp_path))
    assert r.returncode == 0 and r.stdout == ""


def test_cli_exit_1_prints_file_line(tmp_path):
    make(tmp_path, {"a.md": f"x\n{PRO_TOOL}\n"})
    r = cli("--root", str(tmp_path))
    assert r.returncode == 1
    assert r.stdout.startswith("a.md:2: [W")
    assert "1 hit(s)" in r.stderr


def test_cli_exit_2_bad_root_and_bad_allow(tmp_path):
    assert cli("--root", str(tmp_path / "nope")).returncode == 2
    make(tmp_path, {"scripts/leak_allow.txt": "only-one-field\n"})
    assert cli("--root", str(tmp_path)).returncode == 2
    assert cli("--bogus-flag").returncode == 2


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_cli_staged_reads_index(tmp_path):
    def g(*a):
        return subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True)

    g("init", "-q")
    make(tmp_path, {"a.md": PRO_TOOL + "\n", "b.md": "fine\n"})
    g("add", "a.md")
    (tmp_path / "a.md").write_text("cleaned in worktree but not staged\n")
    assert cli("--root", str(tmp_path), "--staged").returncode == 1  # index still has the word
    g("add", "a.md")
    assert cli("--root", str(tmp_path), "--staged").returncode == 0
    make(tmp_path, {"c.md": PRO_TOOL})  # untracked: ignored in git mode
    assert cli("--root", str(tmp_path)).returncode == 0
