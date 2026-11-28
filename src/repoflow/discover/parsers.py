"""Pure parsers for pytest JUnit XML, pytest stdout, tracebacks, pyflakes and mypy output.

No I/O here: everything takes text and returns plain data, so it is easy to unit test.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Literal

from repoflow.core.models import Location

CaseOutcome = Literal["passed", "failed", "error", "skipped"]

# Paths that are never "the repo's own code".
_FOREIGN_MARKERS = ("site-packages/", "dist-packages/", ".rfvenv/", "/lib/python")
_TEST_DIRS = {"tests", "test"}

# pytest --tb=short/long location lines: "src/pkg/mod.py:12: in func" or "src/pkg/mod.py:12: ValueError"
_PYTEST_FRAME = re.compile(r"^(?P<file>(?:[A-Za-z]:)?[^:\n]*?\.py):(?P<line>\d+):(?: in (?P<func>[\w.<>]+))?")
# Python native traceback: File "src/pkg/mod.py", line 12, in func
_NATIVE_FRAME = re.compile(r'^File "(?P<file>[^"]+)", line (?P<line>\d+)(?:, in (?P<func>[\w.<>]+))?')

_SUMMARY_COUNT = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed)")
_SUMMARY_TIME = re.compile(r" in (\d+(?:\.\d+)?)s")
_SHORT_SUMMARY = re.compile(r"^(?P<kind>FAILED|ERROR) (?P<id>\S+)(?: - (?P<msg>.*))?$")
_SECTION_HEADER = re.compile(r"^_{3,} (?:ERROR at \w+ of )?(?P<name>.+?) _{3,}$")


@dataclass
class Frame:
    file: str
    line: int
    function: str | None = None


@dataclass
class JunitCase:
    test_id: str
    outcome: CaseOutcome
    message: str = ""
    text: str = ""  # failure/error body (the traceback)
    time_s: float = 0.0


@dataclass
class JunitReport:
    cases: list[JunitCase] = field(default_factory=list)
    duration_s: float = 0.0

    def count(self, outcome: CaseOutcome) -> int:
        return sum(1 for c in self.cases if c.outcome == outcome)


@dataclass
class StdoutReport:
    counts: dict[str, int]
    duration_s: float
    failures: list[JunitCase]


# ---------------------------------------------------------------- JUnit XML


def junit_test_id(
    classname: str, name: str, file: str | None = None, is_file: Callable[[str], bool] | None = None
) -> str:
    """Turn JUnit (classname, name) into a pytest node id like tests/test_x.py::TestA::test_y.

    `file` (xunit1 attribute) is authoritative when present. Otherwise the module/class split
    is found with `is_file` (checks a repo-relative path) or, failing that, by assuming class
    names start with an uppercase letter.
    """
    parts = [p for p in classname.split(".") if p]
    if not parts:
        return name
    if file:
        module_parts = PurePosixPath(file.replace("\\", "/")).with_suffix("").parts
        classes = parts[len(module_parts) :] if parts[: len(module_parts)] == list(module_parts) else []
        return "::".join([file.replace("\\", "/"), *classes, name])
    split = _module_split(parts, is_file)
    module = "/".join(parts[:split]) + ".py"
    return "::".join([module, *parts[split:], name])


def _module_split(parts: list[str], is_file: Callable[[str], bool] | None) -> int:
    if is_file:
        for i in range(len(parts), 0, -1):
            if is_file("/".join(parts[:i]) + ".py"):
                return i
    for i, p in enumerate(parts):
        if i > 0 and p[:1].isupper():
            return i
    return len(parts)


def parse_junit(xml_text: str, is_file: Callable[[str], bool] | None = None) -> JunitReport | None:
    """Parse pytest JUnit XML (xunit1 or xunit2). Returns None if the XML is unusable."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    if root.tag not in ("testsuite", "testsuites"):
        return None
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    report = JunitReport(duration_s=sum(_float(s.get("time")) for s in suites))
    for case in root.iter("testcase"):
        report.cases.append(_parse_case(case, is_file))
    return report


def _parse_case(case: ET.Element, is_file: Callable[[str], bool] | None) -> JunitCase:
    test_id = junit_test_id(case.get("classname", ""), case.get("name", ""), case.get("file"), is_file)
    outcome: CaseOutcome = "passed"
    detail: ET.Element | None = None
    for tag, kind in (("error", "error"), ("failure", "failed"), ("skipped", "skipped")):
        detail = case.find(tag)
        if detail is not None:
            outcome = kind  # type: ignore[assignment]
            break
    message = (detail.get("message", "") if detail is not None else "") or ""
    text = (detail.text or "") if detail is not None else ""
    return JunitCase(test_id, outcome, message.strip(), text, _float(case.get("time")))


def _float(value: str | None) -> float:
    try:
        return float(value or 0)
    except ValueError:
        return 0.0


# ---------------------------------------------------------------- stdout fallback


def parse_pytest_stdout(text: str) -> StdoutReport:
    """Best-effort parse of pytest console output when no JUnit XML was produced."""
    counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    duration = 0.0
    lines = text.splitlines()
    for line in reversed(lines):
        found = _SUMMARY_COUNT.findall(line)
        if found and _SUMMARY_TIME.search(line):
            for n, kind in found:
                key = "errors" if kind.startswith("error") else kind
                if key in counts:
                    counts[key] = int(n)
            duration = float(_SUMMARY_TIME.search(line).group(1))  # type: ignore[union-attr]
            break
    sections = _split_sections(lines)
    failures = []
    for line in lines:
        m = _SHORT_SUMMARY.match(line.strip())
        if m:
            outcome: CaseOutcome = "failed" if m.group("kind") == "FAILED" else "error"
            body = _section_for(m.group("id"), sections)
            failures.append(JunitCase(m.group("id"), outcome, (m.group("msg") or "").strip(), body))
    return StdoutReport(counts, duration, failures)


def _split_sections(lines: list[str]) -> dict[str, str]:
    """Map '____ test_name ____' section headers to their traceback text."""
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in lines:
        m = _SECTION_HEADER.match(line.strip())
        if m:
            current = sections.setdefault(m.group("name"), [])
        elif line.startswith("=") and current is not None:
            current = None
        elif current is not None:
            current.append(line)
    return {k: "\n".join(v) for k, v in sections.items()}


def _section_for(test_id: str, sections: dict[str, str]) -> str:
    tail = test_id.split("::")
    candidates = [".".join(tail[1:]), tail[-1], test_id]
    for name in candidates:
        if name in sections:
            return sections[name]
    return ""


# ---------------------------------------------------------------- tracebacks


def parse_frames(traceback_text: str) -> list[Frame]:
    """Extract stack frames (outermost first) from pytest-style or native Python tracebacks."""
    frames = []
    for raw in traceback_text.splitlines():
        line = raw.strip()
        m = _NATIVE_FRAME.match(line) or _PYTEST_FRAME.match(line)
        if m:
            frames.append(Frame(m.group("file"), int(m.group("line")), m.group("func")))
    return frames


def to_repo_relative(path: str, roots: tuple[str, ...]) -> str | None:
    """Return the repo-relative POSIX path, or None if the path is outside the repo."""
    p = path.replace("\\", "/")
    if p.startswith("<") or any(marker in p for marker in _FOREIGN_MARKERS):
        return None
    if _is_absolute(p):
        for root in roots:
            r = root.replace("\\", "/").rstrip("/") + "/"
            if p.lower().startswith(r.lower()):
                return p[len(r) :]
        return None
    p = p.removeprefix("./")
    return None if p.startswith("../") else p


def _is_absolute(p: str) -> bool:
    return p.startswith("/") or bool(re.match(r"^[A-Za-z]:/", p))


def is_test_file(rel_path: str) -> bool:
    parts = PurePosixPath(rel_path).parts
    name = parts[-1] if parts else ""
    return (
        name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
        or any(part in _TEST_DIRS for part in parts[:-1])
    )


def bug_location(traceback_text: str, roots: tuple[str, ...]) -> Location | None:
    """Deepest frame that is inside the repo and not a test file: where the bug most likely lives."""
    for frame in reversed(parse_frames(traceback_text)):
        rel_path = to_repo_relative(frame.file, roots)
        if rel_path and not is_test_file(rel_path):
            return Location(file=rel_path, line=frame.line, function=frame.function)
    return None


# ---------------------------------------------------------------- static analysis

# pyflakes has no codes; map messages to the flake8 F-codes people know.
_PYFLAKES_CODES: list[tuple[str, str]] = [
    ("imported but unused", "F401"),
    ("unable to detect undefined names", "F403"),
    ("may be undefined, or defined from star imports", "F405"),
    ("redefinition of unused", "F811"),
    ("undefined name", "F821"),
    ("local variable", "F841"),
    ("f-string is missing placeholders", "F541"),
    ("is assigned to but never used", "F841"),
    ("syntax", "E999"),
    ("compare constant literals", "F632"),
    ("duplicate argument", "F831"),
]
STYLE_CODES = frozenset({"F401", "F403", "F405", "F541", "F841"})

_PYFLAKES_LINE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:\n]+?):(?P<line>\d+):(?:(?P<col>\d+):?)? (?P<msg>.+)$"
)
_MYPY_LINE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:\n]+?\.pyi?):(?P<line>\d+):(?:\d+:)? (?P<sev>error|note|warning): "
    r"(?P<msg>.+?)(?:  \[(?P<code>[\w-]+)\])?$"
)


def pyflakes_code(message: str) -> str:
    low = message.lower()
    for needle, code in _PYFLAKES_CODES:
        if needle in low:
            return code
    return "F"


def parse_pyflakes(text: str) -> list[dict]:
    out = []
    for raw in text.splitlines():
        m = _PYFLAKES_LINE.match(raw.strip())
        if not m:
            continue
        msg = m.group("msg").strip()
        out.append(
            {
                "file": _posix(m.group("file")),
                "line": int(m.group("line")),
                "code": pyflakes_code(msg),
                "message": msg,
                "tool": "pyflakes",
            }
        )
    return out


def parse_mypy(text: str) -> list[dict]:
    out = []
    for raw in text.splitlines():
        m = _MYPY_LINE.match(raw.strip())
        if not m:
            continue
        code = m.group("code") or ("note" if m.group("sev") == "note" else "misc")
        out.append(
            {
                "file": _posix(m.group("file")),
                "line": int(m.group("line")),
                "code": code,
                "message": m.group("msg").strip(),
                "tool": "mypy",
                "severity": m.group("sev"),
            }
        )
    return out


def _posix(path: str) -> str:
    return path.replace("\\", "/").removeprefix("./")
