"""Tests for the teach module: card rendering (snapshot-style), ledger tools, prompts, registration."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from conftest import commit_all, copy_repo, run_git
from repoflow.core.models import Evidence, Finding, FixOption, Location
from repoflow.core.workspace import RepoFlowError, repo_path
from repoflow.teach import cards, prompts, tools

REPO = "demo/proj"
SOURCE = (
    "\n".join(
        [
            "def mean(xs):",
            '    """Average of xs."""',
            "    total = 0",
            "    for x in xs:",
            "        total += x",
            "    return total / len(xs)",
            "",
            "",
            "def first(xs):",
            "    return xs[0]",
        ]
    )
    + "\n"
)


def _build(root: Path) -> None:
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "stats.py").write_text(SOURCE, encoding="utf-8")
    run_git(root, "init", "-q")
    commit_all(root, "init")


@pytest.fixture()
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo_template) -> Path:
    monkeypatch.setenv("REPOFLOW_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("REPOFLOW_SANDBOX", "local")
    template, _ = repo_template("teach", _build)
    return copy_repo(template, repo_path(REPO))


def _full_finding() -> Finding:
    return Finding(
        id="F-001",
        repo=REPO,
        title="mean() crashes on empty list",
        source="test",
        severity="high",
        confidence="high",
        status="confirmed",
        location=Location(file="pkg/stats.py", line=6, function="mean"),
        introduced_in="0123456789abcdef",
        what="ZeroDivisionError for [].",
        why="len([]) is 0 and nothing guards it.",
        repro="pytest tests/test_stats.py::test_empty",
        fix_options=[
            FixOption("Raise ValueError", "Check for empty input first.", "Callers must handle it.", True),
            FixOption("Return 0.0", "Treat empty as zero.", "Hides bad input."),
        ],
        lesson="Guard the empty case before dividing by a length.",
        evidence=[
            Evidence(
                commit="abcdef1234567890",
                command="pytest -x",
                exit_code=1,
                output_excerpt="ZeroDivisionError",
                captured_at="2026-01-01T00:00:00+00:00",
            )
        ],
    )


EXPECTED_CARD = """# F-001: mean() crashes on empty list

**Severity:** high | **Confidence:** high | **Status:** confirmed | **Source:** test

## Where
- File: `pkg/stats.py:6`
- Function: `mean`
- Introduced in: `0123456789`

```python
    2 |     \"\"\"Average of xs.\"\"\"
    3 |     total = 0
    4 |     for x in xs:
    5 |         total += x
>>  6 |     return total / len(xs)
    7 |
    8 |
    9 | def first(xs):
   10 |     return xs[0]
```

## What
ZeroDivisionError for [].

## Why
len([]) is 0 and nothing guards it.

## Repro
```bash
pytest tests/test_stats.py::test_empty
```

## Fix options
**A. Raise ValueError** (recommended)
Check for empty input first.
- Trade-off: Callers must handle it.

**B. Return 0.0**
Treat empty as zero.
- Trade-off: Hides bad input.

## Lesson
Guard the empty case before dividing by a length.

**Concepts to know:** failing test, assertion, regression

## Evidence
1. `pytest -x` at `abcdef1234` (exit 1, 2026-01-01T00:00:00+00:00)

```text
ZeroDivisionError
```
"""


# ---------- pure rendering ----------


def test_snippet_marks_line_and_bounds() -> None:
    out = cards.snippet(SOURCE, 1, radius=1)
    assert out.splitlines() == [">> 1 | def mean(xs):", '   2 |     """Average of xs."""']
    assert cards.snippet(SOURCE, 99) == ""


def test_card_snapshot_full() -> None:
    f = _full_finding()
    card = cards.render_card(f, cards.snippet(SOURCE, 6), "junior")
    assert card == EXPECTED_CARD


def test_card_senior_is_terse_and_no_todo_when_complete() -> None:
    card = cards.render_card(_full_finding(), "", "senior")
    assert "Concepts to know" not in card
    assert "TODO for Claude" not in card
    assert "```python" not in card


def test_card_todo_lists_missing_fields() -> None:
    f = Finding(id="F-002", repo=REPO, title="t", source="static", confidence="low")
    card = cards.render_card(f)
    assert "## TODO for Claude" in card
    for field in ("`why`", "`fix_options`", "`lesson`"):
        assert field in card
    assert 'update_finding(repo, "F-002"' in card
    assert "No evidence recorded" in card
    assert "Location: unknown" in card
    assert "\n### TODO for Claude\n" in cards.render_card(f, depth=2)


def test_card_depth_shifts_headings() -> None:
    card = cards.render_card(_full_finding(), depth=3)
    assert card.startswith("### F-001")
    assert "\n#### Where\n" in card


def test_report_has_table_and_escapes_pipes() -> None:
    f = _full_finding()
    f.title = "a | b"
    text = cards.render_report(REPO, "abc", "now", [f], ["### card"])
    assert "| F-001 | high | high | confirmed | `pkg/stats.py:6` | a \\| b |" in text
    assert "Findings: 1 (high: 1)" in text
    assert text.endswith("## Findings\n\n### card")
    assert "_No findings recorded._" in cards.render_report(REPO, "abc", "now", [], [])


# ---------- ledger tools ----------


def _record(**kw) -> dict:
    args = dict(
        repo=REPO,
        title="mean() crashes on empty list",
        source="test",
        file="pkg/stats.py",
        line=6,
        function="mean",
        what="ZeroDivisionError",
        evidence_command="pytest -x",
        evidence_output="E ZeroDivisionError",
        evidence_exit_code=1,
        severity="high",
    )
    args.update(kw)
    return tools.record_finding(**args)


def test_record_stamps_evidence_with_head_commit(repo: Path) -> None:
    out = _record()
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True
    ).stdout.strip()
    assert out["id"] == "F-001"
    assert out["repo"] == REPO
    assert out["location"] == {"file": "pkg/stats.py", "line": 6, "end_line": None, "function": "mean"}
    ev = out["evidence"][0]
    assert ev["commit"] == head
    assert ev["captured_at"].endswith("+00:00")
    assert out["repro"] == "pytest -x"


def test_record_without_command_requires_low_confidence(repo: Path) -> None:
    with pytest.raises(RepoFlowError, match="confidence must be 'low'"):
        _record(evidence_command=None)
    assert _record(evidence_command=None, confidence="low")["evidence"] == []


@pytest.mark.parametrize(
    "kw, msg",
    [
        ({"source": "guess"}, "source='guess'"),
        ({"severity": "huge"}, "severity='huge'"),
        ({"file": "pkg/nope.py"}, "does not exist"),
        ({"file": "../outside.py"}, "outside the repo"),
        ({"line": 999}, "out of range"),
        ({"line": None}, "without line"),
        ({"file": None}, "without file"),
        ({"title": "  "}, "title is empty"),
    ],
)
def test_record_validation(repo: Path, kw: dict, msg: str) -> None:
    with pytest.raises(RepoFlowError, match=msg):
        _record(**kw)


def test_update_list_get(repo: Path) -> None:
    _record()
    _record(title="unverified", evidence_command=None, confidence="low", file=None, line=None)
    out = tools.update_finding(
        REPO,
        "F-001",
        status="confirmed",
        why="no guard",
        lesson="guard empties",
        fix_options=[{"title": "A", "description": "d", "tradeoff": "t", "recommended": True}],
        evidence_command="pytest -x -k empty",
        evidence_output="1 failed",
    )
    assert out["status"] == "confirmed"
    assert len(out["evidence"]) == 2
    assert out["fix_options"][0]["recommended"] is True
    listed = tools.list_findings(REPO)
    assert listed["count"] == 2
    assert listed["findings"][0]["needs_teaching"] == []
    assert listed["findings"][1]["needs_teaching"] == ["why", "fix_options", "lesson"]
    assert tools.list_findings(REPO, status="candidate")["count"] == 1
    assert tools.get_finding(REPO, "F-001")["why"] == "no guard"


def test_update_moves_location_and_validates(repo: Path) -> None:
    _record()
    out = tools.update_finding(REPO, "F-001", line=10, function="first")
    assert out["location"]["line"] == 10 and out["location"]["function"] == "first"
    with pytest.raises(RepoFlowError, match="at most one"):
        tools.update_finding(
            REPO,
            "F-001",
            fix_options=[{"title": "a", "description": "", "tradeoff": "", "recommended": True}] * 2,
        )
    with pytest.raises(RepoFlowError, match="Bad fix_options"):
        tools.update_finding(REPO, "F-001", fix_options=[{"title": "a"}])
    with pytest.raises(RepoFlowError, match="status='done'"):
        tools.update_finding(REPO, "F-001", status="done")
    with pytest.raises(RepoFlowError, match="No finding F-404"):
        tools.get_finding(REPO, "F-404")


def test_unverified_cannot_be_confirmed(repo: Path) -> None:
    _record(evidence_command=None, confidence="low")
    with pytest.raises(RepoFlowError, match="needs evidence"):
        tools.update_finding(REPO, "F-001", status="confirmed")
    with pytest.raises(RepoFlowError, match="confidence must be 'low'"):
        tools.update_finding(REPO, "F-001", confidence="high")


def test_explain_finding_reads_code_from_clone(repo: Path) -> None:
    _record()
    md = tools.explain_finding(REPO, "F-001")["markdown"]
    assert ">>  6 |     return total / len(xs)" in md
    assert "TODO for Claude" in md
    assert "Concepts to know" in md
    assert "Concepts to know" not in tools.explain_finding(REPO, "F-001", level="senior")["markdown"]
    with pytest.raises(RepoFlowError, match="level"):
        tools.explain_finding(REPO, "F-001", level="expert")


def test_export_report_default_and_custom_path(repo: Path, tmp_path: Path) -> None:
    _record()
    out = tools.export_report(REPO)
    text = Path(out["path"]).read_text(encoding="utf-8")
    assert out["findings"] == 1
    assert text.startswith("# RepoFlow audit: demo/proj")
    assert "### F-001: mean() crashes on empty list" in text
    custom = tools.export_report(REPO, path="reports/audit.md")["path"]
    assert Path(custom) == (tmp_path / "reports" / "audit.md").resolve()
    with pytest.raises(RepoFlowError, match="inside the workspace"):
        tools.export_report(REPO, path=str(tmp_path.parent / "x.md"))
    with pytest.raises(RepoFlowError, match=".md"):
        tools.export_report(REPO, path="report.txt")


def test_findings_resource_json(repo: Path) -> None:
    _record()
    data = json.loads(tools.findings_resource("demo", "proj"))
    assert data[0]["id"] == "F-001"


# ---------- prompts + registration ----------


def test_prompts_mention_key_steps() -> None:
    assert "record_finding" in prompts.audit_repo(REPO)
    assert "export_report" in prompts.audit_repo(REPO)
    assert "update_finding" in prompts.explain_bug(REPO, "F-001")


def test_register_exposes_tools_resource_prompts() -> None:
    import anyio
    from mcp.server.mcpserver import MCPServer

    server = MCPServer("t")
    tools.register(server)

    async def check() -> None:
        names = {t.name for t in await server.list_tools()}
        assert names == {
            "record_finding",
            "update_finding",
            "list_findings",
            "get_finding",
            "explain_finding",
            "export_report",
        }
        assert {p.name for p in await server.list_prompts()} == {"audit_repo", "explain_bug"}
        templates = await server.list_resource_templates()
        assert any(t.uri_template == "findings://{owner}/{name}" for t in templates)

    anyio.run(check)
