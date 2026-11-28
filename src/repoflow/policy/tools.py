"""Layer 0 "Policy" tools: contribution playbook, AI policy, repo-specific steps, PR readiness."""

from __future__ import annotations

import json

from mcp.types import ToolAnnotations

from repoflow.core import hooks
from repoflow.core.workspace import parse_repo

from . import playbook


def _attest(repo: str, finding_id: str, kind: str, payload: dict) -> dict:
    """Record a check result for a finding, if an add-on records them. Lite records nothing."""
    return hooks.attest(repo, finding_id, kind, payload)


def get_contribution_playbook(repo: str, refresh: bool = False) -> dict:
    """START HERE before contributing to a repo (Layer 0). Returns the repo's contribution rules,
    read from the local clone at the default branch: CONTRIBUTING, code of conduct, SECURITY policy
    (security bugs are always reported privately, never as public issues/PRs), PR and issue
    templates (with required fields), governance/CODEOWNERS, CLA, DCO sign-off, commit message
    convention, changelog/news-fragment rules, dev setup and test commands, pre-commit hooks, CI
    workflows, whether an issue must come before a PR, the AI policy, and (with a GitHub token)
    maintainer activity stats. Each item names its source file and quotes it. Cached per
    default-branch commit; refresh=True rebuilds. Follow it; then call get_contribution_steps."""
    return playbook.load_playbook(repo, refresh)


def check_ai_policy(repo: str, finding_id: str | None = None) -> dict:
    """Classify the repo's stance on AI-assisted contributions: banned | disclosure_required |
    allowed | unknown, with quotes and their source files (CONTRIBUTING, AI_POLICY*, .github/*,
    README, CODE_OF_CONDUCT). Conservative: ambiguous banning language counts as banned. If banned,
    do NOT prepare a PR: tell the user and stop. finding_id is optional and checks that the
    finding exists; Lite does not record the result."""
    res = playbook.ai_policy(repo)
    if finding_id:
        from repoflow.core.store import FindingStore

        FindingStore(repo).get(finding_id)  # clear error for unknown ids
        res["attestation"] = _attest(
            repo,
            finding_id,
            "ai_policy",
            {"status": res["status"], "quotes": res["quotes"], "commit": res["commit"]},
        )
    else:
        res["attestation"] = {"attested": False, "reason": "not recorded in Lite"}
    return res


def get_contribution_steps(repo: str, kind: str = "bugfix") -> dict:
    """Ordered, repo-specific checklist for a contribution, derived from the playbook. kind:
    bugfix | docs | feature. Covers: private security reporting, AI policy, reading CONTRIBUTING,
    duplicate search, issue-first, CLA, branch, dev setup, failing test first, full test run,
    pre-commit, commit style, DCO sign-off, changelog fragment, PR template, check_pr_readiness,
    explaining the fix in your own words, then a draft PR you open yourself. Each step names its
    source and, where one fits, the RepoFlow tool to use (tool is null for manual steps). Walk the
    user through it in order."""
    return playbook.steps(repo, kind)


def check_pr_readiness(repo: str, finding_id: str, pr_body: str | None = None) -> dict:
    """Run the pre-PR checklist on the current branch of the local clone: not on the default
    branch, commits exist, tests added/changed, DCO sign-off on every branch commit (if required),
    changelog fragment (if required), PR template sections present in pr_body (required when the
    repo has a template), issue-first satisfied (finding.issue_url) when required, finding not a
    security bug (those go private), AI policy not banned. Re-run after any code change.
    Returns passed, checks[{name, ok, detail}] and next. Lite does not record the result."""
    res = playbook.readiness(repo, finding_id, pr_body)
    ai = playbook.ai_policy(repo)
    res["ai_policy_attestation"] = _attest(
        repo,
        finding_id,
        "ai_policy",
        {"status": ai["status"], "quotes": ai["quotes"], "commit": ai["commit"]},
    )
    if res["passed"]:
        res["attestation"] = _attest(repo, finding_id, "readiness", res)
    else:
        res["attestation"] = {"attested": False, "reason": "readiness checks failed"}
    return res


def playbook_resource(owner: str, name: str) -> str:
    return json.dumps(playbook.load_playbook(parse_repo(f"{owner}/{name}")), indent=2)


def register(mcp) -> None:
    for fn, title, read_only, idempotent in (
        (get_contribution_playbook, "Contribution playbook", True, True),
        (check_ai_policy, "Check AI policy", False, True),
        (get_contribution_steps, "Contribution steps", True, True),
        (check_pr_readiness, "Check PR readiness", False, True),
    ):
        mcp.tool(
            annotations=ToolAnnotations(
                title=title,
                read_only_hint=read_only,
                destructive_hint=False,
                idempotent_hint=idempotent,
                open_world_hint=True,
            )
        )(fn)
    mcp.resource(
        "playbook://{owner}/{name}",
        name="playbook",
        mime_type="application/json",
        description="The repo's contribution playbook (Layer 0), as JSON.",
    )(playbook_resource)
