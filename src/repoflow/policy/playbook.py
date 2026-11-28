"""Layer 0 contribution playbook: read a repo's contribution rules before touching anything.

Everything is read from the local clone at the repo's DEFAULT branch (via `git show <ref>:<path>`),
not from the working tree. A contributor branch (or an agent) editing CONTRIBUTING.md / AI_POLICY.md
therefore cannot change the policy RepoFlow enforces. The GitHub API is only used for activity
stats, best effort.
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
import tomllib
from datetime import UTC, datetime
from pathlib import Path

from repoflow.core import github as gh
from repoflow.core.proc import run
from repoflow.core.store import FindingStore
from repoflow.core.workspace import RepoFlowError, ensure_cloned, parse_repo

SCHEMA = "repoflow-playbook/1"
MAX_FILE_BYTES = 200_000
QUOTE_CHARS = 220
CACHE_NAME = "playbook.json"

# ---------------------------------------------------------------- reading the default branch


def _git(root: Path, *args: str):
    return run(["git", *args], cwd=root, timeout_s=60)


def base_ref(root: Path) -> tuple[str, str]:
    """(ref to read policy from, default branch name). Prefers upstream/<default>, then
    origin/<default>, then a local main/master. Falls back to HEAD."""
    for remote in ("upstream", "origin"):
        r = _git(root, "symbolic-ref", "--quiet", f"refs/remotes/{remote}/HEAD")
        if r.ok and r.stdout.strip():
            ref = r.stdout.strip().removeprefix("refs/remotes/")
            return ref, ref.split("/", 1)[1]
        for name in ("main", "master"):
            if _git(root, "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/{name}").ok:
                return f"{remote}/{name}", name
    for name in ("main", "master"):
        if _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}").ok:
            return name, name
    cur = _git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    return "HEAD", cur if cur and cur != "HEAD" else "main"


class _Tree:
    """Read-only view of the repo at the default-branch ref."""

    def __init__(self, root: Path):
        self.root = root
        self.ref, self.default_branch = base_ref(root)
        r = _git(root, "rev-parse", self.ref)
        if not r.ok:
            raise RepoFlowError(
                f"Could not resolve {self.ref} in {root}. Run `git fetch` in the clone and retry."
            )
        self.commit = r.stdout.strip()
        ls = _git(root, "ls-tree", "-r", "--name-only", self.commit)
        self.files = [f for f in ls.stdout.splitlines() if f] if ls.ok else []
        self._lower = {f.lower(): f for f in self.files}
        self._cache: dict[str, str | None] = {}

    def exists(self, path: str) -> str | None:
        """Case-insensitive lookup; returns the real path."""
        return self._lower.get(path.lower())

    def read(self, path: str | None) -> str | None:
        if not path:
            return None
        if path not in self._cache:
            r = _git(self.root, "show", f"{self.commit}:{path}")
            self._cache[path] = r.stdout[:MAX_FILE_BYTES] if r.ok else None
        return self._cache[path]

    def first(self, *candidates: str) -> str | None:
        for c in candidates:
            if p := self.exists(c):
                return p
        return None

    def glob(self, pattern: str) -> list[str]:
        rx = re.compile(pattern, re.I)
        return [f for f in self.files if rx.search(f)]


# ---------------------------------------------------------------- text helpers


def _quote(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= QUOTE_CHARS else text[: QUOTE_CHARS - 3] + "..."


def _item(value, source: str | None, quote: str = "") -> dict:
    return {"value": value, "source": source, "quote": _quote(quote) if quote else ""}


def sentences(text: str) -> list[str]:
    """Paragraph/list-item/sentence split of markdown-ish text. HTML comment markers are dropped
    but their text is kept (PR templates hide instructions in comments)."""
    text = text.replace("<!--", " ").replace("-->", " ")
    out: list[str] = []
    for block in re.split(r"\n\s*\n|\n(?=\s*(?:[-*+]|\d+\.)\s)|\n(?=#)", text):
        block = re.sub(r"\s+", " ", block).strip(" -*+#>")
        if not block:
            continue
        out.extend(s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"'(`*])", block) if s.strip())
    return out


def _search(docs: list[tuple[str, str]], pattern: str, limit: int = 3) -> list[dict]:
    rx = re.compile(pattern, re.I)
    hits: list[dict] = []
    for src, text in docs:
        for s in sentences(text):
            if rx.search(s):
                hits.append({"source": src, "text": _quote(s)})
                if len(hits) >= limit:
                    return hits
    return hits


# ---------------------------------------------------------------- file discovery

_CONTRIB = (
    "CONTRIBUTING.md",
    "CONTRIBUTING.rst",
    "CONTRIBUTING.txt",
    "CONTRIBUTING",
    ".github/CONTRIBUTING.md",
    ".github/CONTRIBUTING.rst",
    "docs/CONTRIBUTING.md",
    "docs/contributing.md",
    "docs/contributing.rst",
    "docs/development/contributing.md",
    "docs/contributing/index.md",
    "docs/source/contributing.rst",
    "docs/source/contributing.md",
)
_PREFIXES = ("", ".github/", "docs/")


def _variants(*names: str) -> list[str]:
    return [p + n for p in _PREFIXES for n in names]


def _contrib_paths(t: _Tree) -> list[str]:
    seen = [p for c in _CONTRIB if (p := t.exists(c))]
    seen += [f for f in t.glob(r"^(?:docs/)?(?:[^/]+/)?contributing[^/]*\.(?:md|rst|txt)$") if f not in seen]
    return seen[:4]


def _policy_docs(t: _Tree, contrib: list[str]) -> list[tuple[str, str]]:
    """Documents whose every sentence may state contribution policy."""
    paths = list(contrib)
    paths += t.glob(
        r"(?:^|/)(?:ai|llm|genai|ai[_-]policy|ai[_-]usage|ai[_-]contributions?)[^/]*\.(?:md|rst|txt)$"
    )
    paths += [f for f in t.glob(r"^\.github/[^/]+\.(?:md|rst|txt)$")]
    paths += t.glob(r"^\.github/(?:pull_request_template|PULL_REQUEST_TEMPLATE)/[^/]+\.md$")
    paths += t.glob(r"^\.github/ISSUE_TEMPLATE/[^/]+\.(?:md|ya?ml)$")
    out, seen = [], set()
    for p in paths:
        if p in seen:
            continue
        seen.add(p)
        if (txt := t.read(p)) is not None:
            out.append((p, txt))
    return out[:20]


def _context_docs(t: _Tree) -> list[tuple[str, str]]:
    """README / CODE_OF_CONDUCT: only sentences about contributing count."""
    out = []
    for p in (
        t.first("README.md", "README.rst", "README.txt", "README"),
        t.first(*_variants("CODE_OF_CONDUCT.md", "CODE_OF_CONDUCT.rst")),
    ):
        if p and (txt := t.read(p)) is not None:
            out.append((p, txt))
    return out


_CONTRIB_CTX = r"contribut|pull request|\bPRs?\b|patch|submi|\bissues?\b|merge"

# ---------------------------------------------------------------- AI policy

_AI_CS = r"\bAI\b|\bA\.I\."  # case-sensitive: lowercase "ai" is too ambiguous
_AI = (
    r"\bLLMs?\b|large language model|ChatGPT|\bGPT[- ]?\d|Copilot|\bClaude\b|\bGemini\b"
    r"|generative|(?:machine|auto|AI|LLM|computer)[- ]generated|generated (?:by|with|using) (?:an? )?(?:AI|LLM|tool|model)"
    r"|AI[- ](?:assisted|generated|tools?)|\bcoding (?:agents?|assistants?)\b"
)
_BAN = (
    r"\b(?:do not|don't|must not|may not|should not|cannot|can't|never|please don't|please do not)\s+"
    r"(?:submit|use|send|open|contribute|accept|post|file|create)"
    r"|\bnot (?:be )?(?:accepted|allowed|permitted|welcome|tolerated|acceptable)"
    r"|\bwill (?:be )?(?:closed|rejected|banned|blocked)|\bprohibit\w*|\bforbid\w*|\bbann?(?:ed|s)?\b"
    r"|\breject\w*|\bno (?:AI|LLM)\b|zero[- ]tolerance|\brefuse\w*|\bdisallow\w*"
)
_COND = (
    r"without (?:clear |proper |explicit )?(?:disclos|mention|stat|declar|label)|undisclosed|not disclosed"
    r"|unless (?:you |it is |it's |clearly |explicitly )*(?:disclos|mention|stat|declar|label)|fail\w* to disclose"
)
_DISCLOSE = (
    r"disclos\w*|\b(?:must|should|please) (?:clearly )?(?:mention|state|indicate|note|declare|label|say)"
    r"|\b(?:mention|state|indicate|declare|note) (?:that|whether|if|which|how)|transparen\w*"
)
_ALLOW = (
    r"\bwelcome|\b(?:you )?(?:may|can|are free to|feel free to) use|\bis (?:fine|ok|okay|allowed|acceptable)"
    r"|\bare (?:fine|ok|okay|allowed|acceptable)|\bpermitted|\bencourage"
)
_RANK = {"banned": 3, "disclosure_required": 2, "allowed": 1, "neutral": 0}


def _classify_sentence(s: str) -> str:
    if re.search(_BAN, s, re.I):
        return "disclosure_required" if re.search(_COND, s, re.I) else "banned"
    if re.search(_DISCLOSE, s, re.I):
        return "disclosure_required"
    if re.search(_ALLOW, s, re.I):
        return "allowed"
    return "neutral"


def classify_ai_policy(policy_docs: list[tuple[str, str]], context_docs: list[tuple[str, str]]) -> dict:
    """Pure classifier. Conservative: any banning language near an AI keyword => banned."""
    hits: list[tuple[str, str, str]] = []
    for docs, need_ctx in ((policy_docs, False), (context_docs, True)):
        for src, text in docs:
            for s in sentences(text):
                if not (re.search(_AI_CS, s) or re.search(_AI, s, re.I)):
                    continue
                if need_ctx and not re.search(_CONTRIB_CTX, s, re.I):
                    continue
                hits.append((_classify_sentence(s), src, s))
    top = max((h[0] for h in hits), key=_RANK.__getitem__, default="neutral")
    status = "unknown" if top == "neutral" else top
    hits.sort(key=lambda h: -_RANK[h[0]])
    quotes = [{"source": src, "text": _quote(s), "reads_as": cls} for cls, src, s in hits[:6]]
    advice = {
        "banned": "This repo does not accept AI-assisted contributions. Do not open a PR with RepoFlow; "
        "you may still learn from the code, or report the bug in your own words if the policy allows.",
        "disclosure_required": "AI use must be disclosed. RepoFlow adds an AI disclosure section to every issue/PR.",
        "allowed": "AI assistance is allowed; RepoFlow still adds its AI disclosure.",
        "unknown": "No AI policy found. Disclose AI use anyway (RepoFlow does) and keep the human in charge.",
    }[status]
    return {"status": status, "quotes": quotes, "advice": advice}


# ---------------------------------------------------------------- individual playbook sections

_SECURITY_RULE = (
    "Security bugs must be reported PRIVATELY using the process in the security policy "
    "(or GitHub private vulnerability reporting). Never open a public issue or PR for one."
)


def _security(t: _Tree) -> dict:
    p = t.first(*_variants("SECURITY.md", "SECURITY.rst", "SECURITY.txt", "SECURITY"))
    contact = ""
    if p and (txt := t.read(p)):
        m = re.search(
            r"[\w.+-]+@[\w-]+\.[\w.-]+|https?://\S*(?:security|advisor|huntr|tidelift)\S*", txt, re.I
        )
        contact = m.group(0).rstrip(").,>") if m else ""
        quote = next((s for s in sentences(txt) if re.search(r"report|disclos|vulnerab", s, re.I)), "")
    else:
        quote = ""
    return {
        "path": p,
        "rule": _SECURITY_RULE,
        "contact": contact or None,
        "quote": _quote(quote) if quote else "",
    }


def _templates(t: _Tree) -> tuple[list[dict], list[dict], dict]:
    pr_paths = [
        p
        for p in t.files
        if re.search(
            r"^(?:\.github/|docs/)?(?:pull_request_template\.md|PULL_REQUEST_TEMPLATE/[^/]+\.md)$", p, re.I
        )
    ]
    prs = []
    for p in pr_paths[:4]:
        txt = t.read(p) or ""
        prs.append(
            {
                "path": p,
                "sections": template_sections(txt),
                "checkboxes": [_quote(c) for c in re.findall(r"^\s*[-*] \[[ xX]\]\s*(.+)$", txt, re.M)][:12],
            }
        )
    issues = []
    for p in t.glob(r"^\.github/ISSUE_TEMPLATE/[^/]+\.(?:md|ya?ml)$")[:10]:
        txt = t.read(p) or ""
        if p.lower().endswith("config.yml") or p.lower().endswith("config.yaml"):
            continue
        name = re.search(r"^name:\s*['\"]?(.+?)['\"]?\s*$", txt, re.M)
        issues.append(
            {
                "path": p,
                "name": name.group(1) if name else p.rsplit("/", 1)[-1],
                "required_fields": _yaml_required_fields(txt) if p.lower().endswith(("yml", "yaml")) else [],
                "sections": template_sections(txt) if p.lower().endswith(".md") else [],
            }
        )
    cfg_path = t.first(".github/ISSUE_TEMPLATE/config.yml", ".github/ISSUE_TEMPLATE/config.yaml")
    cfg = {"path": cfg_path, "blank_issues_enabled": True}
    if cfg_path and (txt := t.read(cfg_path)):
        cfg["blank_issues_enabled"] = not re.search(r"^blank_issues_enabled:\s*false", txt, re.M | re.I)
        cfg["contact_links"] = re.findall(r"url:\s*(\S+)", txt)[:5]
    return prs, issues, cfg


def template_sections(text: str) -> list[str]:
    """Markdown headings in a template (the sections a PR/issue body must keep)."""
    body = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S)
    return [h.strip().strip("*: ") for h in re.findall(r"^#{1,4}\s+(.+?)\s*#*\s*$", body, re.M)][:15]


def _yaml_required_fields(text: str) -> list[str]:
    """Labels of GitHub issue-form fields with `required: true` (tiny line parser, no PyYAML)."""
    out, label = [], None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("- type:"):
            label = None
        m = re.match(r"(?:-\s+)?(?:label|id):\s*['\"]?(.+?)['\"]?\s*$", s)
        if m and (label is None or s.startswith("label")):
            label = m.group(1)
        if re.match(r"required:\s*true", s) and label and label not in out:
            out.append(label)
    return out[:15]


def _governance(t: _Tree) -> list[dict]:
    out = []
    for kind, names in (
        ("governance", ("GOVERNANCE.md", "GOVERNANCE.rst")),
        ("maintainers", ("MAINTAINERS.md", "MAINTAINERS", "MAINTAINERS.txt", "OWNERS")),
        ("codeowners", ("CODEOWNERS",)),
    ):
        p = t.first(*_variants(*names))
        if not p:
            continue
        txt = t.read(p) or ""
        entry = {"kind": kind, "path": p}
        if kind == "codeowners":
            rules = [ln for ln in txt.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
            entry["rules"] = len(rules)
            entry["sample"] = [_quote(r) for r in rules[:5]]
        out.append(entry)
    return out


def _cla(t: _Tree, docs) -> dict:
    files = [
        p
        for p in (
            t.first(
                ".clabot",
                ".github/cla.yml",
                ".github/cla.yaml",
                "cla.json",
                ".cla.json",
                "CLA.md",
                ".github/CLA.md",
                "docs/CLA.md",
            ),
        )
        if p
    ]
    files += t.glob(r"^\.github/workflows/[^/]*cla[^/]*\.ya?ml$")
    mentions = _search(docs, r"\bCLA\b|Contributor License Agreement|cla-assistant|\bEasyCLA\b")
    return {"required": bool(files or mentions), "files": files[:3], "evidence": mentions}


def _dco(t: _Tree, docs) -> dict:
    files = [p for p in (t.first("DCO", "DCO.md", "DCO.txt", ".github/dco.yml", ".github/dco.yaml"),) if p]
    mentions = _search(
        docs,
        r"Signed-off-by|\bDCO\b|Developer Certificate of Origin|git commit (?:-s|--signoff)\b|sign[- ]off your commits",
    )
    return {
        "required": bool(files or mentions),
        "files": files,
        "evidence": mentions,
        "how": "git commit -s (adds 'Signed-off-by: Your Name <email>')" if files or mentions else None,
    }


def _pyproject(t: _Tree) -> dict:
    txt = t.read(t.exists("pyproject.toml"))
    if not txt:
        return {}
    try:
        return tomllib.loads(txt)
    except tomllib.TOMLDecodeError:
        return {}


def _commit_convention(t: _Tree, docs, pyproj: dict) -> dict:
    files = t.glob(
        r"^(?:\.commitlintrc[^/]*|commitlint\.config\.[cm]?[jt]s|\.cz\.toml|\.czrc|cz\.(?:json|ya?ml))$"
    )
    if (pyproj.get("tool") or {}).get("commitizen"):
        files.append("pyproject.toml [tool.commitizen]")
    pc = t.read(t.exists(".pre-commit-config.yaml")) or ""
    if re.search(r"conventional-pre-commit|commitlint|commitizen", pc):
        files.append(".pre-commit-config.yaml")
    mentions = _search(
        docs,
        r"conventional ?commits?|conventionalcommits\.org|commit message(?:s)? (?:must|should)|"
        r"prefix (?:your )?commit|\b(?:feat|fix|docs|chore)(?:\(\w+\))?: ",
    )
    style = (
        "conventional-commits"
        if files or any(re.search(r"conventional|feat|fix\(|fix:", m["text"], re.I) for m in mentions)
        else ("documented" if mentions else None)
    )
    return {"style": style, "files": files[:4], "evidence": mentions}


_FRAGMENT_DIRS = (
    "changelog.d",
    "newsfragments",
    "news",
    "changes",
    "changelog",
    ".changelog",
    "docs/changelog.d",
    "docs/changes",
    "doc/changelog",
)


def _changelog(t: _Tree, docs, pyproj: dict) -> dict:
    tool, frag_dir, sources = None, None, []
    town = (pyproj.get("tool") or {}).get("towncrier")
    if t.exists("towncrier.toml"):
        try:
            town = (
                tomllib.loads(t.read(t.exists("towncrier.toml")) or "").get("tool", {}).get("towncrier", town)
            )
        except tomllib.TOMLDecodeError:
            pass
        sources.append(t.exists("towncrier.toml"))
    if town is not None:
        tool = "towncrier"
        frag_dir = town.get("directory") if isinstance(town, dict) else None
        if not frag_dir and isinstance(town, dict) and town.get("package"):
            frag_dir = f"{town.get('package_dir', '')}/{town['package']}/newsfragments".lstrip("/")
        sources.append(
            "pyproject.toml [tool.towncrier]" if (pyproj.get("tool") or {}).get("towncrier") else ""
        )
    if not frag_dir:
        for d in _FRAGMENT_DIRS:
            if any(f.lower().startswith(d + "/") for f in t.files):
                frag_dir, tool = d, tool or "news-fragments"
                break
    if t.glob(r"^\.changeset/"):
        tool, frag_dir = tool or "changesets", frag_dir or ".changeset"
    changelog_file = t.first(
        "CHANGELOG.md",
        "CHANGELOG.rst",
        "CHANGES.md",
        "CHANGES.rst",
        "HISTORY.md",
        "HISTORY.rst",
        "NEWS.md",
        "NEWS.rst",
        "docs/changelog.md",
        "docs/changelog.rst",
        "docs/changes.rst",
    )
    mentions = _search(
        docs,
        r"(?:add|update|include|write|create)\w* (?:a |an |the )?(?:entry (?:in|to) (?:the )?)?"
        r"(?:changelog|change log|news ?fragment|news entry|CHANGES|changeset)|towncrier|newsfragment",
    )
    required = bool(tool or mentions)
    return {
        "required": required,
        "tool": tool,
        "fragment_dir": frag_dir,
        "changelog_file": changelog_file,
        "sources": [s for s in sources if s],
        "evidence": mentions,
    }


def _dev_setup(t: _Tree, docs, pyproj: dict) -> dict:
    tools, cmds, sources = [], [], []
    if p := t.exists("tox.ini") or ("tox" in (pyproj.get("tool") or {}) and "pyproject.toml"):
        tools.append("tox")
        envs = re.findall(r"^\[testenv:([\w.-]+)\]", t.read(t.exists("tox.ini")) or "", re.M)
        cmds.append("tox" + (f"  (envs: {', '.join(envs[:6])})" if envs else ""))
        sources.append(p)
    if p := t.exists("noxfile.py"):
        tools.append("nox")
        sessions = re.findall(r"@nox\.session[^\n]*\n(?:@[^\n]*\n)*def (\w+)", t.read(p) or "")
        cmds.append("nox" + (f" -s {sessions[0]}  (sessions: {', '.join(sessions[:6])})" if sessions else ""))
        sources.append(p)
    if p := t.exists("Makefile"):
        targets = [
            x
            for x in re.findall(r"^([A-Za-z][\w-]*):", t.read(p) or "", re.M)
            if x in ("test", "tests", "check", "lint", "dev", "install", "develop", "setup", "docs", "format")
        ]
        if targets:
            tools.append("make")
            cmds += [f"make {x}" for x in targets[:4]]
            sources.append(p)
    hatch_envs = ((pyproj.get("tool") or {}).get("hatch") or {}).get("envs") or {}
    for env, cfg in list(hatch_envs.items())[:4]:
        for script in list((cfg or {}).get("scripts", {}))[:3]:
            cmds.append(f"hatch run {'' if env == 'default' else env + ':'}{script}")
    if hatch_envs:
        tools.append("hatch")
        sources.append("pyproject.toml [tool.hatch.envs]")
    if t.exists("uv.lock"):
        tools.append("uv")
        cmds.append("uv sync")
    if t.exists("poetry.lock") or (pyproj.get("tool") or {}).get("poetry"):
        tools.append("poetry")
        cmds.append("poetry install")
    pytest_cfg = bool(
        ((pyproj.get("tool") or {}).get("pytest"))
        or t.exists("pytest.ini")
        or re.search(r"^\[(?:tool:)?pytest\]", t.read(t.exists("setup.cfg")) or "", re.M)
    )
    if pytest_cfg:
        cmds.append("python -m pytest")
    for p in t.glob(
        r"^requirements[-_](?:dev|test|tests)\.txt$|^(?:requirements|reqs)/(?:dev|test)[^/]*\.txt$"
    )[:2]:
        cmds.append(f"pip install -r {p}")
    doc_cmds = []
    for src, text in docs:
        for block in re.findall(r"```(?:bash|sh|console|shell|text)?\n(.*?)```", text, re.S):
            for line in block.splitlines():
                line = line.strip().lstrip("$> ").strip()
                if re.match(
                    r"(?:python -m )?(?:pip install|pytest|tox|nox|make|hatch|uv|poetry|pre-commit)\b", line
                ):
                    doc_cmds.append({"command": line[:160], "source": src})
        for line in re.findall(
            r"^\s+\$?\s*((?:python -m )?(?:pip install|pytest|tox|nox|pre-commit run)\b.*)$", text, re.M
        ):  # rst / indented literal blocks
            doc_cmds.append({"command": line.strip()[:160], "source": src})
    uniq, seen = [], set()
    for d in doc_cmds:
        if d["command"] not in seen:
            seen.add(d["command"])
            uniq.append(d)
    return {
        "tools": tools,
        "test_commands": list(dict.fromkeys(cmds))[:10],
        "from_docs": uniq[:10],
        "sources": [s for s in sources if s],
    }


def _pre_commit(t: _Tree) -> dict | None:
    p = t.first(".pre-commit-config.yaml", ".pre-commit-config.yml")
    if not p:
        return None
    hooks = re.findall(r"^\s*-\s+id:\s*['\"]?([\w.-]+)", t.read(p) or "", re.M)
    return {"path": p, "hooks": list(dict.fromkeys(hooks))[:20], "run": "pre-commit run --all-files"}


def _ci(t: _Tree) -> list[dict]:
    out = []
    for p in t.glob(r"^\.github/workflows/[^/]+\.ya?ml$")[:12]:
        txt = t.read(p) or ""
        name = re.search(r"^name:\s*['\"]?(.+?)['\"]?\s*$", txt, re.M)
        runs: list[str] = []
        lines = txt.splitlines()
        for i, ln in enumerate(lines):
            m = re.match(r"^(\s*)(?:-\s+)?run:\s*(.*)$", ln)
            if not m:
                continue
            val = m.group(2).strip()
            if val in ("|", ">", "|-", ">-", ""):
                ind = len(m.group(1))
                for nxt in lines[i + 1 :]:
                    if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= ind:
                        break
                    if nxt.strip():
                        runs.append(_quote(nxt.strip()))
                        break  # first line of the block is enough
            else:
                runs.append(_quote(val))
        uses = re.findall(r"uses:\s*([\w.-]+/[\w.-]+)", txt)
        out.append(
            {
                "path": p,
                "name": name.group(1) if name else p.rsplit("/", 1)[-1],
                "on": re.findall(
                    r"^\s{2}(push|pull_request|pull_request_target|schedule|workflow_dispatch):", txt, re.M
                )[:4],
                "runs": list(dict.fromkeys(runs))[:6],
                "uses": list(dict.fromkeys(uses))[:5],
            }
        )
    return out


_ISSUE_FIRST = (
    r"open (?:an |a new )?issue (?:first|before)|(?:create|file|open) an issue (?:to discuss|first)"
    r"|issue (?:first )?before (?:submitting|opening|sending|starting|working)"
    r"|(?:discuss|propose)\w*[^.]{0,60}(?:in an issue|issue first|before (?:submitting|opening|sending|starting))"
    r"|needs[- ]triage|must (?:be )?(?:linked|associated|tied) (?:to|with) an? (?:open |existing |accepted )?issue"
    r"|(?:accepted|approved|triaged) issue|without an? (?:linked |associated |open )?issue"
)


def _issue_first(docs) -> dict:
    ev = _search(docs, _ISSUE_FIRST)
    return {"required": bool(ev), "evidence": ev}


def _branch_naming(docs) -> dict | None:
    ev = _search(
        docs, r"branch (?:name|naming)|name (?:your|the) branch|(?:feature|fix|bugfix)/[\w<{-]", limit=2
    )
    return {"evidence": ev} if ev else None


# ---------------------------------------------------------------- activity stats (GitHub API)

_MAINTAINER = {"OWNER", "MEMBER", "COLLABORATOR"}


def _parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def activity_stats(repo: str, sample: int = 30, response_sample: int = 8) -> dict:
    """Best-effort: median days to first maintainer response on recent external PRs, external
    merge rate, recent first-timer merges. Needs a token; returns {"available": False, ...} otherwise."""
    if not gh.token():
        return {"available": False, "reason": "no GitHub token (activity stats skipped)"}
    try:
        with gh.client() as c:
            prs = gh.check(
                c.get(
                    f"/repos/{repo}/pulls",
                    params={"state": "closed", "per_page": sample, "sort": "updated", "direction": "desc"},
                )
            )
            ext = [p for p in prs if p.get("author_association") not in _MAINTAINER]
            merged = [p for p in ext if p.get("merged_at")]
            first = [
                p for p in merged if p.get("author_association") in ("FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER")
            ]
            delays: list[float] = []
            for p in ext[:response_sample]:
                created = _parse_ts(p.get("created_at"))
                events: list[datetime] = []
                for path in (
                    f"/repos/{repo}/issues/{p['number']}/comments",
                    f"/repos/{repo}/pulls/{p['number']}/reviews",
                ):
                    for e in gh.check(c.get(path, params={"per_page": 30})) or []:
                        if e.get("author_association") in _MAINTAINER and (e.get("user") or {}).get(
                            "login"
                        ) != (p.get("user") or {}).get("login"):
                            ts = _parse_ts(e.get("created_at") or e.get("submitted_at"))
                            if ts:
                                events.append(ts)
                if not events and p.get("merged_at"):
                    events.append(_parse_ts(p["merged_at"]))
                if created and events:
                    delays.append(max(0.0, (min(events) - created).total_seconds() / 86400))
    except Exception as e:  # best effort by design: network, rate limit, odd payloads
        return {"available": False, "reason": f"activity stats unavailable ({type(e).__name__})"}
    return {
        "available": True,
        "sampled_closed_prs": len(prs),
        "external_prs": len(ext),
        "external_merge_rate": round(len(merged) / len(ext), 2) if ext else None,
        "median_days_to_first_maintainer_response": round(statistics.median(delays), 1) if delays else None,
        "response_sample": len(delays),
        "recent_first_timer_merges": [
            {"number": p["number"], "title": _quote(p.get("title", ""))[:100]} for p in first[:5]
        ],
        "source": "GitHub API: recent closed PRs",
    }


# ---------------------------------------------------------------- public API


def _build(repo: str, t: _Tree, with_activity: bool) -> dict:
    contrib = _contrib_paths(t)
    docs = _policy_docs(t, contrib)
    ctx = _context_docs(t)
    pyproj = _pyproject(t)
    prs, issues, issue_cfg = _templates(t)
    coc = t.first(*_variants("CODE_OF_CONDUCT.md", "CODE_OF_CONDUCT.rst", "CODE_OF_CONDUCT.txt"))
    contrib_info = None
    if contrib:
        txt = t.read(contrib[0]) or ""
        contrib_info = {
            "path": contrib[0],
            "other_paths": contrib[1:],
            "sections": template_sections(txt)[:15],
            "chars": len(txt),
        }
    ai = classify_ai_policy(docs, ctx)
    sec = _security(t)
    pb = {
        "schema": SCHEMA,
        "repo": repo,
        "ref": t.ref,
        "default_branch": t.default_branch,
        "commit": t.commit,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "contributing": contrib_info,
        "code_of_conduct": _item(bool(coc), coc, "Follow the code of conduct in all issues, PRs and reviews.")
        if coc
        else None,
        "security": sec,
        "pr_templates": prs,
        "issue_templates": issues,
        "issue_template_config": issue_cfg,
        "governance": _governance(t),
        "cla": _cla(t, docs),
        "dco": _dco(t, docs),
        "commit_convention": _commit_convention(t, docs, pyproj),
        "changelog": _changelog(t, docs, pyproj),
        "dev_setup": _dev_setup(t, docs + ctx, pyproj),
        "pre_commit": _pre_commit(t),
        "ci_workflows": _ci(t),
        "issue_first": _issue_first(docs),
        "branch_naming": _branch_naming(docs),
        "ai_policy": ai,
        "activity": activity_stats(repo)
        if with_activity
        else {"available": False, "reason": "not requested"},
    }
    pb["summary"] = _summary(pb)
    return pb


def _summary(pb: dict) -> list[str]:
    s = []
    if pb["security"]["path"]:
        s.append(f"Security bugs: report privately per {pb['security']['path']}, never in public.")
    else:
        s.append(
            "No SECURITY.md: still report security bugs privately (GitHub private vulnerability reporting)."
        )
    s.append(f"AI policy: {pb['ai_policy']['status']}.")
    if pb["issue_first"]["required"]:
        s.append("Open (and get agreement on) an issue before sending a PR.")
    if pb["cla"]["required"]:
        s.append("A CLA must be signed.")
    if pb["dco"]["required"]:
        s.append("Every commit needs a DCO sign-off (git commit -s).")
    if pb["changelog"]["required"]:
        d = pb["changelog"]["fragment_dir"]
        s.append(f"Add a changelog entry{f' in {d}/' if d else ''}.")
    if pb["commit_convention"]["style"] == "conventional-commits":
        s.append("Commit messages follow Conventional Commits.")
    if pb["pre_commit"]:
        s.append("Run `pre-commit run --all-files` before committing.")
    if pb["pr_templates"]:
        s.append(f"Fill every section of the PR template ({pb['pr_templates'][0]['path']}).")
    return s


def _cache_path(repo: str) -> Path:
    return FindingStore(repo).artifact_path(CACHE_NAME)


def load_playbook(repo: str, refresh: bool = False) -> dict:
    """Structured playbook from the default branch, cached by that branch's commit."""
    repo = parse_repo(repo)
    root = ensure_cloned(repo)
    t = _Tree(root)
    cache = _cache_path(repo)
    if not refresh and cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if data.get("commit") == t.commit and data.get("schema") == SCHEMA:
                data["cached"] = True
                return data
        except (OSError, ValueError):
            pass
    pb = _build(repo, t, with_activity=True)
    try:
        cache.write_text(json.dumps(pb, indent=2), encoding="utf-8")
    except OSError:
        pass
    pb["cached"] = False
    return pb


def fresh_playbook(repo: str) -> dict:
    """The playbook rebuilt from the default branch right now, never from the on-disk cache
    (which could be stale or edited, so checks must not trust it). No network calls."""
    repo = parse_repo(repo)
    pb = _build(repo, _Tree(ensure_cloned(repo)), with_activity=False)
    pb["cached"] = False
    return pb


def ai_policy(repo: str) -> dict:
    """{"status": banned|disclosure_required|allowed|unknown, "quotes": [{source, text}], ...}.
    Always computed fresh from the default branch (cheap; never trusts a cache)."""
    repo = parse_repo(repo)
    t = _Tree(ensure_cloned(repo))
    res = classify_ai_policy(_policy_docs(t, _contrib_paths(t)), _context_docs(t))
    res.update({"repo": repo, "commit": t.commit, "ref": t.ref})
    return res


# ---------------------------------------------------------------- steps

_SECURITY_WORDS = (
    r"secur|vulnerab|\bCVE\b|exploit|injection|\bXSS\b|\bCSRF\b|\bSSRF\b|\bRCE\b|remote code"
    r"|privilege escalation|auth(?:entication|orization)? bypass|path traversal|directory traversal"
    r"|sandbox escape|deserializ|credential|secret leak|denial of service|\bReDoS\b|arbitrary (?:code|file)"
)


def steps(repo: str, kind: str = "bugfix") -> dict:
    if kind not in ("bugfix", "docs", "feature"):
        raise RepoFlowError("kind must be 'bugfix', 'docs' or 'feature'.")
    pb = load_playbook(repo)
    out: list[dict] = []

    def add(step: str, why: str, source: str | None = None, tool: str | None = None) -> None:
        out.append({"n": len(out) + 1, "step": step, "why": why, "source": source, "tool": tool})

    sec = pb["security"]
    add(
        "If this could be a security issue, STOP and report it privately"
        + (
            f" as described in {sec['path']}" + (f" ({sec['contact']})" if sec.get("contact") else "")
            if sec["path"]
            else " via GitHub private vulnerability reporting"
        )
        + ". Never as a public issue or PR.",
        _SECURITY_RULE,
        sec["path"],
    )
    ai = pb["ai_policy"]
    if ai["status"] == "banned":
        add(
            "STOP: this repo does not accept AI-assisted contributions. Don't prepare a PR for it.",
            ai["advice"],
            ai["quotes"][0]["source"] if ai["quotes"] else None,
            "check_ai_policy",
        )
    else:
        add(
            f"Check the AI policy (status: {ai['status']}) and record it.",
            ai["advice"],
            ai["quotes"][0]["source"] if ai["quotes"] else None,
            "check_ai_policy",
        )
    if pb["contributing"]:
        add(
            f"Read {pb['contributing']['path']} in full.",
            "It is the maintainers' own rulebook.",
            pb["contributing"]["path"],
        )
    if pb["code_of_conduct"]:
        add(
            "Read the code of conduct.", "Applies to every comment you post.", pb["code_of_conduct"]["source"]
        )
    add(
        "Search open and closed issues and PRs on GitHub for the same problem.",
        "Someone may already be working on it.",
    )
    if pb["issue_first"]["required"] or kind == "feature":
        ev = pb["issue_first"]["evidence"]
        add(
            "Open an issue first (yourself, on GitHub) and wait for a maintainer to agree before writing the PR."
            + (
                ""
                if pb["issue_first"]["required"]
                else " (Not mandated here, but strongly advised for features.)"
            ),
            ev[0]["text"] if ev else "Features need maintainer buy-in before code.",
            ev[0]["source"] if ev else None,
        )
    if pb["cla"]["required"]:
        ev = pb["cla"]["evidence"] or [
            {"source": (pb["cla"]["files"] or [None])[0], "text": "CLA bot configured."}
        ]
        add(
            "Sign the Contributor License Agreement (the CLA bot will comment on your PR if not).",
            ev[0]["text"],
            ev[0]["source"],
        )
    bn = pb["branch_naming"]
    add(
        f"Fork and create a topic branch off {pb['default_branch']} (never commit to {pb['default_branch']})."
        + (f" Branch naming: {bn['evidence'][0]['text']}" if bn else ""),
        "PRs come from a branch on your fork. Fork on GitHub, then `git switch -c <branch>` by hand.",
        bn["evidence"][0]["source"] if bn else None,
    )
    dev = pb["dev_setup"]
    cmds = dev["test_commands"] or [d["command"] for d in dev["from_docs"]] or ["python -m pytest"]
    add(
        "Set up the dev environment and run the tests once before changing anything: " + "; ".join(cmds[:4]),
        "Know the baseline so you can tell what your change broke.",
        (dev["sources"] or [None])[0],
        "setup_environment, run_tests",
    )
    if kind == "bugfix":
        add(
            "Write a failing test that reproduces the bug FIRST, then fix it.",
            "Proves the bug and guards against regressions.",
            None,
            "run_tests",
        )
        add(
            "Re-run the new test and the full test suite: the new test passes and nothing else breaks.",
            "Evidence maintainers can re-run.",
            None,
            "run_tests",
        )
    elif kind == "feature":
        add(
            "Add tests for the new behavior and docs for any user-visible change.",
            "Untested features are usually rejected.",
            None,
            "run_tests",
        )
    else:
        docs_cmd = next((c for c in cmds if "doc" in c), None)
        add(
            "Build the docs locally and check the rendered result" + (f" ({docs_cmd})." if docs_cmd else "."),
            "Broken markup is the most common docs-PR problem.",
        )
    if pb["pre_commit"]:
        add(
            "Run `pre-commit run --all-files` and fix what it reports.",
            "CI runs the same hooks.",
            pb["pre_commit"]["path"],
        )
    cc = pb["commit_convention"]
    if cc["style"]:
        ev = cc["evidence"]
        add(
            f"Write commit messages in the repo's style ({cc['style']}).",
            ev[0]["text"] if ev else "Enforced by a commit linter.",
            (ev[0]["source"] if ev else (cc["files"] or [None])[0]),
        )
    if pb["dco"]["required"]:
        ev = pb["dco"]["evidence"] or [
            {"source": (pb["dco"]["files"] or [None])[0], "text": "DCO check configured."}
        ]
        add("Sign off every commit: `git commit -s`.", ev[0]["text"], ev[0]["source"])
    if pb["changelog"]["required"] and kind != "docs":
        cl = pb["changelog"]
        add(
            f"Add a changelog entry ({cl['tool'] or 'changelog'}"
            + (f", in {cl['fragment_dir']}/" if cl["fragment_dir"] else "")
            + ").",
            (cl["evidence"][0]["text"] if cl["evidence"] else "Changelog tooling is configured."),
            (cl["evidence"][0]["source"] if cl["evidence"] else (cl["sources"] or [cl["changelog_file"]])[0]),
        )
    if pb["pr_templates"]:
        tpl = pb["pr_templates"][0]
        add(
            "Fill every section of the PR template: " + ", ".join(tpl["sections"][:8] or ["(see file)"]),
            "Maintainers triage by these sections.",
            tpl["path"],
        )
    add(
        "Run check_pr_readiness with your draft PR body.",
        "Checks tests, sign-off, changelog, template, issue link.",
        None,
        "check_pr_readiness",
    )
    add(
        "Check that YOU (the human) can explain the fix in your own words: what broke, why, and why this fix.",
        "Maintainers review people, not bots.",
    )
    add(
        "Open the PR yourself on GitHub, as a draft. Say in it if you used AI tools, and include the test "
        "command so maintainers can re-run it.",
        "Draft first lets CI run before review.",
    )
    return {"repo": pb["repo"], "kind": kind, "steps": out, "playbook_commit": pb["commit"]}


# ---------------------------------------------------------------- readiness


def _is_test_path(p: str) -> bool:
    return bool(
        re.search(r"(?:^|/)(?:tests?|testing)/|(?:^|/)test_[^/]*\.py$|_test\.py$|(?:^|/)conftest\.py$", p)
    )


def _diff_files(root: Path, mb: str) -> list[str]:
    files = _git(root, "diff", "--name-only", mb).stdout.splitlines()
    files += _git(root, "ls-files", "--others", "--exclude-standard").stdout.splitlines()
    return [f for f in dict.fromkeys(files) if f and not f.startswith((".rfvenv/", ".repoflow-"))]


def is_security_related(text: str) -> bool:
    return bool(re.search(_SECURITY_WORDS, text, re.I))


def readiness(repo: str, finding_id: str, pr_body: str | None = None) -> dict:
    """Run every pre-PR check against the current branch. Pure: records nothing."""
    repo = parse_repo(repo)
    finding = FindingStore(repo).get(finding_id)
    root = ensure_cloned(repo)
    pb = fresh_playbook(repo)  # never the on-disk cache
    ref = pb["ref"]
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    head = _git(root, "rev-parse", "HEAD").stdout.strip()
    base_sha = _git(root, "rev-parse", ref).stdout.strip()
    check(
        "not_default_branch",
        branch not in ("HEAD", pb["default_branch"], "") and head != "",
        f"on branch '{branch}'"
        if branch not in ("HEAD", pb["default_branch"])
        else f"You are on '{branch}'. Create a topic branch (`git switch -c <branch>`) and commit there.",
    )
    mb = _git(root, "merge-base", ref, "HEAD").stdout.strip() or base_sha
    commits = [c for c in _git(root, "rev-list", f"{mb}..HEAD").stdout.split() if c]
    files = _diff_files(root, mb)
    check(
        "has_changes",
        bool(commits) and bool(files),
        f"{len(commits)} commit(s), {len(files)} file(s) changed vs {ref}"
        if commits
        else f"No commits on this branch relative to {ref}. Commit your fix first.",
    )
    tests = [f for f in files if _is_test_path(f)]
    check(
        "tests_added_or_changed",
        bool(tests),
        f"test files changed: {', '.join(tests[:5])}"
        if tests
        else "No test file changed. Add a test that fails without the fix and passes with it.",
    )
    if pb["dco"]["required"]:
        unsigned = [
            c[:10]
            for c in commits
            if not re.search(
                r"^Signed-off-by: .+ <.+>$", _git(root, "log", "-1", "--format=%B", c).stdout, re.M
            )
        ]
        check(
            "dco_signoff",
            bool(commits) and not unsigned,
            "all commits signed off"
            if commits and not unsigned
            else f"Commits without 'Signed-off-by': {', '.join(unsigned[:5]) or '(none yet)'}. "
            "Fix with `git commit --amend -s` or `git rebase --signoff " + ref + "`.",
        )
    cl = pb["changelog"]
    if cl["required"]:
        d = (cl["fragment_dir"] or "").strip("/").lower()
        frag = [
            f
            for f in files
            if (d and f.lower().startswith(d + "/"))
            or re.search(
                r"(?:^|/)(?:changelog|changes|news|history)(?:\.d)?(?:/|\.(?:md|rst|txt)$)|newsfragments/|\.changeset/",
                f,
                re.I,
            )
        ]
        check(
            "changelog_entry",
            bool(frag),
            f"changelog: {', '.join(frag[:3])}"
            if frag
            else f"Changelog entry required ({cl['tool'] or 'see CONTRIBUTING'})"
            + (f": add a fragment in {cl['fragment_dir']}/" if cl["fragment_dir"] else "")
            + ".",
        )
    if pb["pr_templates"]:
        tpl = pb["pr_templates"][0]
        if pr_body is None:
            check(
                "pr_template_sections",
                False,
                f"Pass pr_body: this repo has a PR template ({tpl['path']}) and its sections must be filled.",
            )
        else:
            body_l = pr_body.lower()
            missing = [
                s
                for s in tpl["sections"]
                if re.sub(r"\W+", " ", s.lower()).strip() not in re.sub(r"\W+", " ", body_l)
            ]
            check(
                "pr_template_sections",
                not missing,
                "all template sections present"
                if not missing
                else f"Missing sections: {', '.join(missing[:8])}",
            )
    if pb["issue_first"]["required"]:
        check(
            "issue_first",
            bool(finding.issue_url),
            f"linked issue: {finding.issue_url}"
            if finding.issue_url
            else "This repo wants an issue before a PR. Open one on GitHub, wait for maintainer agreement, "
            "then record it with update_finding(issue_url=...).",
        )
    sec_text = " ".join([finding.title, finding.what, finding.why, finding.lesson])
    check(
        "security_policy",
        not is_security_related(sec_text),
        "not security-related"
        if not is_security_related(sec_text)
        else "This finding looks security-related. "
        + _SECURITY_RULE
        + (f" See {pb['security']['path']}." if pb["security"]["path"] else ""),
    )
    ai = ai_policy(repo)
    check(
        "ai_policy_not_banned",
        ai["status"] != "banned",
        f"AI policy: {ai['status']}"
        if ai["status"] != "banned"
        else "This repo bans AI-assisted contributions: " + (ai["quotes"][0]["text"] if ai["quotes"] else ""),
    )
    passed = all(c["ok"] for c in checks)
    return {
        "repo": repo,
        "finding_id": finding_id,
        "branch": branch,
        "head": head,
        "base": ref,
        "passed": passed,
        "checks": checks,
        "pr_body_sha256": hashlib.sha256(pr_body.encode()).hexdigest() if pr_body is not None else None,
        "ai_policy_status": ai["status"],
        "playbook_commit": pb["commit"],
        "next": "Readiness passed. Open your PR by hand."
        if passed
        else "Fix the failing checks above, then run check_pr_readiness again.",
    }
