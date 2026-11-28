"""Tests for repoflow.discover: pure parsers plus end-to-end tool runs on tiny local git repos."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from conftest import commit_all, copy_repo, run_git
from repoflow.core.proc import ProcResult
from repoflow.core.workspace import RepoFlowError, repo_path
from repoflow.discover import parsers, tools

REPO = "demo/proj"

# ---------------------------------------------------------------- sample data

JUNIT_XUNIT1 = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" errors="1" failures="2" skipped="1" tests="5" time="0.42">
<testcase classname="tests.test_calc" name="test_add" file="tests/test_calc.py" line="3" time="0.001"/>
<testcase classname="tests.test_calc" name="test_div" file="tests/test_calc.py" line="6" time="0.002">
<failure message="ZeroDivisionError: division by zero">tests/test_calc.py:7: in test_div
    assert div(1, 0) == 0
src/calc/core.py:5: in div
    return a / b
E   ZeroDivisionError: division by zero</failure></testcase>
<testcase classname="tests.test_calc.TestOps" name="test_mul[2]" file="tests/test_calc.py" line="10" time="0.001">
<failure message="assert 4 == 5">tests/test_calc.py:12: in test_mul
    assert mul(2, 2) == 5
E   assert 4 == 5</failure></testcase>
<testcase classname="tests.test_calc" name="test_skip" file="tests/test_calc.py" line="14" time="0">
<skipped type="pytest.skip" message="later">skip</skipped></testcase>
<testcase classname="tests.test_io" name="test_read" file="tests/test_io.py" line="1" time="0">
<error message="failed on setup with &quot;fixture 'db' not found&quot;">file tests/test_io.py, line 1</error></testcase>
</testsuite></testsuites>"""

JUNIT_XUNIT2 = """<testsuite name="pytest" time="1.5">
<testcase classname="tests.unit.test_api.TestClient" name="test_get" time="0.1"/>
<testcase classname="tests.unit.test_api" name="test_post" time="0.1"><failure message="boom">x</failure></testcase>
</testsuite>"""

NATIVE_TB = """Traceback (most recent call last):
  File "/home/u/ws/demo/proj/tests/test_x.py", line 4, in test_it
    parse("x")
  File "/home/u/ws/demo/proj/pkg/parse.py", line 20, in parse
    return _inner(s)
  File "/home/u/ws/demo/proj/pkg/_impl.py", line 9, in _inner
    raise ValueError(s)
  File "/home/u/ws/demo/proj/.rfvenv/lib/python3.12/site-packages/lib.py", line 1, in helper
ValueError: x"""

STDOUT_FALLBACK = """F.s
=================================== FAILURES ===================================
__________________________________ test_div ___________________________________
tests/test_calc.py:7: in test_div
    assert div(1, 0) == 0
src/calc/core.py:5: in div
    return a / b
E   ZeroDivisionError: division by zero
=========================== short test summary info ============================
FAILED tests/test_calc.py::test_div - ZeroDivisionError: division by zero
1 failed, 1 passed, 1 skipped in 0.12s
"""

PYFLAKES_OUT = """pkg/a.py:1:1: 'os' imported but unused
pkg/a.py:5:12: undefined name 'foo'
pkg\\b.py:3:5: local variable 'x' is assigned to but never used
pkg/b.py:9:1: redefinition of unused 'bar' from line 2
not a pyflakes line
"""

MYPY_OUT = """pkg/a.py:10: error: Incompatible return value type (got "int", expected "str")  [return-value]
pkg/a.py:11: note: See https://mypy.rtfd.io
pkg/c.py:3:5: error: Name "y" is not defined  [name-defined]
"""


# ---------------------------------------------------------------- parsers


def test_parse_junit_xunit1_counts_and_ids():
    report = parsers.parse_junit(JUNIT_XUNIT1)
    assert report is not None
    assert (
        report.count("passed"),
        report.count("failed"),
        report.count("error"),
        report.count("skipped"),
    ) == (1, 2, 1, 1)
    ids = [c.test_id for c in report.cases]
    assert ids[1] == "tests/test_calc.py::test_div"
    assert ids[2] == "tests/test_calc.py::TestOps::test_mul[2]"
    assert report.cases[1].message == "ZeroDivisionError: division by zero"
    assert report.duration_s == pytest.approx(0.42)


def test_parse_junit_xunit2_uses_is_file_then_uppercase_heuristic():
    files = {"tests/unit/test_api.py"}
    report = parsers.parse_junit(JUNIT_XUNIT2, is_file=files.__contains__)
    assert [c.test_id for c in report.cases] == [
        "tests/unit/test_api.py::TestClient::test_get",
        "tests/unit/test_api.py::test_post",
    ]
    heuristic = parsers.parse_junit(JUNIT_XUNIT2)
    assert heuristic.cases[0].test_id == "tests/unit/test_api.py::TestClient::test_get"


@pytest.mark.parametrize("bad", ["", "not xml <", "<html><body/></html>"])
def test_parse_junit_rejects_bad_input(bad):
    assert parsers.parse_junit(bad) is None


def test_parse_junit_empty_classname_keeps_name():
    xml = (
        '<testsuite><testcase classname="" name="tests/test_x.py"><error message="e"/></testcase></testsuite>'
    )
    assert parsers.parse_junit(xml).cases[0].test_id == "tests/test_x.py"


def test_bug_location_skips_test_frames_short_style():
    report = parsers.parse_junit(JUNIT_XUNIT1)
    loc = parsers.bug_location(report.cases[1].text, ("/ws/demo/proj",))
    assert (loc.file, loc.line, loc.function) == ("src/calc/core.py", 5, "div")


def test_bug_location_none_when_only_tests_ran():
    report = parsers.parse_junit(JUNIT_XUNIT1)
    assert parsers.bug_location(report.cases[2].text, ("/ws",)) is None


def test_bug_location_native_absolute_ignores_site_packages():
    loc = parsers.bug_location(NATIVE_TB, ("/home/u/ws/demo/proj",))
    assert (loc.file, loc.line, loc.function) == ("pkg/_impl.py", 9, "_inner")


def test_bug_location_windows_and_docker_paths():
    tb = (
        'File "C:\\ws\\demo\\proj\\pkg\\m.py", line 3, in f\n'
        "/repo/pkg/deep.py:8: in g\n/usr/lib/python3.12/json/decoder.py:337: in decode"
    )
    loc = parsers.bug_location(tb, ("C:\\ws\\demo\\proj", "/repo"))
    assert (loc.file, loc.line) == ("pkg/deep.py", 8)
    only_win = parsers.bug_location(tb.splitlines()[0], ("c:/WS/demo/proj",))
    assert only_win.file == "pkg/m.py"


@pytest.mark.parametrize(
    "path,expected",
    [
        ("tests/test_a.py", True),
        ("pkg/test_a.py", True),
        ("pkg/a_test.py", True),
        ("conftest.py", True),
        ("test/helpers.py", True),
        ("pkg/testing_utils.py", False),
        ("src/pkg/core.py", False),
    ],
)
def test_is_test_file(path, expected):
    assert parsers.is_test_file(path) is expected


def test_to_repo_relative():
    roots = ("/ws/demo/proj",)
    assert parsers.to_repo_relative("./pkg/a.py", roots) == "pkg/a.py"
    assert parsers.to_repo_relative("../other/a.py", roots) is None
    assert parsers.to_repo_relative("/elsewhere/a.py", roots) is None
    assert parsers.to_repo_relative("<string>", roots) is None


def test_parse_frames_pytest_long_style_location_lines():
    tb = "    def f():\n>       1/0\nE       ZeroDivisionError\n\npkg/m.py:2: ZeroDivisionError"
    frames = parsers.parse_frames(tb)
    assert [(f.file, f.line, f.function) for f in frames] == [("pkg/m.py", 2, None)]


def test_parse_pytest_stdout_fallback():
    out = parsers.parse_pytest_stdout(STDOUT_FALLBACK)
    assert out.counts == {"passed": 1, "failed": 1, "errors": 0, "skipped": 1}
    assert out.duration_s == pytest.approx(0.12)
    (f,) = out.failures
    assert f.test_id == "tests/test_calc.py::test_div"
    assert "src/calc/core.py:5" in f.text
    assert parsers.bug_location(f.text, ("/x",)).file == "src/calc/core.py"


def test_parse_pyflakes_codes():
    issues = parsers.parse_pyflakes(PYFLAKES_OUT)
    assert [(i["file"], i["line"], i["code"]) for i in issues] == [
        ("pkg/a.py", 1, "F401"),
        ("pkg/a.py", 5, "F821"),
        ("pkg/b.py", 3, "F841"),
        ("pkg/b.py", 9, "F811"),
    ]
    assert all(i["tool"] == "pyflakes" for i in issues)


def test_parse_mypy():
    issues = parsers.parse_mypy(MYPY_OUT)
    assert [(i["file"], i["line"], i["code"], i["severity"]) for i in issues] == [
        ("pkg/a.py", 10, "return-value", "error"),
        ("pkg/a.py", 11, "note", "note"),
        ("pkg/c.py", 3, "name-defined", "error"),
    ]
    assert issues[0]["message"].startswith("Incompatible return value")


def test_classify():
    assert tools.classify(["passed", "failed"]) == "flaky"
    assert tools.classify(["failed", "failed"]) == "consistently_failing"
    assert tools.classify(["passed", "skipped"]) == "passing"
    assert tools.classify(["missing", "missing"]) == "not_run"


# ---------------------------------------------------------------- tool fixtures


def _build(root: Path) -> None:
    (root / "calc").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "calc" / "__init__.py").write_text("")
    (root / "calc" / "core.py").write_text(
        "def add(a, b):\n    return a + b\n\n\ndef div(a, b):\n    return a / b\n"
    )
    (root / "tests" / "test_calc.py").write_text(
        "import sys, os\nsys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))\n"
        "from calc.core import add, div\n\n"
        "def test_add():\n    assert add(1, 2) == 3\n\n"
        "def test_div():\n    assert div(1, 0) == 0\n\n"
        "def test_flaky():\n    p = os.environ['RF_TEST_FLAKY_COUNTER']\n"
        "    n = int(open(p).read()) if os.path.exists(p) else 0\n"
        "    open(p, 'w').write(str(n + 1))\n    assert n % 2 == 0\n"
    )
    run_git(root, "init", "-q")
    commit_all(root, "init")


@pytest.fixture
def repo(tmp_path, monkeypatch, repo_template) -> Path:
    monkeypatch.setenv("REPOFLOW_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("REPOFLOW_SANDBOX", "local")
    monkeypatch.setenv("RF_TEST_FLAKY_COUNTER", str(tmp_path / "counter.txt"))  # per-test counter
    # Each tool call spawns pytest; skipping third-party plugin autoload makes spawns faster.
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setattr(tools, "python_exe", lambda root: sys.executable)
    template, _ = repo_template("discover", _build)
    return copy_repo(template, repo_path(REPO))


def test_run_tests_end_to_end(repo):
    data = tools.run_tests(REPO, target="tests/test_calc.py::test_add")
    assert data["passed"] == 1 and data["failed"] == 0 and data["parsed_from"] == "junit"

    data = tools.run_tests(REPO, target="tests/test_calc.py::test_div")
    assert data["failed"] == 1 and len(data["commit"]) == 40
    (f,) = data["failures"]
    assert f["test_id"] == "tests/test_calc.py::test_div"
    assert f["location"]["file"] == "calc/core.py" and f["location"]["line"] == 6
    assert "ZeroDivisionError" in f["message"]
    assert "pytest" in data["command"] and "detect_flaky_tests" in data["next_steps"][0]
    assert not (repo / tools.JUNIT_FILE).exists()


def test_run_tests_max_failures_and_bad_target(repo):
    data = tools.run_tests(REPO, target="tests", max_failures=1)
    assert data["failed"] >= 1 and len(data["failures"]) == 1
    with pytest.raises(RepoFlowError):
        tools.run_tests(REPO, target="--rootdir=/")


def test_run_tests_requires_env(repo, monkeypatch):
    monkeypatch.setattr(tools, "python_exe", lambda root: str(root / "missing" / "python"))
    with pytest.raises(RepoFlowError, match="setup_environment"):
        tools.run_tests(REPO)


def test_detect_flaky_tests(repo):
    data = tools.detect_flaky_tests(
        REPO,
        ["tests/test_calc.py::test_flaky", "tests/test_calc.py::test_div", "tests/test_calc.py::nope"],
        runs=2,
    )
    by_id = {t["test_id"]: t for t in data["tests"]}
    assert by_id["tests/test_calc.py::test_flaky"]["classification"] == "flaky"
    assert by_id["tests/test_calc.py::test_flaky"]["outcomes"] == ["passed", "failed"]
    assert by_id["tests/test_calc.py::test_div"]["classification"] == "consistently_failing"
    assert by_id["tests/test_calc.py::nope"]["classification"] == "not_run"
    assert data["runs"] == 2 and data["summary"]["flaky"] == 1


def test_setup_environment_reports_failure(repo, monkeypatch):
    seen = {}

    def fake_env(root, extras=()):
        seen["extras"] = extras
        return ProcResult(["pip"], 1, "", "ERROR: no matching distribution", 0.1)

    monkeypatch.setattr(tools, "ensure_env", fake_env)
    data = tools.setup_environment(REPO, extras="test, dev")
    assert seen["extras"] == ("test", "dev")
    assert data["ok"] is False and "no matching distribution" in data["output"]
    assert data["next_steps"]


def test_run_static_analysis_parses_and_filters(repo, monkeypatch):
    calls = []

    def fake_run(cmd, root, timeout_s=None, network=False):
        calls.append(cmd)
        if cmd[1] == "-c":  # one probe for all analyzers: prints the missing ones
            return ProcResult(cmd, 0, "mypy" if "mypy" in cmd[3:] else "", "", 0.0)
        if cmd[2:4] == ["pip", "install"]:
            return ProcResult(cmd, 0, "", "", 0.0)
        out = MYPY_OUT if "mypy" in cmd else PYFLAKES_OUT
        return ProcResult(cmd, 1, out, "", 0.0)

    monkeypatch.setattr(tools, "run_untrusted", fake_run)
    data = tools.run_static_analysis(REPO)
    installs = [c for c in calls if c[2:5] == ["pip", "install", "-q"]]
    assert [c[5:] for c in installs] == [["mypy"]]  # only the missing analyzer, in one pip run
    assert sum(1 for c in calls if c[1] == "-c") == 1
    pyflakes_cmd = next(c for c in calls if c[2] == "pyflakes")
    assert pyflakes_cmd[3:] == ["calc", "tests"]
    codes = sorted(i["code"] for i in data["issues"])
    assert codes == ["F811", "F821", "name-defined", "return-value"]
    assert data["counts_by_code"]["F821"] == 1 and not data["truncated"]

    everything = tools.run_static_analysis(REPO, tools="pyflakes", include_style=True, max_results=2)
    assert everything["total"] == 4 and len(everything["issues"]) == 2 and everything["truncated"]
    with pytest.raises(RepoFlowError):
        tools.run_static_analysis(REPO, tools="pylint")


@pytest.mark.parametrize("code", [137, -9, 139, None])
def test_next_steps_reports_crash_not_pass(code):
    from repoflow.core.models import TestRunResult

    empty = TestRunResult(
        command="pytest",
        commit="c" * 40,
        passed=3,
        failed=0,
        errors=0,
        skipped=0,
        duration_s=1.0,
        failures=[],
    )
    steps = tools._test_next_steps(empty, ProcResult(["pytest"], code, "", "Killed", 1.0))
    assert "crashed or was killed" in steps[0]
    assert not any("All selected tests pass" in s for s in steps)
    ok = tools._test_next_steps(empty, ProcResult(["pytest"], 0, "", "", 1.0))
    assert ok[0].startswith("All selected tests pass")
    timeout = tools._test_next_steps(empty, ProcResult(["pytest"], None, "", "", 1.0, timed_out=True))
    assert "timed out" in timeout[0]


def test_run_static_analysis_flags_timeout(repo, monkeypatch):
    def fake_run(cmd, root, timeout_s=None, network=False):
        if cmd[1] == "-c":
            return ProcResult(cmd, 0, "", "", 0.0)
        if "mypy" in cmd:  # partial output, then killed by the time limit
            return ProcResult(cmd, None, MYPY_OUT, "", 600.0, timed_out=True)
        return ProcResult(cmd, 1, PYFLAKES_OUT, "", 0.0)

    monkeypatch.setattr(tools, "run_untrusted", fake_run)
    data = tools.run_static_analysis(REPO)
    assert data["timed_out"] is True and data["timed_out_tools"] == ["mypy"]
    assert any("mypy timed out" in w for w in data["warnings"])
    clean = tools.run_static_analysis(REPO, tools="pyflakes")
    assert clean["timed_out"] is False and clean["warnings"] == []


def test_register_adds_tools():
    from mcp.server.mcpserver import MCPServer

    server = MCPServer("t")
    tools.register(server)
    names = {t.name for t in server._tool_manager.list_tools()}
    assert {"setup_environment", "run_tests", "run_static_analysis", "detect_flaky_tests"} <= names


def test_ensure_tools_falls_back_to_one_install_per_tool(monkeypatch, tmp_path):
    calls = []

    def fake_run(cmd, root, timeout_s=None, network=False):
        calls.append(cmd)
        if cmd[1] == "-c":
            return ProcResult(cmd, 0, "pyflakes mypy", "", 0.0)
        ok = cmd[5:] == ["pyflakes"]  # the joint install fails because of mypy
        return ProcResult(cmd, 0 if ok else 1, "", "" if ok else "no mypy wheel", 0.0)

    monkeypatch.setattr(tools, "run_untrusted", fake_run)
    errors = tools._ensure_tools("py", tmp_path, ["pyflakes", "mypy"])
    assert list(errors) == ["mypy"] and "no mypy wheel" in errors["mypy"]
    assert [c[5:] for c in calls if "pip" in c] == [["pyflakes", "mypy"], ["pyflakes"], ["mypy"]]
