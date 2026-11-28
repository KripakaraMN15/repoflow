#!/usr/bin/env python3
"""Fail if Pro code, Pro files or Pro words are in the RepoFlow Lite repo.

Stdlib only. Exit codes: 0 = clean, 1 = at least one hit, 2 = usage error.

Usage:
    python scripts/check_no_pro.py                # git ls-files + staged (tree walk if no git)
    python scripts/check_no_pro.py --staged       # only staged files, read from the git index
    python scripts/check_no_pro.py FILE [FILE...] # only these files
    python scripts/check_no_pro.py --root DIR     # scan another tree

Exceptions go in scripts/leak_allow.txt, one per line:
    <path glob> | <rule id or word> | <reason>
The rule lists below are rot13-encoded so this file does not trip itself and
does not publish Pro names in plain text.
"""

from __future__ import annotations

import argparse
import codecs
import fnmatch
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


def _d(s: str) -> str:
    return codecs.decode(s, "rot13")


# --- rules -------------------------------------------------------------------

# Forbidden import patterns (.py files only, case-sensitive).
IMPORT_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "I1",
        re.compile(_d(r"ercbsybj\.(ybpnyvmr|haqrefgnaqvat|tngr|pbagevohgr|qvfpybfher|erivrj|riny|shmm)\o")),
    ),
    ("I2", re.compile(_d("ercbsybj_ceb"))),
    ("I3", re.compile(_d(r"fnaqobk\.shmm|sebz \.shmm|_shmm_unearff"))),
    # "from repoflow import <pro>", "from repoflow.sandbox import <fuzz>", "from . import <fuzz>"
    (
        "I4",
        re.compile(
            _d(
                r"^\f*sebz\f+ercbsybj(\.fnaqobk)?\f+vzcbeg\f+.*\o(ybpnyvmr|haqrefgnaqvat|tngr|pbagevohgr|"
                r"qvfpybfher|erivrj|riny|shmm|_shmm_unearff)\o|^\f*sebz\f+\.\f+vzcbeg\f+.*\o(shmm|_shmm_unearff)\o"
            )
        ),
    ),
]

# Forbidden words (all text files, case-insensitive, whole-word).
_WORDS = _d(
    "ercbsybj-ceb|ercbsybj_ceb|bff-pbagevo-zpc-cevingr|ercbsybj-ncc|shmm_shapgvba|"
    "enax_fhfcvpvbhf_yvarf|trg_pbqr_pbagrkg|oynzr_yvar|ovfrpg_erterffvba|"
    "fgneg_haqrefgnaqvat_purpx|cebcbfr_dhrfgvbaf|trg_haqrefgnaqvat_fgnghf|"
    "trg_yrneare_cebsvyr|tngr_fgnghf|ercebqhpr_svaqvat|frnepu_vffhrf|trg_vffhr|"
    "trg_pbagevohgvat_thvqr|purpx_qhcyvpngrf|perngr_vffhr|frghc_sbex|perngr_oenapu|"
    "pbzzvg_naq_chfu|perngr_chyy_erdhrfg|trg_ce_fgnghf|trg_erivrj_pbzzragf|irevsl_svk|"
    "ohvyq_rivqrapr_ohaqyr|trarengr_qvfpybfher|ercebqhpr_ohaqyr|gevntr_vapbzvat|"
    "rkcynva_ce|ercebqhpr_ce_pynvz|fhttrfg_fvzcyvsvpngvba|qensg_erivrj|pbagevohgr_svk|"
    "haqrefgnaqvat tngr|nggrfgngvba|UZNP|rivqrapr ohaqyr|ercbsybj-ohaqyr/1|"
    "znvagnvare zbqr|TvgUho Ncc|Rq25519|ercbsybj nafjre|ercbsybj pbasvez|"
    "OhtfVaCl|FOSY|Bpuvnv|Gnenaghyn|RKNZ fpber|ZEE|Gbc-1|$12/zb|cre frng"
).split("|") + ["$" + "9"]  # split literal: rot13 does not hide digits

_EDGE = r"[A-Za-z0-9_]"


def _word_re(word: str) -> re.Pattern[str]:
    body = r"\s+".join(re.escape(p) for p in word.split(" "))
    return re.compile(rf"(?<!{_EDGE}){body}(?!{_EDGE})", re.IGNORECASE)


WORD_RULES: list[tuple[str, str, re.Pattern[str]]] = [
    (f"W{i + 1}", w, _word_re(w)) for i, w in enumerate(_WORDS)
]
# Old workflow run ids (wf_ + hex).
WORD_RULES.append(("W0", "wf_<run id>", re.compile(r"(?<![A-Za-z0-9_])wf_[0-9a-f]{6,}", re.IGNORECASE)))

_PRO_MODS = "localize|understanding|gate|contribute|disclosure|review|fuzz"
_PRO_TESTS = "contribute|disclosure|eval|gate|localize|understanding|fuzz|policy_attest"

# Forbidden paths (relative posix path, regex on the full path).
PATH_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("P1", re.compile(rf"^src/repoflow/({_PRO_MODS})(/|$)")),
    ("P2", re.compile(r"^src/repoflow/sandbox/_?fuzz(_harness)?\.py$")),
    ("P3", re.compile(r"(^|/)(eval|results)(/|$)")),
    (
        "P4",
        re.compile(
            rf"^tests/(test_({_PRO_TESTS})\.py|test_review_[^/]*\.py|test_guardrail_regressions_[^/]*\.py)$"
        ),
    ),
    (
        "P5",
        re.compile(
            r"(^|/)(__pycache__|\.pytest_cache|\.rfvenv|[^/]*\.egg-info)(/|$)|\.pyc$|(^|/)\.repoflow[^/]*|(^|/)\.env$"
        ),
    ),
    (
        "P6",
        re.compile(
            r"(^|/)(CLAUDE\.md|remaining-fix\.md|split-plan\.md|v04-github-action-design\.md|LICENSE-PRO)$|(^|/)keras-run(/|$)|-private"
        ),
    ),
]

SKIP_DIRS = {".git", ".venv", "venv", "node_modules"}
ALLOW_FILE = "scripts/leak_allow.txt"
MAX_BYTES = 2_000_000


@dataclass(frozen=True)
class Hit:
    path: str
    line: int
    rule: str
    what: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: [{self.rule}] {self.what}"


# --- allow-list ----------------------------------------------------------------


def load_allow(path: Path) -> list[tuple[str, str]]:
    """Return (path glob, rule id or word) pairs. Raise ValueError on bad lines."""
    if not path.is_file():
        return []
    out = []
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != 3 or not all(parts):
            raise ValueError(f"{path}:{n}: expected '<path glob> | <rule or word> | <reason>'")
        out.append((parts[0], parts[1]))
    return out


def is_allowed(hit: Hit, word: str, allow: list[tuple[str, str]]) -> bool:
    for glob, key in allow:
        if fnmatch.fnmatch(hit.path, glob) and (key == hit.rule or key.lower() == word.lower()):
            return True
    return False


# --- scanning ------------------------------------------------------------------


def scan_text(rel: str, text: str) -> list[tuple[Hit, str]]:
    """Return (hit, matched key) pairs for one file's text."""
    hits: list[tuple[Hit, str]] = []
    is_py = rel.endswith(".py")
    for n, line in enumerate(text.splitlines(), 1):
        if is_py:
            for rid, rx in IMPORT_RULES:
                m = rx.search(line)
                if m:
                    hits.append((Hit(rel, n, rid, f"Pro import: {m.group(0)}"), m.group(0)))
        for rid, word, rx in WORD_RULES:
            if rx.search(line):
                hits.append((Hit(rel, n, rid, f"Pro word: {word}"), word))
    return hits


def scan_path(rel: str) -> list[tuple[Hit, str]]:
    return [(Hit(rel, 0, rid, "forbidden path"), rel) for rid, rx in PATH_RULES if rx.search(rel)]


def _decode(data: bytes) -> str | None:
    if b"\0" in data[:8192]:
        return None  # binary
    return data.decode("utf-8", errors="replace")


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes] | None:
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _git_list(root: Path, *args: str) -> list[str] | None:
    r = _git(root, *args)
    if r is None or r.returncode != 0:
        return None
    return [p for p in r.stdout.decode("utf-8", "replace").split("\0") if p]


def walk_tree(root: Path) -> list[str]:
    """All files under root (posix, relative). Forbidden dirs are listed once, not entered."""
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir + "/"
        keep = []
        for d in sorted(dirnames):
            if d in SKIP_DIRS:
                continue
            rel = rel_dir + d
            if any(rx.search(rel) for _, rx in PATH_RULES):
                out.append(rel + "/")
            else:
                keep.append(d)
        dirnames[:] = keep
        out.extend(rel_dir + f for f in sorted(filenames))
    return out


def collect(root: Path, files: list[str], staged: bool) -> tuple[list[str], dict[str, bytes]]:
    """Return (relative paths to check, contents read from the index in staged mode)."""
    index_blobs: dict[str, bytes] = {}
    if files:
        rels = []
        for f in files:
            p = Path(f)
            p = p if p.is_absolute() else Path.cwd() / p
            try:
                rels.append(p.resolve().relative_to(root.resolve()).as_posix())
            except ValueError:
                rels.append(p.as_posix())
        return rels, index_blobs
    if staged:
        names = _git_list(root, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR")
        if names is None:
            raise RuntimeError("--staged needs a git repo")
        for n in names:
            r = _git(root, "show", f":{n}")
            if r is not None and r.returncode == 0:
                index_blobs[n] = r.stdout
        return names, index_blobs
    tracked = _git_list(root, "ls-files", "-z")
    if tracked is None:
        return walk_tree(root), index_blobs
    staged_names = _git_list(root, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR") or []
    return sorted(set(tracked) | set(staged_names)), index_blobs


def scan(
    root: Path,
    files: list[str] | None = None,
    staged: bool = False,
    allow: list[tuple[str, str]] | None = None,
) -> list[Hit]:
    rels, blobs = collect(root, files or [], staged)
    allow = allow or []
    found: list[tuple[Hit, str]] = []
    for rel in rels:
        found.extend(scan_path(rel))
        if rel.endswith("/"):
            continue
        if rel in blobs:
            data = blobs[rel]
        else:
            p = root / rel if not Path(rel).is_absolute() else Path(rel)
            if not p.is_file() or p.stat().st_size > MAX_BYTES:
                continue
            try:
                data = p.read_bytes()
            except OSError:
                continue
        text = _decode(data)
        if text is not None and rel != ALLOW_FILE:  # the allow-list may name words
            found.extend(scan_text(rel, text))
    return [h for h, key in found if not is_allowed(h, key, allow)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fail if Pro code or words are in RepoFlow Lite.")
    ap.add_argument("files", nargs="*", help="files to check (default: the whole repo)")
    ap.add_argument("--root", default=None, help="repo root (default: parent of scripts/)")
    ap.add_argument("--staged", action="store_true", help="check only staged files, read from the index")
    ap.add_argument("--allow", default=None, help=f"allow-list file (default: <root>/{ALLOW_FILE})")
    ap.add_argument("--quiet", action="store_true", help="print only the summary line")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    root = Path(args.root) if args.root else Path(__file__).resolve().parent.parent
    if not root.is_dir():
        print(f"check_no_pro: root not found: {root}", file=sys.stderr)
        return 2
    try:
        allow = load_allow(Path(args.allow) if args.allow else root / ALLOW_FILE)
        hits = scan(root, args.files, args.staged, allow)
    except (ValueError, RuntimeError) as e:
        print(f"check_no_pro: {e}", file=sys.stderr)
        return 2
    if not args.quiet:
        for h in hits:
            print(h)
    if hits:
        print(
            f"check_no_pro: {len(hits)} hit(s). Remove the Pro content or add a reasoned line to {ALLOW_FILE}.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
