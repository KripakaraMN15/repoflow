"""Layer 2 "Find bugs": environment setup, tests, static analysis, flaky-test detection."""

from __future__ import annotations

import shlex
from pathlib import Path

from mcp.types import ToolAnnotations

from repoflow.core.config import sandbox_mode
from repoflow.core.models import Location, TestFailure, TestRunResult
from repoflow.core.proc import ProcResult, run_untrusted, trim
from repoflow.core.workspace import RepoFlowError, ensure_cloned, head_commit
from repoflow.sandbox.docker import ENV_DIR, ensure_env, python_exe

from . import parsers

JUNIT_FILE = ".repoflow-junit.xml"  # relative to repo root, so it works on host and in Docker
DOCKER_ROOT = "/repo"
MAX_TEST_IDS = 10
MAX_MESSAGE_CHARS = 500
MAX_TRACEBACK_CHARS = 1500
MAX_EXCERPT_CHARS = 3000
STATIC_TOOLS = {"pyflakes": "pyflakes", "mypy": "mypy"}
_SKIP_DIRS = {"build", "dist", "venv", "env", "node_modules", "docs", "site-packages"}


# ---------------------------------------------------------------- helpers


def _env_ready(root: Path) -> bool:
    if sandbox_mode() == "local":
        return Path(python_exe(root)).exists()
    return (root / ENV_DIR).exists()


def _require_env(root: Path) -> str:
    if not _env_ready(root):
        raise RepoFlowError("The repo environment is not set up. Call setup_environment(repo) first.")
    return python_exe(root)


def _check_args(values: list[str]) -> None:
    """Test ids / paths must not be read as pytest options."""
    for v in values:
        if not v or v.startswith("-"):
            raise RepoFlowError(f"'{v}' is not a test id or path. Use e.g. 'tests/test_x.py::test_y'.")


def _command_str(cmd: list[str]) -> str:
    return shlex.join(cmd)


def _pytest_cmd(py: str, targets: list[str], extra: list[str] | None = None) -> list[str]:
    return [
        py,
        "-m",
        "pytest",
        *targets,
        f"--junitxml={JUNIT_FILE}",
        "-o",
        "junit_family=xunit1",
        "-q",
        "--tb=short",
        "-p",
        "no:cacheprovider",
        *(extra or []),
    ]


def _run_pytest(root: Path, cmd: list[str], timeout_s: int | None) -> tuple[ProcResult, str | None]:
    """Run pytest and return (process result, junit xml text or None)."""
    junit = root / JUNIT_FILE
    junit.unlink(missing_ok=True)
    result = run_untrusted(cmd, root, timeout_s=timeout_s)
    if not junit.exists():
        return result, None
    xml = junit.read_text(encoding="utf-8", errors="replace")
    junit.unlink(missing_ok=True)
    return result, xml


def _roots(root: Path) -> tuple[str, ...]:
    return (str(root), str(root.resolve()), DOCKER_ROOT)


def _is_file(root: Path):
    return lambda rel_path: (root / rel_path).is_file()


def _to_failure(case: parsers.JunitCase, root: Path) -> TestFailure:
    location: Location | None = parsers.bug_location(case.text, _roots(root))
    outcome = "error" if case.outcome == "error" else "failed"
    return TestFailure(
        test_id=case.test_id,
        outcome=outcome,  # type: ignore[arg-type]
        message=trim(case.message, MAX_MESSAGE_CHARS),
        location=location,
        traceback_excerpt=trim(case.text.strip(), MAX_TRACEBACK_CHARS),
    )


def _build_result(
    root: Path, cmd: list[str], proc: ProcResult, xml: str | None, max_failures: int
) -> tuple[TestRunResult, str]:
    report = parsers.parse_junit(xml, _is_file(root)) if xml else None
    common = {"command": _command_str(cmd), "commit": head_commit(root)}
    if report is not None:
        bad = [c for c in report.cases if c.outcome in ("failed", "error")]
        result = TestRunResult(
            **common,
            passed=report.count("passed"),
            failed=report.count("failed"),
            errors=report.count("error"),
            skipped=report.count("skipped"),
            duration_s=round(report.duration_s or proc.duration_s, 3),
            failures=[_to_failure(c, root) for c in bad[:max_failures]],
        )
        return result, "junit"
    out = parsers.parse_pytest_stdout(proc.stdout)
    c = out.counts
    result = TestRunResult(
        **common,
        passed=c["passed"],
        failed=c["failed"],
        errors=c["errors"],
        skipped=c["skipped"],
        duration_s=round(out.duration_s or proc.duration_s, 3),
        failures=[_to_failure(f, root) for f in out.failures[:max_failures]],
    )
    return result, "stdout"


def _test_next_steps(result: TestRunResult, proc: ProcResult) -> list[str]:
    if proc.timed_out:
        return ["Run timed out: narrow `target` to one test file or raise timeout_s."]
    if proc.exit_code == 5:
        return ["No tests were collected: check `target`, or the repo's test layout via analyze_repo."]
    if proc.exit_code in (2, 3, 4) and not result.failures:
        return [
            "pytest could not run (collection/usage error): read output_excerpt; "
            "missing deps usually mean setup_environment needs other extras."
        ]
    if proc.exit_code not in (0, 1, 2, 3, 4, 5):
        # e.g. 137 (SIGKILL / out of memory), negative (killed by signal), None without timeout
        crash = [
            f"pytest crashed or was killed (exit code {proc.exit_code}); results are incomplete. "
            "Read output_excerpt; exit 137 usually means out of memory: narrow `target`."
        ]
        if result.failures:
            crash.append(
                "Failures shown are partial. Confirm them with detect_flaky_tests(repo, [test ids])."
            )
        return crash
    if result.failures:
        return [
            "Confirm failures are deterministic with detect_flaky_tests(repo, [test ids]).",
            "Then read the traceback and the code it points to, and record_finding with this "
            "command and commit as evidence.",
        ]
    return ["All selected tests pass. Try run_static_analysis or detect_flaky_tests to look for bugs."]


# ---------------------------------------------------------------- tools


def setup_environment(repo: str, extras: str = "test") -> dict:
    """Create the repo's isolated Python environment and install the repo plus its test deps.

    Call this once per repo before run_tests, run_static_analysis or detect_flaky_tests.
    `extras` is a comma-separated list of pip extras (e.g. "test" or "test,dev"); "" installs none.
    Returns {ok, output (trimmed), next_steps}.
    """
    root = ensure_cloned(repo)
    extra_tuple = tuple(e.strip() for e in extras.split(",") if e.strip())
    proc = ensure_env(root, extras=extra_tuple)
    steps = (
        ["Environment ready. Next: run_tests(repo)."]
        if proc.ok
        else [
            "Install failed. Read `output` for the failing package.",
            "Try other extras (e.g. extras='dev' or extras='') or check the repo's CONTRIBUTING docs.",
            "Timeouts on big repos: set REPOFLOW_TIMEOUT_S higher and retry.",
        ]
    )
    return {
        "ok": proc.ok,
        "exit_code": proc.exit_code,
        "extras": list(extra_tuple),
        "output": proc.combined(MAX_EXCERPT_CHARS),
        "next_steps": steps,
    }


def run_tests(
    repo: str, target: str | None = None, max_failures: int = 25, timeout_s: int | None = None
) -> dict:
    """Run the repo's pytest suite (or one `target`: a file, dir or node id) in its environment.

    Use this to find real, reproducible test failures. Returns counts, the exact command and
    commit (ready to use as Evidence), and up to `max_failures` failures. Each failure has the
    message, a trimmed traceback, and `location`: the deepest traceback frame inside the repo
    that is NOT a test file, i.e. where the bug most likely lives (null if only test code ran).
    Requires setup_environment first. Check failures with detect_flaky_tests before reporting.
    """
    root = ensure_cloned(repo)
    py = _require_env(root)
    targets = [target] if target else []
    _check_args(targets)
    cmd = _pytest_cmd(py, targets)
    proc, xml = _run_pytest(root, cmd, timeout_s)
    result, source = _build_result(root, cmd, proc, xml, max(1, max_failures))
    data = result.to_dict()
    data.update(
        {
            "exit_code": proc.exit_code,
            "timed_out": proc.timed_out,
            "parsed_from": source,
            "failures_shown": len(result.failures),
            "next_steps": _test_next_steps(result, proc),
        }
    )
    if (not result.failures and not proc.ok) or proc.exit_code not in (0, 1, 2, 3, 4, 5):
        data["output_excerpt"] = proc.combined(MAX_EXCERPT_CHARS)
    return data


def _default_paths(root: Path) -> list[str]:
    """Top-level source dirs/files, skipping hidden dirs, venvs and build output."""
    paths = []
    for entry in sorted(root.iterdir()):
        if entry.name.startswith(".") or entry.name in _SKIP_DIRS:
            continue
        if entry.is_file() and entry.suffix == ".py":
            paths.append(entry.name)
        elif entry.is_dir() and any(entry.rglob("*.py")):
            paths.append(entry.name)
    return paths


_MISSING_PROBE = (
    "import importlib.util as u, sys; print(' '.join(m for m in sys.argv[1:] if u.find_spec(m) is None))"
)


def _ensure_tools(py: str, root: Path, tools: list[str]) -> dict[str, str]:
    """Install missing analyzers into the repo env with one probe and at most one pip run (each
    run_untrusted call is a container start in Docker mode). Returns {tool: error} for failures."""
    probe = run_untrusted([py, "-c", _MISSING_PROBE, *tools], root, timeout_s=120)
    if not probe.ok:
        missing = list(tools)  # cannot tell; let pip sort it out
    else:
        missing = [t for t in probe.stdout.split() if t in tools]
    if not missing:
        return {}
    install = run_untrusted(
        [py, "-m", "pip", "install", "-q", *(STATIC_TOOLS[t] for t in missing)],
        root,
        timeout_s=600,
        network=True,
    )
    if install.ok:
        return {}
    if len(missing) == 1:
        return {missing[0]: f"Could not install {missing[0]}: {install.combined(800)}"}
    errors = {}
    for t in missing:  # one bad package must not block the other
        one = run_untrusted(
            [py, "-m", "pip", "install", "-q", STATIC_TOOLS[t]], root, timeout_s=600, network=True
        )
        if not one.ok:
            errors[t] = f"Could not install {t}: {one.combined(800)}"
    return errors


def _tool_cmd(py: str, tool: str, paths: list[str]) -> list[str]:
    if tool == "mypy":
        return [
            py,
            "-m",
            "mypy",
            "--ignore-missing-imports",
            "--no-error-summary",
            "--show-error-codes",
            "--no-color-output",
            "--hide-error-context",
            *paths,
        ]
    return [py, "-m", "pyflakes", *paths]


def _parse_tool(tool: str, text: str) -> list[dict]:
    return parsers.parse_mypy(text) if tool == "mypy" else parsers.parse_pyflakes(text)


def _is_style(issue: dict) -> bool:
    return issue["code"] in parsers.STYLE_CODES or issue.get("severity") == "note"


def run_static_analysis(
    repo: str,
    tools: str = "pyflakes,mypy",
    paths: str | None = None,
    include_style: bool = False,
    max_results: int = 50,
) -> dict:
    """Run static analyzers (pyflakes, mypy --ignore-missing-imports) over the repo's code.

    Use this to find likely bugs without running tests: undefined names, redefinitions, type
    errors. `tools` is comma-separated ("pyflakes", "mypy" or both). `paths` is comma-separated
    repo-relative paths (default: top-level source dirs). Noise such as unused imports/variables
    and mypy notes is dropped unless include_style=True. Missing analyzers are pip-installed into
    the repo env. Returns {issues: [{file, line, code, message, tool}], counts_by_code, commands,
    commit, truncated}. Static issues are candidates: confirm with a test before reporting.
    """
    root = ensure_cloned(repo)
    py = _require_env(root)
    selected = [t.strip() for t in tools.split(",") if t.strip()]
    unknown = [t for t in selected if t not in STATIC_TOOLS]
    if unknown or not selected:
        raise RepoFlowError(f"Unknown tools {unknown or tools!r}. Use 'pyflakes', 'mypy' or 'pyflakes,mypy'.")
    targets = [p.strip() for p in paths.split(",") if p.strip()] if paths else _default_paths(root)
    _check_args(targets)
    if not targets:
        raise RepoFlowError("No Python source found. Pass `paths`, e.g. paths='src'.")
    issues, commands, errors, warnings, timed_out = [], [], [], [], []
    install_errors = _ensure_tools(py, root, selected)
    for tool in selected:
        err = install_errors.get(tool)
        if err:
            errors.append(err)
            continue
        cmd = _tool_cmd(py, tool, targets)
        commands.append(_command_str(cmd))
        proc = run_untrusted(cmd, root)
        found = _parse_tool(tool, proc.stdout + "\n" + proc.stderr)
        if proc.timed_out:
            timed_out.append(tool)
            warnings.append(
                f"{tool} timed out: its results are partial or empty. Narrow `paths` "
                "or raise REPOFLOW_TIMEOUT_S and retry."
            )
        elif not found and not proc.ok:
            errors.append(f"{tool} exited {proc.exit_code} with no parsable output: {proc.combined(800)}")
        issues.extend(found)
    if not include_style:
        issues = [i for i in issues if not _is_style(i)]
    counts: dict[str, int] = {}
    for i in issues:
        counts[i["code"]] = counts.get(i["code"], 0) + 1
    cap = max(1, max_results)
    return {
        "commit": head_commit(root),
        "commands": commands,
        "total": len(issues),
        "counts_by_code": counts,
        "issues": issues[:cap],
        "truncated": len(issues) > cap,
        "errors": errors,
        "style_filtered": not include_style,
        "timed_out": bool(timed_out),
        "timed_out_tools": timed_out,
        "warnings": warnings,
    }


def _run_outcome(cases: list[parsers.JunitCase], test_id: str) -> str:
    """Outcome of one requested id in one run (a parametrized id may match several cases)."""
    mine = [
        c
        for c in cases
        if c.test_id == test_id or c.test_id.startswith(test_id + "[") or c.test_id.startswith(test_id + "::")
    ]
    if not mine:
        return "missing"
    if any(c.outcome in ("failed", "error") for c in mine):
        return "failed"
    if any(c.outcome == "passed" for c in mine):
        return "passed"
    return "skipped"


def classify(outcomes: list[str]) -> str:
    passed, failed = outcomes.count("passed"), outcomes.count("failed")
    if failed and passed:
        return "flaky"
    if failed:
        return "consistently_failing"
    if passed:
        return "passing"
    return "not_run"


_VERDICT_HINT = {
    "consistently_failing": "Deterministic failure: safe to treat as a bug candidate.",
    "flaky": "Flaky: do NOT report as a logic bug; report as flaky (timing, order, randomness, network).",
    "passing": "Passed every run: the earlier failure was environmental or order-dependent.",
    "not_run": "Never ran (skipped or id not found): check the test id.",
}


def detect_flaky_tests(repo: str, test_ids: list[str], runs: int = 5, timeout_s: int | None = None) -> dict:
    """Re-run specific tests `runs` times to tell real bugs from flaky tests.

    ALWAYS use this before reporting any test failure as a bug. Pass node ids from run_tests
    (e.g. "tests/test_x.py::test_y"); at most 10 ids, runs clamped to 2..20. Each test runs in
    its own pytest process (so one bad id cannot spoil the others) and is classified as
    consistently_failing, flaky, passing or not_run, with pass/fail counts per run.
    """
    root = ensure_cloned(repo)
    py = _require_env(root)
    ids = list(dict.fromkeys(test_ids))[:MAX_TEST_IDS]
    if not ids:
        raise RepoFlowError("Pass at least one test id, e.g. ['tests/test_x.py::test_y'].")
    _check_args(ids)
    runs = min(max(runs, 2), 20)
    tests = [_flaky_entry(t, [_single_run(root, py, t, timeout_s) for _ in range(runs)]) for t in ids]
    return {
        "commit": head_commit(root),
        "command": _command_str(_pytest_cmd(py, ["<test_id>"])),
        "runs": runs,
        "tests": tests,
        "summary": {k: sum(1 for x in tests if x["classification"] == k) for k in _VERDICT_HINT},
    }


def _single_run(root: Path, py: str, test_id: str, timeout_s: int | None) -> str:
    proc, xml = _run_pytest(root, _pytest_cmd(py, [test_id]), timeout_s)
    report = parsers.parse_junit(xml, _is_file(root)) if xml else None
    if report is not None:
        return _run_outcome(report.cases, test_id)
    if proc.exit_code not in (0, 1):
        return "missing"
    failures = parsers.parse_pytest_stdout(proc.stdout).failures
    return "failed" if _run_outcome(failures, test_id) == "failed" else "passed"


def _flaky_entry(test_id: str, outcomes: list[str]) -> dict:
    verdict = classify(outcomes)
    return {
        "test_id": test_id,
        "classification": verdict,
        "passed": outcomes.count("passed"),
        "failed": outcomes.count("failed"),
        "outcomes": outcomes,
        "hint": _VERDICT_HINT[verdict],
    }


# ---------------------------------------------------------------- registration


def register(mcp) -> None:
    def ann(title: str, read_only: bool, open_world: bool = False) -> ToolAnnotations:
        return ToolAnnotations(
            title=title,
            read_only_hint=read_only,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=open_world,
        )

    mcp.tool(annotations=ann("Set up repo environment", read_only=False, open_world=True))(setup_environment)
    mcp.tool(annotations=ann("Run tests", read_only=True))(run_tests)
    mcp.tool(annotations=ann("Run static analysis", read_only=True, open_world=True))(run_static_analysis)
    mcp.tool(annotations=ann("Detect flaky tests", read_only=True))(detect_flaky_tests)
