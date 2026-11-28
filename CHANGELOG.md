# Changelog

All notable changes to RepoFlow Lite are listed here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Add your change under **Unreleased** when users will notice it.

## [Unreleased]

### Added

- Documentation for configuring RepoFlow Lite with other MCP clients, including stdio setup, Windows executable paths, and sandbox options.
- Demo GIF in the README (`docs/assets/demo.gif`), made from a real run on more-itertools, plus `scripts/make_demo_gif.py` to regenerate it.

## [0.2.0] - 2026-11-28

### Added

- `repoflow guards install | status | remove`: optional Claude Code deny rules for direct GitHub writes (`gh pr create`, `gh api`, `git push` and similar). Shows a diff and asks before writing.
- `create_server()` factory and `core/hooks.py`, so add-on packages can build on RepoFlow Lite.
- Leak check (`scripts/check_no_pro.py`) as a pre-commit / pre-push hook and a CI job.
- GitHub Actions: CI (ruff, leak check, import check, tests on Python 3.11 to 3.13), PR checks, CodeQL and Dependabot.
- `ruff` for linting and formatting (dev dependency and pre-commit hook).
- `CODEOWNERS`, this changelog, and stronger contribution rules in `CONTRIBUTING.md`.

### Changed

- RepoFlow Lite is learn-only: it explains code, checks contribution rules, runs tests safely and teaches from findings. It never writes to GitHub.
- The PyPI package name is `repoflow-mcp`.
- Code reformatted with `ruff format`.

## [0.1.0]

### Added

- First version: understand (repo map, architecture, hotspots), contribution policy, discover (environment setup, tests, static analysis, flaky tests), Docker sandbox, and teach (findings, teaching cards, report).

[Unreleased]: https://github.com/LolPanda2004/repoflow/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/LolPanda2004/repoflow/releases/tag/v0.2.0
