<!--
Thanks for contributing to RepoFlow Lite! Please read CONTRIBUTING.md first.
- PR title must be a Conventional Commit: "fix: ...", "feat: ...", "docs: ...", "test: ...", "refactor: ...", "chore: ...".
- One change per PR. Small and focused.
- The "pr-checks" CI job checks the title, "What does this PR do?" and "AI use". Keep the headings.
-->

## What does this PR do?

<!-- One or two sentences. Required. -->

Fixes #<!-- issue number -->

## Why?

<!-- The problem this solves. Link the issue or discussion. -->

## How was it tested?

<!-- Commands you ran and what you saw. New behavior needs a test. A bug fix needs a test that failed before the fix. -->

- [ ] `python -m pytest -q` passes locally
- [ ] `pre-commit run --all-files` passes locally (ruff + leak check)
- [ ] I added or updated tests for this change
- [ ] Sandbox: I ran the tests with Docker running (or say below why not)

## Checklist

- [ ] I was assigned to the linked issue before starting
- [ ] This PR is small and does one thing
- [ ] I updated docs (README, docstrings) if behavior changed
- [ ] I added a line to `CHANGELOG.md` under "Unreleased" if users will notice the change
- [ ] Each new tool has a clear description (MCP clients show it to users)
- [ ] No secrets, tokens or personal data in code, tests or logs

## AI use

<!-- AI tools are allowed. Being open about them is required. Tick exactly one of the first two boxes. -->

- [ ] I did **not** use AI tools for this PR
- [ ] I **used** AI tools (fill in the next line)

AI tools and what they did: <!-- for example: "Claude Code drafted the test; I wrote the fix" -->

- [ ] I read, understand and can explain every line in this PR, and I tested it myself
