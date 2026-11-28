# Contributing to RepoFlow Lite

Thanks for helping. RepoFlow Lite is a small project, so every good PR matters.
This guide is short on purpose. If something is unclear, ask in [Discussions](https://github.com/LolPanda2004/repoflow/discussions).

**Quick links:** [Rules](#the-rules-short-version) · [Dev setup](#dev-setup) · [Tests](#running-tests) · [Code style](#code-style) · [PR process](#branches-commits-and-pull-requests) · [Adding a tool](#adding-a-new-tool-or-module) · [AI policy](#ai-assisted-contributions)

---

## The rules (short version)

1. **Claim the issue first.** Comment on the issue and wait until a maintainer assigns it to you. First-time contributors work on **one issue at a time**.
2. **Big change? Ask first.** Open an issue or a [Discussion](https://github.com/LolPanda2004/repoflow/discussions) before new features, new modules, or large refactors. PRs for big changes nobody agreed on may be closed.
3. **One change per PR.** Small and focused. Don't mix a fix, a refactor and formatting in one PR.
4. **Tests are required.** A bug fix starts with a test that fails before the fix and passes after. New behavior needs new tests.
5. **Docs and changelog.** If users will notice the change, update the docs (README, docstrings) and add a line to [`CHANGELOG.md`](CHANGELOG.md) under "Unreleased".
6. **Conventional Commit PR titles:** `fix:`, `feat:`, `docs:`, `test:`, `refactor:`, `chore:` (also `ci:`, `build:`, `perf:`, `revert:`). Example: `fix: handle an empty CONTRIBUTING file`. CI checks this.
7. **Green CI, checked locally.** Run `python -m pytest -q` and `pre-commit run --all-files` before you push. CI must pass before review.
8. **Disclose AI use.** Fill in the "AI use" section of the PR template. You must understand and test every line. Low-effort AI PRs are closed. See [AI-assisted contributions](#ai-assisted-contributions).
9. **Stay in touch.** A PR with no reply to review comments for **30 days** may be closed. You can reopen it when you're back.
10. **Be respectful in reviews.** Reviewers are volunteers. Don't ping repeatedly; one gentle reminder after a week is fine. We follow the [Code of Conduct](CODE_OF_CONDUCT.md).
11. **Security issues go private.** Report them through [GitHub Security Advisories](https://github.com/LolPanda2004/repoflow/security/advisories/new), never in a public issue or PR. See [SECURITY.md](SECURITY.md).

## Dev setup

You need **Python 3.11+**, **git**, and (for sandbox tests) **[Docker Desktop](https://www.docker.com/products/docker-desktop/)**.

```bash
git clone https://github.com/<you>/repoflow.git
cd repoflow
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

The project uses a **src layout**: the package lives in `src/repoflow/`, tests in `tests/`.
The only extra is `dev` (it adds `pytest` and `ruff`). The build backend is `hatchling`.

Check that the server imports:

```bash
python -c "import sys; sys.path.insert(0, 'src'); import repoflow.server"
```

Connect it to your MCP client (Claude Code example):

```bash
claude mcp add repoflow -- repoflow
```

## Running tests

```bash
python -m pytest -q                          # full suite
python -m pytest -q tests/test_policy.py     # one file
python -m pytest -q -k playbook              # by name
```

- **Docker:** start Docker Desktop before the full suite. Sandbox tests run repo code inside containers.
- **Speed:** the full suite is slow (several minutes, longer on Windows). Run the file you changed first, then the full suite before you push.
- **Git:** many tests build tiny git repos. `tests/conftest.py` has helpers (`repo_template`, `copy_repo`, `run_git`, `commit_all`) that build each repo once per session. Use them instead of calling git in every test.
- **No network in tests.** Don't hit GitHub or PyPI from a test. Mock the client or use a local repo.

Every bug fix needs a test that fails before the fix and passes after.

## Code style

We use [ruff](https://docs.astral.sh/ruff/) for linting and formatting. The settings are in `pyproject.toml` (line length 110). CI fails if ruff finds a problem.

```bash
ruff check .            # lint
ruff check --fix .      # lint and fix what it can
ruff format .           # format
```

The pre-commit hooks (`.pre-commit-config.yaml`) run ruff and a content check for you:

1. Install them once: `pip install pre-commit && pre-commit install -t pre-commit -t pre-push`.
2. Run them on everything: `pre-commit run --all-files`.
3. Run the content check by hand: `python scripts/check_no_pro.py` (exit 0 = clean). Real exceptions go in `scripts/leak_allow.txt` with a reason.

Beyond what ruff checks, match the code around you:

- `from __future__ import annotations` at the top of each module.
- Type hints on public functions.
- Small functions, plain names, no clever tricks.
- A tool's **docstring is its description** for the AI client. Write it for a reader who has never seen the code: what it does, what it returns, when to call it.
- Never print to stdout in server code. stdout is the MCP channel. Use `logging` (it goes to stderr).
- To run repo code, go through the sandbox or `core/proc.py`. Never use `subprocess` with `shell=True`.
- GitHub access in Lite is **read-only**. Don't add code that writes to GitHub.

## Branches, commits, and pull requests

1. Get assigned to the issue first (see [the rules](#the-rules-short-version)).
2. Fork the repo and branch from `main`: `fix/short-name`, `feat/short-name`, or `docs/short-name`.
3. Keep each PR to **one** change. Small PRs get reviewed faster.
4. Write clear commit messages: a short summary line (under ~72 chars), then a blank line and the "why" if needed.
5. Run `python -m pytest -q` and `pre-commit run --all-files` locally. CI must be green before review.
6. Give the PR a Conventional Commit title (`fix: ...`, `feat: ...`). We squash on merge, so the title becomes the commit message.
7. Fill in the whole template: what changed, why, how you tested it, and AI use. The `pr-checks` job fails if the title, "What does this PR do?" or "AI use" is missing.
   - GitHub only pre-fills the template when you open the PR **on the website**. Using the `gh` CLI or an AI tool to write the PR? Run `gh pr create --template PULL_REQUEST_TEMPLATE.md`, or paste [the template](.github/PULL_REQUEST_TEMPLATE.md) into the description yourself.
   - If `pr-checks` fails, just **edit the PR description**. No new commit is needed; the check re-runs by itself. Its job summary shows what to fix.
   - Careful with backticks in `gh pr create --body "..."`: your shell runs anything inside them. Prefer `--body-file`.
8. Link the issue (`Fixes #123`).
9. Expect review comments. Push follow-up commits and reply to each comment.

CI runs these checks on every PR: `lint` (ruff), `leak-scan`, `tests` (Python 3.11, 3.12, 3.13 on Ubuntu), `pr-checks`, and CodeQL. A maintainer approves CI runs for first-time contributors.

Changes to tool names, tool arguments, or output shape break users' prompts. Call them out in the PR.

### License of contributions

No DCO sign-off or CLA is needed. By opening a PR you agree that your contribution is licensed under the project's [MIT license](LICENSE) ("inbound = outbound").

## Good first issues

New here? Start with issues labeled:

| Label | Meaning |
|---|---|
| [`good first issue`](https://github.com/LolPanda2004/repoflow/labels/good%20first%20issue) | Small, well-scoped, with pointers to the code |
| [`help wanted`](https://github.com/LolPanda2004/repoflow/labels/help%20wanted) | We'd love help; may need more context |
| [`docs`](https://github.com/LolPanda2004/repoflow/labels/docs) | README, guides, docstrings |
| [`teaching-cards`](https://github.com/LolPanda2004/repoflow/labels/teaching-cards) | New card templates or clearer beginner wording |
| [`needs-design`](https://github.com/LolPanda2004/repoflow/labels/needs-design) | Discuss in the issue before writing code |

<!-- TODO(maintainers): create these labels when the repo goes public. -->

Good starter areas: clearer teaching-card text in `teach/`, more contribution-policy file patterns in `policy/`, and better test-output parsing in `discover/parsers.py`.

## Adding a new tool or module

Each module in `src/repoflow/` has a `tools.py` with a `register(mcp)` function.
`server.py` imports every module listed in `MODULES` and calls its `register`.

**Add a tool to an existing module:**

1. Put the logic in a helper file (for example `policy/playbook.py`), not in `tools.py`.
2. In `tools.py`, add a thin function with type hints and a clear docstring.
3. Register it in `register(mcp)` with `ToolAnnotations` (`title`, `read_only_hint`, `destructive_hint`, `idempotent_hint`, `open_world_hint`). Be honest about these hints.
4. Add tests in `tests/test_<module>.py`.
5. Add the tool to the Features table in `README.md`.

**Add a new module:**

1. Open an issue first. New modules need a short design discussion.
2. Create `src/repoflow/<name>/` with `__init__.py` and `tools.py` exposing `register(mcp)`.
3. Add `"<name>"` to `MODULES` in `src/repoflow/server.py`.
4. Use `core/` for shared things (config, read-only GitHub client, models, process runner, store, workspace). Don't copy them.
5. Add `tests/test_<name>.py` and update the module table in `README.md`.

**Rules for every tool:**

- **Learn-only:** tools explain, check, and run tests. They don't open issues or PRs, push, or comment on GitHub.
- **Evidence first:** a finding must point to a failing test, a tool result, or a reproducible command.
- **Safe by default:** repo code runs in Docker when available. Local mode must say clearly that it's not isolated.

## AI-assisted contributions

AI tools are allowed. This project is about contributing **well** with them, so we follow the same rules RepoFlow teaches:

1. **Disclose it.** In the PR's "AI use" section, say which tool you used and for what (for example: "Claude Code drafted the test; I wrote the fix"). CI checks that this section is filled in.
2. **Understand every line.** You must be able to explain your change in review without asking the AI.
3. **Test it yourself.** Run the tests locally. Don't submit code you haven't run.
4. **No low-effort AI PRs.** Mass changes nobody asked for, auto-generated "fixes" with no issue, unreviewed AI output, or PRs opened by an agent with no human review will be closed.
5. **You own it.** You are responsible for the correctness and license of what you submit.

PRs that skip disclosure may be closed. It's not a punishment; it keeps review time fair for everyone.

## Questions

- Usage questions and ideas: [Discussions](https://github.com/LolPanda2004/repoflow/discussions)
- Bugs: [open an issue](https://github.com/LolPanda2004/repoflow/issues/new/choose)
- Security: report privately through [GitHub Security Advisories](https://github.com/LolPanda2004/repoflow/security/advisories/new) (see [SECURITY.md](SECURITY.md))

Thanks for contributing.
