"""Workflow prompt texts. Plain functions so they can be tested without a server."""

from __future__ import annotations


def audit_repo(repo: str) -> str:
    return f"""Run a research-grade bug audit of the Python repo {repo} with RepoFlow.
Every claim you make must be backed by a command someone else can re-run.

1. Understand: call analyze_repo("{repo}"). Summarize layout, test command and risky areas in 5 lines.
2. Find: call run_tests("{repo}") first. Then run_static_analysis. Re-run any failing test
   (detect_flaky_tests) to rule out flakiness.
3. Locate: for each real failure, read the traceback and open the code it points to. Use
   `git blame` / `git log` by hand to find the commit that introduced the bug.
4. Record: call record_finding for each bug with file, line, function, what, repro,
   evidence_command and evidence_output. No reproducing command means confidence="low".
   Do not record style nits or speculative issues as bugs.
5. Teach: for each finding, read the code, then update_finding with why, 2-3 fix_options
   (one recommended) and a lesson. Then call explain_finding and show the card.
6. Report: call export_report("{repo}") and give the user the path plus a 3-line summary.

Stop and ask the user before anything that writes to GitHub. Prefer teaching over submitting."""


def explain_bug(repo: str, finding_id: str) -> str:
    return f"""Explain finding {finding_id} in {repo} to a junior developer.

1. Call get_finding("{repo}", "{finding_id}") and read the evidence. If it has no evidence,
   reproduce it first and add evidence via update_finding, or say clearly that it is unverified.
2. Read the code around the location and its callers. Find the root cause, not just the symptom.
3. Call update_finding with:
   - why: the root cause in 2-4 plain sentences tied to the exact line.
   - fix_options: 2-3 options as {{title, description, tradeoff, recommended}}; mark one recommended
     and say why it is the safest for this codebase.
   - lesson: the general concept to learn (one short paragraph, no jargon without a definition).
4. Call explain_finding("{repo}", "{finding_id}", level="junior") and show the card as-is.
5. End with one question that checks the junior understood the root cause."""
