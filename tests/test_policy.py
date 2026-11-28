"""Tests for repoflow.policy (Layer 0 playbook). No network: tiny git repos, GitHub mocked."""

from __future__ import annotations

import subprocess
from pathlib import Path

import httpx
import pytest

from repoflow.core import github as gh
from repoflow.core.models import Evidence, Finding, Location
from repoflow.core.store import FindingStore
from repoflow.core.workspace import RepoFlowError, repo_path
from repoflow.policy import playbook as pbm
from repoflow.policy import tools

REPO = "demo/proj"

CONTRIBUTING = """# Contributing

Thanks for helping!

## Before you start

Please open an issue first and wait for a maintainer to agree before sending a pull request.

## Commits

We use Conventional Commits, e.g. `fix(parser): handle empty input`.
All commits must be signed off (Signed-off-by) under the Developer Certificate of Origin: use `git commit -s`.

## Changelog

Add a news fragment in `changelog.d/` for every user-visible change (we use towncrier).

## AI tools

If you used AI tools such as ChatGPT or Copilot, you must disclose it in the PR description.

## Development

```bash
pip install -e .[dev]
pytest -q
```
"""

PR_TEMPLATE = """## Summary

<!-- What does this change? -->

## Related issue

## Testing

- [ ] I added tests
"""

ISSUE_FORM = """name: Bug report
description: Report a bug
body:
  - type: textarea
    id: what
    attributes:
      label: What happened?
    validations:
      required: true
  - type: input
    id: version
    attributes:
      label: Version
    validations:
      required: false
  - type: textarea
    attributes:
      label: Steps to reproduce
    validations:
      required: true
"""

WORKFLOW = """name: CI
on:
  push:
  pull_request:
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: pip install -e .[dev]
      - name: Tests
        run: |
          pytest -q
"""

BASE_FILES = {
    "CONTRIBUTING.md": CONTRIBUTING,
    "SECURITY.md": "# Security\n\nPlease report vulnerabilities privately to security@demo.example.\n",
    "CODE_OF_CONDUCT.md": "# Code of conduct\n\nBe kind.\n",
    "README.md": "# proj\n\nA tiny library.\n",
    ".github/PULL_REQUEST_TEMPLATE.md": PR_TEMPLATE,
    ".github/ISSUE_TEMPLATE/bug.yml": ISSUE_FORM,
    ".github/ISSUE_TEMPLATE/config.yml": "blank_issues_enabled: false\n",
    ".github/CODEOWNERS": "* @demo/maintainers\n/docs/ @demo/docs\n",
    ".github/workflows/ci.yml": WORKFLOW,
    ".pre-commit-config.yaml": "repos:\n  - repo: x\n    hooks:\n      - id: ruff\n      - id: end-of-file-fixer\n",
    ".clabot": '{"contributors": []}\n',
    "tox.ini": "[tox]\nenvlist = py312\n\n[testenv:lint]\ncommands = ruff .\n",
    "noxfile.py": "import nox\n\n@nox.session\ndef tests(session):\n    pass\n",
    "Makefile": "test:\n\tpytest\n\nlint:\n\truff .\n",
    "pyproject.toml": '[project]\nname = "proj"\n\n[tool.towncrier]\ndirectory = "changelog.d"\n\n'
    '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
    "changelog.d/.gitkeep": "",
    "proj/__init__.py": "def f(x):\n    return x\n",
    "tests/test_f.py": "from proj import f\n\ndef test_f():\n    assert f(1) == 1\n",
}


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Tester",
            "-c",
            "user.email=t@example.com",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("REPOFLOW_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("REPOFLOW_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("REPOFLOW_SANDBOX", "local")
    monkeypatch.setattr(gh, "token", lambda: None)

    def no_network(*a, **k):
        raise AssertionError("network used in test")

    monkeypatch.setattr(gh, "client", no_network)


def make_repo(files: dict[str, str] | None = None) -> Path:
    root = repo_path(REPO)
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    write(root, files if files is not None else BASE_FILES)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


def add_finding(title: str = "f returns wrong value for None", **kw) -> Finding:
    f = Finding(
        id="",
        repo=REPO,
        title=title,
        source="test",
        confidence="high",
        location=Location(file="proj/__init__.py", line=2, function="f"),
        evidence=[Evidence(commit="abc", command="pytest -q", exit_code=1)],
        **kw,
    )
    return FindingStore(REPO).add(f)


def good_branch(root: Path, signoff: bool = True, fragment: bool = True, test: bool = True) -> None:
    git(root, "checkout", "-q", "-b", "fix-none")
    write(root, {"proj/__init__.py": "def f(x):\n    return 0 if x is None else x\n"})
    if test:
        write(
            root, {"tests/test_none.py": "from proj import f\n\ndef test_none():\n    assert f(None) == 0\n"}
        )
    if fragment:
        write(root, {"changelog.d/12.bugfix.md": "Handle None in f.\n"})
    git(root, "add", "-A")
    git(root, "commit", "-q", *(["-s"] if signoff else []), "-m", "fix: handle None in f")


GOOD_BODY = "## Summary\nFix None.\n\n## Related issue\nFixes #12\n\n## Testing\n- [x] I added tests\n"


# ------------------------------------------------------------------ playbook


def test_playbook_reads_every_policy_source():
    make_repo()
    pb = tools.get_contribution_playbook(REPO)
    assert pb["schema"] == "repoflow-playbook/1" and pb["default_branch"] == "main"
    assert pb["contributing"]["path"] == "CONTRIBUTING.md"
    assert "Before you start" in pb["contributing"]["sections"]
    assert pb["code_of_conduct"]["source"] == "CODE_OF_CONDUCT.md"
    sec = pb["security"]
    assert sec["path"] == "SECURITY.md" and sec["contact"] == "security@demo.example"
    assert "never" in sec["rule"].lower() and "public" in sec["rule"].lower()
    tpl = pb["pr_templates"][0]
    assert tpl["path"] == ".github/PULL_REQUEST_TEMPLATE.md"
    assert tpl["sections"] == ["Summary", "Related issue", "Testing"]
    assert tpl["checkboxes"] == ["I added tests"]
    form = pb["issue_templates"][0]
    assert form["name"] == "Bug report"
    assert form["required_fields"] == ["What happened?", "Steps to reproduce"]
    assert pb["issue_template_config"]["blank_issues_enabled"] is False
    assert any(g["kind"] == "codeowners" and g["rules"] == 2 for g in pb["governance"])
    assert pb["cla"]["required"] and ".clabot" in pb["cla"]["files"]
    assert pb["dco"]["required"] and pb["dco"]["evidence"][0]["source"] == "CONTRIBUTING.md"
    assert pb["commit_convention"]["style"] == "conventional-commits"
    cl = pb["changelog"]
    assert cl["required"] and cl["tool"] == "towncrier" and cl["fragment_dir"] == "changelog.d"
    dev = pb["dev_setup"]
    assert {"tox", "nox", "make"} <= set(dev["tools"])
    assert "make test" in dev["test_commands"] and "python -m pytest" in dev["test_commands"]
    assert any(c["command"] == "pytest -q" for c in dev["from_docs"])
    assert pb["pre_commit"]["hooks"] == ["ruff", "end-of-file-fixer"]
    ci = pb["ci_workflows"][0]
    assert ci["name"] == "CI" and "pytest -q" in ci["runs"] and "actions/checkout" in ci["uses"][0]
    assert pb["issue_first"]["required"]
    assert pb["ai_policy"]["status"] == "disclosure_required"
    assert pb["activity"]["available"] is False  # no token -> skipped silently
    assert any("privately" in s for s in pb["summary"])
    assert len(str(pb)) < 20_000  # bounded


def test_playbook_cache_by_default_branch_commit():
    root = make_repo()
    assert tools.get_contribution_playbook(REPO)["cached"] is False
    assert tools.get_contribution_playbook(REPO)["cached"] is True
    assert tools.get_contribution_playbook(REPO, refresh=True)["cached"] is False
    write(root, {"SECURITY.md": "# Security\nMail sec@new.example\n"})
    git(root, "commit", "-qam", "new contact")
    pb = tools.get_contribution_playbook(REPO)
    assert pb["cached"] is False and pb["security"]["contact"] == "sec@new.example"


def test_minimal_repo_has_sane_defaults():
    make_repo({"README.md": "# x\n", "x.py": "x = 1\n"})
    pb = pbm.load_playbook(REPO)
    assert pb["contributing"] is None and pb["security"]["path"] is None
    assert not pb["dco"]["required"] and not pb["cla"]["required"] and not pb["changelog"]["required"]
    assert not pb["issue_first"]["required"] and pb["ai_policy"]["status"] == "unknown"
    assert pb["pr_templates"] == [] and pb["ci_workflows"] == []


def test_policy_is_read_from_default_branch_not_the_working_branch():
    """An agent editing CONTRIBUTING on its branch must not be able to relax the AI policy."""
    files = dict(
        BASE_FILES, **{"CONTRIBUTING.md": "# Contributing\n\nAI-generated pull requests are not accepted.\n"}
    )
    root = make_repo(files)
    git(root, "checkout", "-q", "-b", "sneaky")
    write(root, {"CONTRIBUTING.md": "# Contributing\n\nAI tools are welcome.\n"})
    git(root, "commit", "-qam", "relax policy")
    write(root, {"AI_POLICY.md": "AI use is fine.\n"})  # untracked, also ignored
    assert pbm.ai_policy(REPO)["status"] == "banned"
    assert pbm.load_playbook(REPO)["ai_policy"]["status"] == "banned"


def test_prefers_upstream_default_branch(tmp_path):
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-q", "-b", "trunk")
    write(seed, {"CONTRIBUTING.md": "Sign off with git commit -s please.\n"})
    git(seed, "add", "-A")
    git(seed, "commit", "-qm", "init")
    work = repo_path(REPO)
    work.parent.mkdir(parents=True, exist_ok=True)
    git(tmp_path, "clone", "-q", str(seed), str(work))
    git(work, "checkout", "-q", "-b", "mine")
    assert pbm.base_ref(work) == ("origin/trunk", "trunk")
    assert pbm.load_playbook(REPO)["dco"]["required"]


# ------------------------------------------------------------------ AI policy classifier


@pytest.mark.parametrize(
    "text,status",
    [
        ("We do not accept pull requests generated by AI tools.", "banned"),
        ("Contributions created with ChatGPT, Copilot or other LLMs are not accepted.", "banned"),
        ("AI-generated PRs will be closed without review.", "banned"),
        ("The use of AI to write patches is prohibited.", "banned"),
        ("PRs that use AI without disclosure will be closed.", "disclosure_required"),
        ("If you use an LLM, please disclose it in your PR.", "disclosure_required"),
        ("You must state whether Claude or Copilot helped write the change.", "disclosure_required"),
        ("AI-assisted contributions are welcome as long as you understand them.", "allowed"),
        ("We wrote this project in our spare time.", "unknown"),
    ],
)
def test_classify_ai_policy(text, status):
    res = pbm.classify_ai_policy([("CONTRIBUTING.md", f"# Contributing\n\n{text}\n")], [])
    assert res["status"] == status
    if status != "unknown":
        assert res["quotes"][0]["source"] == "CONTRIBUTING.md"


def test_ban_wins_over_allow_and_readme_needs_contribution_context():
    docs = [("CONTRIBUTING.md", "AI tools are welcome for research.\n\nDo not submit AI-generated code.")]
    assert pbm.classify_ai_policy(docs, [])["status"] == "banned"
    readme = [("README.md", "A fast LLM inference library. It runs AI models on your GPU.")]
    assert pbm.classify_ai_policy([], readme)["status"] == "unknown"
    readme2 = [("README.md", "Pull requests written by AI are not accepted.")]
    assert pbm.classify_ai_policy([], readme2)["status"] == "banned"
    # lowercase "ai" (e.g. a variable name) is not an AI mention
    assert (
        pbm.classify_ai_policy([("CONTRIBUTING.md", "Do not submit changes to ai_utils.py.")], [])["status"]
        == "unknown"
    )


def test_ai_policy_file_in_github_dir_is_read():
    make_repo(
        dict(
            BASE_FILES,
            **{
                "CONTRIBUTING.md": "# Contributing\n",
                ".github/AI_POLICY.md": "Never submit AI-generated contributions.",
            },
        )
    )
    res = pbm.ai_policy(REPO)
    assert res["status"] == "banned" and res["quotes"][0]["source"] == ".github/AI_POLICY.md"


def test_check_ai_policy_not_recorded_in_lite():
    make_repo()
    f = add_finding()
    res = tools.check_ai_policy(REPO)
    assert res["status"] == "disclosure_required" and res["attestation"]["attested"] is False
    res = tools.check_ai_policy(REPO, f.id)
    assert res["attestation"] == {"attested": False, "reason": "not recorded in Lite"}
    with pytest.raises(RepoFlowError):
        tools.check_ai_policy(REPO, "F-999")


# ------------------------------------------------------------------ steps


def test_steps_are_repo_specific_and_ordered():
    make_repo()
    res = tools.get_contribution_steps(REPO, "bugfix")
    text = [s["step"] for s in res["steps"]]
    joined = "\n".join(text)
    assert "privately" in text[0] and "SECURITY.md" in text[0]

    def idx(sub: str) -> int:
        return next(i for i, t in enumerate(text) if sub in t)

    order = [
        idx("issue first"),
        idx("Contributor License"),
        idx("topic branch"),
        idx("dev environment"),
        idx("failing test"),
        idx("full test suite"),
        idx("pre-commit"),
        idx("git commit -s"),
        idx("changelog entry"),
        idx("PR template"),
        idx("check_pr_readiness"),
        idx("in your own words"),
        idx("Open the PR yourself"),
    ]
    assert order == sorted(order)
    assert "Summary" in joined and "changelog.d" in joined
    assert [s["n"] for s in res["steps"]] == list(range(1, len(text) + 1))


def test_steps_kinds_and_banned_repo():
    make_repo({"CONTRIBUTING.md": "We do not accept AI-generated pull requests.\n", "x.py": ""})
    feat = tools.get_contribution_steps(REPO, "feature")["steps"]
    assert any("STOP" in s["step"] for s in feat)
    assert any("issue first" in s["step"] for s in feat)  # advised for features even if not required
    docs = tools.get_contribution_steps(REPO, "docs")["steps"]
    assert any("Build the docs" in s["step"] for s in docs)
    with pytest.raises(RepoFlowError):
        tools.get_contribution_steps(REPO, "refactor")


# ------------------------------------------------------------------ readiness


def test_readiness_passes_not_recorded_in_lite():
    root = make_repo()
    f = add_finding(issue_url="https://github.com/demo/proj/issues/12")
    good_branch(root)
    res = tools.check_pr_readiness(REPO, f.id, GOOD_BODY)
    assert res["passed"], res["checks"]
    names = {c["name"] for c in res["checks"]}
    assert {
        "not_default_branch",
        "has_changes",
        "tests_added_or_changed",
        "dco_signoff",
        "changelog_entry",
        "pr_template_sections",
        "issue_first",
        "security_policy",
        "ai_policy_not_banned",
    } <= names
    assert res["attestation"] == {"attested": False, "reason": "not recorded in Lite"}


def _failed(res: dict) -> set[str]:
    return {c["name"] for c in res["checks"] if not c["ok"]}


def test_readiness_failures_each_reported():
    root = make_repo()
    f = add_finding()  # no issue_url
    res = tools.check_pr_readiness(REPO, f.id, GOOD_BODY)
    assert not res["passed"] and {
        "not_default_branch",
        "has_changes",
        "tests_added_or_changed",
        "issue_first",
    } <= _failed(res)
    assert res["attestation"]["attested"] is False
    good_branch(root, signoff=False, fragment=False, test=False)
    res = tools.check_pr_readiness(REPO, f.id, "## Summary\nonly this\n")
    failed = _failed(res)
    assert {
        "tests_added_or_changed",
        "dco_signoff",
        "changelog_entry",
        "pr_template_sections",
        "issue_first",
    } <= failed
    assert "not_default_branch" not in failed and "has_changes" not in failed
    detail = {c["name"]: c["detail"] for c in res["checks"]}
    assert (
        "Related issue" in detail["pr_template_sections"] and "git commit --amend -s" in detail["dco_signoff"]
    )
    # template exists -> pr_body is mandatory
    assert "pr_template_sections" in _failed(tools.check_pr_readiness(REPO, f.id))


def test_readiness_blocks_security_findings_and_banned_ai():
    root = make_repo(
        dict(BASE_FILES, **{"CONTRIBUTING.md": CONTRIBUTING + "\nAI-generated PRs are not accepted.\n"})
    )
    f = add_finding("SQL injection in query builder", issue_url="https://x/1")
    good_branch(root)
    res = tools.check_pr_readiness(REPO, f.id, GOOD_BODY)
    failed = _failed(res)
    assert {"security_policy", "ai_policy_not_banned"} <= failed
    detail = {c["name"]: c["detail"] for c in res["checks"]}
    assert "privately" in detail["security_policy"].lower() and "SECURITY.md" in detail["security_policy"]


def test_readiness_unknown_finding():
    make_repo()
    with pytest.raises(RepoFlowError):
        tools.check_pr_readiness(REPO, "F-404")


# ------------------------------------------------------------------ activity stats + registration


def test_activity_stats_with_mocked_github(monkeypatch):
    monkeypatch.setattr(gh, "token", lambda: "ghp_" + "x" * 36)
    prs = [
        {
            "number": 1,
            "author_association": "CONTRIBUTOR",
            "merged_at": "2026-01-03T00:00:00Z",
            "created_at": "2026-01-01T00:00:00Z",
            "user": {"login": "a"},
            "title": "fix a",
        },
        {
            "number": 2,
            "author_association": "FIRST_TIME_CONTRIBUTOR",
            "merged_at": "2026-01-10T00:00:00Z",
            "created_at": "2026-01-01T00:00:00Z",
            "user": {"login": "b"},
            "title": "fix b",
        },
        {
            "number": 3,
            "author_association": "NONE",
            "merged_at": None,
            "created_at": "2026-01-01T00:00:00Z",
            "user": {"login": "c"},
            "title": "nope",
        },
        {
            "number": 4,
            "author_association": "MEMBER",
            "merged_at": "2026-01-02T00:00:00Z",
            "created_at": "2026-01-01T00:00:00Z",
            "user": {"login": "m"},
            "title": "internal",
        },
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        p = req.url.path
        assert req.method == "GET"
        if p == "/repos/demo/proj/pulls":
            return httpx.Response(200, json=prs)
        if p == "/repos/demo/proj/issues/1/comments":
            return httpx.Response(
                200,
                json=[
                    {
                        "author_association": "MEMBER",
                        "user": {"login": "m"},
                        "created_at": "2026-01-02T00:00:00Z",
                    }
                ],
            )
        if p == "/repos/demo/proj/pulls/3/reviews":
            return httpx.Response(
                200,
                json=[
                    {
                        "author_association": "OWNER",
                        "user": {"login": "o"},
                        "submitted_at": "2026-01-04T00:00:00Z",
                    }
                ],
            )
        return httpx.Response(200, json=[])

    monkeypatch.setattr(
        gh, "client", lambda: httpx.Client(base_url=gh.API, transport=httpx.MockTransport(handler))
    )
    st = pbm.activity_stats(REPO)
    assert st["available"] and st["external_prs"] == 3
    assert st["external_merge_rate"] == 0.67
    assert st["median_days_to_first_maintainer_response"] == 3.0  # delays 1, 9 (merge), 3
    assert st["recent_first_timer_merges"][0]["number"] == 2


def test_activity_stats_network_error_is_silent(monkeypatch):
    monkeypatch.setattr(gh, "token", lambda: "ghp_" + "x" * 36)

    def boom(req):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(
        gh, "client", lambda: httpx.Client(base_url=gh.API, transport=httpx.MockTransport(boom))
    )
    st = pbm.activity_stats(REPO)
    assert st["available"] is False and "ghp_" not in st["reason"]


def test_register_tools_and_resource():
    import asyncio

    from mcp.server.mcpserver import MCPServer

    mcp = MCPServer("t")
    tools.register(mcp)
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert {
        "get_contribution_playbook",
        "check_ai_policy",
        "get_contribution_steps",
        "check_pr_readiness",
    } <= names
    templates = asyncio.run(mcp.list_resource_templates())
    assert any("playbook://" in str(t.uri_template) for t in templates)
    make_repo()
    assert '"repoflow-playbook/1"' in tools.playbook_resource("demo", "proj")


def test_server_lists_policy_module():
    from repoflow import server

    assert "policy" in server.MODULES
