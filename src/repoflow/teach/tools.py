"""Layer 4 "Teach": evidence-ledger tools, teaching cards, audit report, workflow prompts."""

from __future__ import annotations

import json

from mcp.types import ToolAnnotations

from repoflow.core.store import FindingStore

from . import ledger, prompts


def _ann(title: str, read_only: bool, idempotent: bool) -> ToolAnnotations:
    """All teach tools are local-only; writes touch only the RepoFlow ledger/artifact dir."""
    return ToolAnnotations(
        title=title,
        read_only_hint=read_only,
        destructive_hint=False,
        idempotent_hint=idempotent,
        open_world_hint=False,
    )


def record_finding(
    repo: str,
    title: str,
    source: str,
    file: str | None = None,
    line: int | None = None,
    function: str | None = None,
    what: str = "",
    why: str = "",
    repro: str = "",
    severity: str = "medium",
    confidence: str = "medium",
    evidence_command: str | None = None,
    evidence_output: str = "",
    test_id: str | None = None,
    introduced_in: str | None = None,
    evidence_exit_code: int | None = None,
) -> dict:
    """Save a bug to the local evidence ledger (no GitHub calls). Use after you have reproduced a bug.

    Never record without a reproducing command: pass evidence_command (the exact command you ran)
    and evidence_output (its output). If you could not reproduce it, confidence MUST be "low".
    source: test | static | fuzz | flaky | manual. severity: low | medium | high | critical.
    file is repo-relative and must be given with line (1-based). The evidence is stamped with the
    repo HEAD commit and UTC time. Returns the stored finding, including its id (e.g. "F-001")."""
    return ledger.record(
        repo,
        title,
        source,
        file,
        line,
        function,
        what,
        why,
        repro,
        severity,
        confidence,
        evidence_command,
        evidence_output,
        test_id,
        introduced_in,
        evidence_exit_code,
    ).to_dict()


def update_finding(
    repo: str,
    finding_id: str,
    title: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    confidence: str | None = None,
    file: str | None = None,
    line: int | None = None,
    function: str | None = None,
    what: str | None = None,
    why: str | None = None,
    repro: str | None = None,
    introduced_in: str | None = None,
    fix_options: list[dict] | None = None,
    lesson: str | None = None,
    issue_url: str | None = None,
    pr_url: str | None = None,
    evidence_command: str | None = None,
    evidence_output: str = "",
    test_id: str | None = None,
    evidence_exit_code: int | None = None,
) -> dict:
    """Change a recorded finding; only the fields you pass are changed.

    Use it to fill the teaching fields (why, fix_options, lesson), set status
    (candidate | confirmed | rejected | reported | fixed), add issue_url / pr_url, or append new
    evidence (evidence_command + evidence_output). fix_options replaces the list; each item is
    {"title", "description", "tradeoff", "recommended": bool} and at most one is recommended.
    Returns the updated finding."""
    changes = {
        "title": title,
        "status": status,
        "severity": severity,
        "confidence": confidence,
        "file": file,
        "line": line,
        "function": function,
        "what": what,
        "why": why,
        "repro": repro,
        "introduced_in": introduced_in,
        "lesson": lesson,
        "issue_url": issue_url,
        "pr_url": pr_url,
    }
    return ledger.update(
        repo,
        finding_id,
        changes,
        fix_options,
        evidence_command,
        evidence_output,
        test_id,
        evidence_exit_code,
    ).to_dict()


def list_findings(repo: str, status: str | None = None) -> dict:
    """List recorded findings for a repo as compact rows (id, title, severity, confidence, status,
    location, evidence_count, needs_teaching). Filter with status. Use get_finding for full detail."""
    rows = [ledger.compact(f) for f in FindingStore(repo).all() if status is None or f.status == status]
    return {"repo": FindingStore(repo).repo, "count": len(rows), "findings": rows}


def get_finding(repo: str, finding_id: str) -> dict:
    """Return one finding in full, including every evidence entry."""
    return FindingStore(repo).get(finding_id).to_dict()


def explain_finding(repo: str, finding_id: str, level: str = "junior") -> dict:
    """Render the teaching card for a finding as markdown: where (file:line, function, introducing
    commit), the code with the bad line marked >>, what, why, repro, fix options with trade-offs,
    lesson and evidence. level: "junior" (adds key concepts) or "senior" (terse).
    If why / fix_options / lesson are missing, the card ends with a "TODO for Claude" section:
    fill those via update_finding, then call this again. Show the card to the user as-is."""
    return {"finding_id": finding_id, "level": level, "markdown": ledger.card(repo, finding_id, level)}


def export_report(repo: str, path: str | None = None) -> dict:
    """Write a markdown audit report (summary table + every teaching card) for all findings.
    Default location is the repo's RepoFlow artifact dir; a custom path must be inside the
    workspace and end in .md. Returns the file path and finding count."""
    target = ledger.report(repo, path)
    return {"path": str(target), "findings": len(FindingStore(repo).all())}


def findings_resource(owner: str, name: str) -> str:
    return json.dumps([f.to_dict() for f in FindingStore(f"{owner}/{name}").all()], indent=2)


def register(mcp) -> None:
    for fn, title, read_only, idempotent in (
        (record_finding, "Record finding", False, False),
        (update_finding, "Update finding", False, True),
        (list_findings, "List findings", True, True),
        (get_finding, "Get finding", True, True),
        (explain_finding, "Explain finding (teaching card)", True, True),
        (export_report, "Export audit report", False, True),
    ):
        mcp.tool(annotations=_ann(title, read_only, idempotent))(fn)
    mcp.resource(
        "findings://{owner}/{name}",
        name="findings",
        mime_type="application/json",
        description="All recorded findings for a repo, as JSON.",
    )(findings_resource)
    mcp.prompt(description="Full end-to-end bug audit workflow for a Python repo.")(prompts.audit_repo)
    mcp.prompt(description="Investigate a finding and teach it to a junior dev.")(prompts.explain_bug)
