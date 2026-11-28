# Security Policy

RepoFlow Lite clones other people's code and runs their tests. We take that seriously. Thank you for helping keep users safe.

## Supported versions

RepoFlow Lite is pre-1.0. Only the latest release gets security fixes.

| Version | Supported |
|---|---|
| Latest `0.x` release | ✅ |
| Older `0.x` releases | ❌ (please upgrade) |
| `main` branch | Best effort |

Check your version:

```bash
pip show repoflow-mcp
```

## Reporting a vulnerability

**Please do not open a public issue, discussion, or pull request for security problems.**

Report privately through GitHub Security Advisories:

1. Go to https://github.com/LolPanda2004/repoflow/security/advisories/new
2. Describe the problem, the impact, and how to reproduce it.
3. Include your RepoFlow version, OS, Python version, and `REPOFLOW_SANDBOX` mode (`docker`, `local`, or `off`).

A small proof of concept helps a lot. A test repo or a single failing test is ideal.

If you can't use GitHub Security Advisories, open a public issue that says only "I have a security report, please contact me". Don't include any details.

## What to expect

We are a small volunteer team, so these are goals, not promises.

| Step | Target |
|---|---|
| First reply | Within 3 business days |
| Triage (confirmed or not, severity) | Within 7 days |
| Fix or mitigation for high/critical issues | Within 30 days |
| Public advisory | When a fix is released, or after 90 days, whichever comes first |

We will keep you updated, credit you in the advisory (unless you'd rather stay anonymous), and request a CVE when it makes sense.

## In scope

Issues in this repository's code, for example:

- **Sandbox escape.** Repo code run by `run_tests`, `setup_environment`, or `detect_flaky_tests` in Docker mode (the default) reaching the host: breaking out of the container, writing outside the mounted repo, getting network access when it should have none, or getting around the resource limits.
- **Silent fallback to the host.** Docker mode running code on the host without isolation, instead of failing with an error.
- **Path traversal.** A repo name, file path, or tool argument that makes RepoFlow read or write outside the workspace (`~/repoflow-workspace` or `REPOFLOW_WORKSPACE`) or outside the cloned repo.
- **Prompt injection into tools.** Text in a repo (README, CONTRIBUTING, code comments, issue text, test output) that makes a RepoFlow tool do something the user did not ask for, such as running commands, leaking data, or skipping a safety check.
- **Secret leaks.** Your GitHub token (`GITHUB_TOKEN`, `GH_TOKEN`, or `gh auth token`) or other secrets showing up in tool output, reports, logs, or inside the sandbox.
- **Unexpected GitHub writes.** Any RepoFlow Lite code path that changes anything on GitHub. Lite is meant to be read-only.

## Out of scope

- **`REPOFLOW_SANDBOX=local`.** This mode runs repo code directly on your machine and is documented as not isolated. Code doing harmful things in local mode is expected, not a bug. (Leaking secrets in local mode is still in scope.)
- **Bugs in the repos you analyze.** Report those to that project.
- **Bugs in Docker, Python, Git, your MCP client, or the model.** Report those upstream. If RepoFlow uses them in an unsafe way, that is in scope.
- **The model making mistakes on its own**, like a wrong explanation or a bad teaching card, with no injected content involved. Please open a normal issue.
- **Attacks that need control of your machine or account already**, for example changing your environment variables or your MCP client config.
- **A custom `REPOFLOW_DOCKER_IMAGE`** that you built or pulled yourself.
- Denial of service from running very large repos or very slow test suites.
- Reports from automated scanners with no working proof of impact.

## Staying safe

- Keep Docker running and use the default `REPOFLOW_SANDBOX=docker`.
- Only use `local` mode for repos you trust.
- Give RepoFlow a GitHub token with the smallest scope you can. Lite only needs read access.
- Treat everything a repo contains as untrusted, including what your AI assistant summarizes from it.
