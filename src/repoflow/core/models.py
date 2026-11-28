"""Shared data shapes. Every module returns these (via .to_dict()) so tools compose."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

Severity = Literal["low", "medium", "high", "critical"]
Confidence = Literal["low", "medium", "high"]
FindingStatus = Literal["candidate", "confirmed", "rejected", "reported", "fixed"]
FindingSource = Literal["test", "static", "fuzz", "flaky", "manual"]


class _Dict:
    def to_dict(self) -> dict:
        return asdict(self)  # type: ignore[arg-type]


@dataclass
class Location(_Dict):
    file: str                      # path relative to repo root, forward slashes
    line: int
    end_line: int | None = None
    function: str | None = None


@dataclass
class Evidence(_Dict):
    """Everything needed for someone else to reproduce a claim."""
    commit: str                    # repo HEAD sha when evidence was captured
    command: str                   # exact command that was run
    exit_code: int | None = None
    output_excerpt: str = ""       # trimmed stdout/stderr
    test_id: str | None = None     # e.g. tests/test_x.py::test_y
    captured_at: str = ""          # ISO-8601 UTC


@dataclass
class FixOption(_Dict):
    title: str
    description: str
    tradeoff: str
    recommended: bool = False


@dataclass
class Finding(_Dict):
    id: str                        # "F-001", assigned by FindingStore
    repo: str                      # "owner/name"
    title: str
    source: FindingSource
    severity: Severity = "medium"
    confidence: Confidence = "medium"
    status: FindingStatus = "candidate"
    location: Location | None = None
    introduced_in: str | None = None   # commit sha from blame/bisect
    what: str = ""                 # symptom, plain words
    why: str = ""                  # root cause
    repro: str = ""                # command/test that shows it
    fix_options: list[FixOption] = field(default_factory=list)
    lesson: str = ""               # the general concept a junior should learn
    evidence: list[Evidence] = field(default_factory=list)
    issue_url: str | None = None
    pr_url: str | None = None

    @classmethod
    def from_dict(cls, d: dict) -> "Finding":
        d = dict(d)
        if d.get("location"):
            d["location"] = Location(**d["location"])
        d["fix_options"] = [FixOption(**f) for f in d.get("fix_options", [])]
        d["evidence"] = [Evidence(**e) for e in d.get("evidence", [])]
        return cls(**d)


@dataclass
class TestFailure(_Dict):
    test_id: str
    outcome: Literal["failed", "error"]
    message: str
    location: Location | None = None       # deepest frame inside the repo (not tests) if known
    traceback_excerpt: str = ""


@dataclass
class TestRunResult(_Dict):
    command: str
    commit: str
    passed: int
    failed: int
    errors: int
    skipped: int
    duration_s: float
    failures: list[TestFailure] = field(default_factory=list)


@dataclass
class SuspiciousLine(_Dict):
    location: Location
    score: float                   # 0..1, higher = more suspicious
    failed_cover: int              # failing tests executing this line
    passed_cover: int              # passing tests executing this line
    code: str = ""


@dataclass
class ModuleInfo(_Dict):
    path: str
    lines: int
    imports: list[str] = field(default_factory=list)


@dataclass
class RepoMap(_Dict):
    repo: str
    commit: str
    root: str                      # local absolute path
    languages: dict[str, int]      # language -> lines
    packages: list[str]
    entry_points: list[str]
    test_framework: str | None
    test_command: str | None
    modules: list[ModuleInfo] = field(default_factory=list)
    readme_summary: str = ""
    notes: list[str] = field(default_factory=list)
