"""Evidence-ledger operations behind the teach tools: validate, stamp, store, render."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

from repoflow.core.config import workspace_dir
from repoflow.core.models import (
    Confidence,
    Evidence,
    Finding,
    FindingSource,
    FindingStatus,
    FixOption,
    Location,
    Severity,
)
from repoflow.core.proc import trim
from repoflow.core.store import FindingStore
from repoflow.core.workspace import RepoFlowError, ensure_cloned, head_commit

from . import cards

EVIDENCE_OUTPUT_LIMIT = 2_000
UPDATABLE_TEXT = ("title", "what", "why", "repro", "lesson", "introduced_in", "issue_url", "pr_url")


def now_utc() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _check_choice(name: str, value: str, literal: object) -> None:
    allowed = get_args(literal)
    if value not in allowed:
        raise RepoFlowError(f"{name}='{value}' is invalid. Use one of: {', '.join(allowed)}.")


def _safe_file(root: Path, file: str) -> Path:
    """Resolve a repo-relative path and refuse anything outside the clone."""
    path = (root / file.replace("\\", "/")).resolve()
    if not path.is_relative_to(root.resolve()):
        raise RepoFlowError(f"'{file}' is outside the repo. Use a path relative to the repo root.")
    return path


def _location(root: Path, file: str | None, line: int | None, function: str | None) -> Location | None:
    if file is None:
        if line is not None:
            raise RepoFlowError("line was given without file. Pass both, or neither.")
        return None
    path = _safe_file(root, file)
    if not path.is_file():
        raise RepoFlowError(f"File '{file}' does not exist in the clone. Check the path with analyze_repo.")
    if line is None:
        raise RepoFlowError("file was given without line. Pass the exact 1-based line number.")
    n_lines = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
    if not 1 <= line <= n_lines:
        raise RepoFlowError(f"line {line} is out of range for '{file}' (1-{n_lines}).")
    return Location(file=path.relative_to(root.resolve()).as_posix(), line=line, function=function)


def _evidence(root: Path, command: str, output: str, test_id: str | None, exit_code: int | None) -> Evidence:
    if not command.strip():
        raise RepoFlowError("evidence_command is empty. Pass the exact command that reproduces the bug.")
    return Evidence(
        commit=head_commit(root),
        command=command.strip(),
        exit_code=exit_code,
        output_excerpt=trim(output, EVIDENCE_OUTPUT_LIMIT),
        test_id=test_id,
        captured_at=now_utc(),
    )


def _fix_options(raw: list[dict]) -> list[FixOption]:
    try:
        opts = [FixOption(**o) for o in raw]
    except TypeError as e:
        raise RepoFlowError(
            f"Bad fix_options ({e}). Each item needs title, description, tradeoff, optional recommended."
        ) from e
    if sum(o.recommended for o in opts) > 1:
        raise RepoFlowError("Mark at most one fix option as recommended.")
    return opts


def _check_confidence(f: Finding) -> None:
    if f.evidence:
        return
    if f.confidence != "low":
        raise RepoFlowError(
            "No reproducing command, so confidence must be 'low'. Reproduce the bug and pass "
            "evidence_command, or set confidence='low'."
        )
    if f.status in ("confirmed", "reported", "fixed"):
        raise RepoFlowError(f"status '{f.status}' needs evidence. Add evidence_command first.")


def record(
    repo: str,
    title: str,
    source: str,
    file: str | None,
    line: int | None,
    function: str | None,
    what: str,
    why: str,
    repro: str,
    severity: str,
    confidence: str,
    evidence_command: str | None,
    evidence_output: str,
    test_id: str | None,
    introduced_in: str | None,
    evidence_exit_code: int | None,
) -> Finding:
    if not title.strip():
        raise RepoFlowError("title is empty. Give a one-line summary of the bug.")
    _check_choice("source", source, FindingSource)
    _check_choice("severity", severity, Severity)
    _check_choice("confidence", confidence, Confidence)
    root = ensure_cloned(repo)
    finding = Finding(
        id="",
        repo="",
        title=title.strip(),
        source=source,
        severity=severity,  # type: ignore[arg-type]
        confidence=confidence,
        location=_location(root, file, line, function),  # type: ignore[arg-type]
        introduced_in=introduced_in,
        what=what,
        why=why,
        repro=repro or (evidence_command or ""),
    )
    if evidence_command is not None:
        finding.evidence.append(
            _evidence(root, evidence_command, evidence_output, test_id, evidence_exit_code)
        )
    _check_confidence(finding)
    return FindingStore(repo).add(finding)


def update(
    repo: str,
    finding_id: str,
    changes: dict,
    fix_options: list[dict] | None,
    evidence_command: str | None,
    evidence_output: str,
    test_id: str | None,
    evidence_exit_code: int | None,
) -> Finding:
    store = FindingStore(repo)
    f = store.get(finding_id)
    root = ensure_cloned(repo)
    for name in UPDATABLE_TEXT:
        if changes.get(name) is not None:
            setattr(f, name, changes[name])
    for name, literal in (("severity", Severity), ("confidence", Confidence), ("status", FindingStatus)):
        if changes.get(name) is not None:
            _check_choice(name, changes[name], literal)
            setattr(f, name, changes[name])
    if changes.get("file") is not None or changes.get("line") is not None:
        old = f.location
        f.location = _location(
            root,
            changes.get("file") or (old.file if old else None),
            changes.get("line") or (old.line if old else None),
            changes.get("function") or (old.function if old else None),
        )
    elif changes.get("function") is not None and f.location:
        f.location.function = changes["function"]
    if fix_options is not None:
        f.fix_options = _fix_options(fix_options)
    if evidence_command is not None:
        f.evidence.append(_evidence(root, evidence_command, evidence_output, test_id, evidence_exit_code))
    _check_confidence(f)
    return store.update(f)


def compact(f: Finding) -> dict:
    return {
        "id": f.id,
        "title": f.title,
        "severity": f.severity,
        "confidence": f.confidence,
        "status": f.status,
        "source": f.source,
        "location": f"{f.location.file}:{f.location.line}" if f.location else None,
        "evidence_count": len(f.evidence),
        "needs_teaching": cards.missing_teaching_fields(f),
    }


def _code_for(root: Path, f: Finding, sources: dict[Path, str | None] | None = None) -> str:
    """Snippet around the finding's line. `sources` caches file text across findings."""
    if not f.location:
        return ""
    path = _safe_file(root, f.location.file)
    cache = {} if sources is None else sources
    if path not in cache:
        cache[path] = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
    text = cache[path]
    return "" if text is None else cards.snippet(text, f.location.line)


def card(repo: str, finding_id: str, level: str, depth: int = 1) -> str:
    if level not in ("junior", "senior"):
        raise RepoFlowError("level must be 'junior' or 'senior'.")
    f = FindingStore(repo).get(finding_id)
    root = ensure_cloned(repo)
    return cards.render_card(f, _code_for(root, f), level, depth)  # type: ignore[arg-type]


def _report_target(store: FindingStore, path: str | None) -> Path:
    if path is None:
        return store.artifact_path("audit-report.md")
    ws = workspace_dir().resolve()
    target = Path(path) if Path(path).is_absolute() else ws / path
    target = target.resolve()
    if not target.is_relative_to(ws):
        raise RepoFlowError(f"Report path must be inside the workspace ({ws}). Omit path to use the default.")
    if target.suffix.lower() != ".md":
        raise RepoFlowError("Report path must end with .md.")
    return target


def report(repo: str, path: str | None) -> Path:
    store = FindingStore(repo)
    findings = store.all()
    root = ensure_cloned(repo)
    sources: dict[Path, str | None] = {}
    rendered = [cards.render_card(f, _code_for(root, f, sources), "junior", depth=3) for f in findings]
    text = cards.render_report(store.repo, head_commit(root), now_utc(), findings, rendered)
    target = _report_target(store, path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target
