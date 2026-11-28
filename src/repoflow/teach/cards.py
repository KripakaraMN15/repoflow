"""Pure rendering of teaching cards and audit reports. No I/O: callers pass in the code text."""

from __future__ import annotations

from typing import Literal

from repoflow.core.models import Finding

Level = Literal["junior", "senior"]
SNIPPET_RADIUS = 4
LETTERS = "ABCDEFGHIJ"
SEVERITY_ORDER = ("critical", "high", "medium", "low")

CONCEPTS = {
    "test": "failing test, assertion, regression",
    "static": "static analysis, type checking, false positive",
    "fuzz": "property-based testing, edge case, minimal failing input",
    "flaky": "non-determinism, test isolation, race condition",
    "manual": "reproduction steps, root cause vs. symptom",
}


def snippet(source: str, line: int, radius: int = SNIPPET_RADIUS) -> str:
    """Numbered lines around `line` (1-based), with `>>` marking the bad line."""
    lines = source.splitlines()
    if not 1 <= line <= len(lines):
        return ""
    start, end = max(1, line - radius), min(len(lines), line + radius)
    width = len(str(end))
    return "\n".join(
        f"{'>>' if n == line else '  '} {n:>{width}} | {lines[n - 1]}".rstrip() for n in range(start, end + 1)
    )


def _short(sha: str | None) -> str:
    return sha[:10] if sha else "unknown"


def _where(f: Finding) -> str:
    if not f.location:
        return "- Location: unknown (read the traceback and the code, then update_finding)"
    loc = f.location
    span = f"{loc.line}-{loc.end_line}" if loc.end_line and loc.end_line != loc.line else str(loc.line)
    rows = [f"- File: `{loc.file}:{span}`"]
    if loc.function:
        rows.append(f"- Function: `{loc.function}`")
    rows.append(f"- Introduced in: `{_short(f.introduced_in)}`")
    return "\n".join(rows)


def _fix_options(f: Finding) -> str:
    out = []
    for letter, opt in zip(LETTERS, f.fix_options, strict=False):
        mark = " (recommended)" if opt.recommended else ""
        out.append(f"**{letter}. {opt.title}**{mark}\n{opt.description}\n- Trade-off: {opt.tradeoff}")
    return "\n\n".join(out)


def _evidence(f: Finding) -> str:
    if not f.evidence:
        return "_No evidence recorded. This finding is unverified._"
    rows = []
    for i, e in enumerate(f.evidence, 1):
        when = e.captured_at or "time unknown"
        head = f"{i}. `{e.command}` at `{_short(e.commit)}` (exit {e.exit_code}, {when})"
        if e.test_id:
            head += f" test `{e.test_id}`"
        if e.output_excerpt:
            head += "\n\n```text\n" + e.output_excerpt.strip() + "\n```"
        rows.append(head)
    return "\n".join(rows)


def missing_teaching_fields(f: Finding) -> list[str]:
    return [name for name in ("why", "fix_options", "lesson") if not getattr(f, name)]


def _todo(f: Finding, h: str) -> str:
    missing = missing_teaching_fields(f)
    if not missing:
        return ""
    hints = {
        "why": "`why`: the root cause in 2-4 plain sentences, tied to the marked line.",
        "fix_options": "`fix_options`: 2-3 options as {title, description, tradeoff, recommended}; "
        "mark exactly one recommended.",
        "lesson": "`lesson`: the general concept a junior dev should take away (one short paragraph).",
    }
    body = "\n".join(f"- {hints[m]}" for m in missing)
    return (
        f"{h} TODO for Claude\n"
        f'Read the code above and the evidence, then call `update_finding(repo, "{f.id}", ...)` with:\n'
        f"{body}\nThen call `explain_finding` again to render the complete card."
    )


def _section(title: str, body: str, h: str = "##", empty: str = "_(not filled yet)_") -> str:
    return f"{h} {title}\n{body.strip() or empty}"


def render_card(f: Finding, code: str = "", level: Level = "junior", depth: int = 1) -> str:
    """Markdown teaching card. `code` is the numbered snippet from snippet() (may be empty).
    `depth` is the title heading level (sections are one level deeper)."""
    title_h, h = "#" * depth, "#" * (depth + 1)
    parts = [
        f"{title_h} {f.id}: {f.title}",
        f"**Severity:** {f.severity} | **Confidence:** {f.confidence} | **Status:** {f.status}"
        f" | **Source:** {f.source}",
        _section("Where", h=h, body=_where(f)),
    ]
    if code:
        parts.append(f"```python\n{code}\n```")
    parts += [_section("What", h=h, body=f.what), _section("Why", h=h, body=f.why)]
    parts.append(_section("Repro", h=h, body=f"```bash\n{f.repro}\n```" if f.repro else ""))
    parts.append(_section("Fix options", h=h, body=_fix_options(f)))
    parts.append(_section("Lesson", h=h, body=f.lesson))
    if level == "junior":
        parts.append(f"**Concepts to know:** {CONCEPTS.get(f.source, CONCEPTS['manual'])}")
    parts.append(_section("Evidence", h=h, body=_evidence(f)))
    if f.issue_url or f.pr_url:
        parts.append(
            _section(
                "Links",
                h=h,
                body="\n".join(f"- {k}: {v}" for k, v in (("Issue", f.issue_url), ("PR", f.pr_url)) if v),
            )
        )
    todo = _todo(f, h)
    if todo:
        parts.append(todo)
    return "\n\n".join(parts) + "\n"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def summary_table(findings: list[Finding]) -> str:
    rows = ["| ID | Severity | Confidence | Status | Location | Title |", "|---|---|---|---|---|---|"]
    for f in findings:
        loc = f"{f.location.file}:{f.location.line}" if f.location else "-"
        rows.append(f"| {f.id} | {f.severity} | {f.confidence} | {f.status} | `{loc}` | {_cell(f.title)} |")
    return "\n".join(rows)


def render_report(
    repo: str, commit: str, generated_at: str, findings: list[Finding], cards: list[str]
) -> str:
    """Markdown audit report: header, counts, summary table, then every card (render cards with depth=3)."""
    counts = {s: sum(f.severity == s for f in findings) for s in SEVERITY_ORDER}
    by_sev = ", ".join(f"{k}: {v}" for k, v in counts.items() if v) or "none"
    head = (
        f"# RepoFlow audit: {repo}\n\n"
        f"- Commit: `{commit}`\n- Generated: {generated_at}\n"
        f"- Findings: {len(findings)} ({by_sev})\n\n"
        "Every finding lists the exact command that reproduces it. "
        "Findings with confidence `low` have no reproduction yet.\n"
    )
    if not findings:
        return head + "\n_No findings recorded._\n"
    body = "\n---\n\n".join(cards)
    return f"{head}\n## Summary\n\n{summary_table(findings)}\n\n## Findings\n\n{body}"
