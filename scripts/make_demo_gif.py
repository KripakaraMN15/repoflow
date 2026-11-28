"""Render docs/assets/demo.gif from a real RepoFlow Lite run.

The GIF shows real output only. Nothing is typed by hand: every line comes from
calling the same tool functions the MCP server exposes.

How to regenerate (from the repo root, in a throwaway venv):

    python -m venv .demo-venv
    .demo-venv/Scripts/python -m pip install -e . pillow      # Linux/macOS: .demo-venv/bin/python
    REPOFLOW_WORKSPACE=/tmp/rf-demo REPOFLOW_SANDBOX=docker \\
        .demo-venv/Scripts/python scripts/make_demo_gif.py --run
    .demo-venv/Scripts/python scripts/make_demo_gif.py --render

--run      clones the demo repo into REPOFLOW_WORKSPACE, runs the tools and writes
           the raw results to <workspace>/demo_results.json.
--render   turns that JSON into docs/assets/demo.gif.
No GitHub token is needed. No GitHub writes are made. Docker is used for the test
run when REPOFLOW_SANDBOX=docker and Docker is running.
Font: Consolas (Windows); pass --font to use another monospace .ttf.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

REPO = "more-itertools/more-itertools"
EXTRAS = ""  # the pip extra that holds the test deps
SINCE = "12 months"
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "assets" / "demo.gif"

# ---------------------------------------------------------------- run


def results_path() -> Path:
    from repoflow.core.config import workspace_dir

    return workspace_dir() / "demo_results.json"


def run() -> None:
    """Call the real Lite tool functions and save their raw output."""
    from repoflow.discover import tools as discover
    from repoflow.policy import tools as policy
    from repoflow.sandbox import tools as sandbox
    from repoflow.teach import tools as teach
    from repoflow.understand import tools as understand

    out: dict = {"sandbox_status": sandbox.status()}
    out["analyze_repo"] = understand.analyze_repo(REPO)
    out["find_hotspots"] = understand.find_hotspots(REPO, top=5, since=SINCE)
    out["get_contribution_playbook"] = policy.get_contribution_playbook(REPO)
    out["setup_environment"] = discover.setup_environment(REPO, extras=EXTRAS)
    out["run_tests"] = discover.run_tests(REPO)
    out["run_static_analysis"] = discover.run_static_analysis(REPO, tools="pyflakes")
    if not out["run_static_analysis"]["issues"]:
        # Nothing but style hits: show those instead (marked as style in the GIF).
        out["run_static_analysis"] = discover.run_static_analysis(REPO, tools="pyflakes", include_style=True)
    issue = pick_issue(out["run_static_analysis"])
    if issue:
        f = teach.record_finding(
            REPO,
            title=f"{issue.get('code', '')} {issue.get('message', '')}".strip()[:80],
            source="static",
            file=issue.get("file"),
            line=issue.get("line"),
            what=issue.get("message", ""),
            severity="low",
            confidence="medium",
            evidence_command=(out["run_static_analysis"].get("commands") or ["run_static_analysis"])[0],
            evidence_output=json.dumps(issue),
        )
        out["record_finding"] = f
        out["explain_finding"] = teach.explain_finding(REPO, f["id"])
    path = results_path()
    path.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    print(f"wrote {path}")


def pick_issue(static: dict) -> dict | None:
    """First reported non-style issue, if any."""
    items = static.get("issues") or []
    return items[0] if items else None


# ---------------------------------------------------------------- render

W, H = 960, 540
PAD = 24
BG = (13, 17, 23)
FG = (201, 209, 217)
DIM = (125, 133, 144)
GREEN = (63, 185, 80)
YELLOW = (210, 153, 34)
RED = (248, 81, 73)
BLUE = (88, 166, 255)
CYAN = (86, 212, 221)
MAX_LINES = 18
MAX_COLS = 84


def clean(text: str) -> str:
    """Hide local paths: anything under the home dir becomes ~."""
    home = str(Path.home())
    for h in {home, home.replace("\\", "/")}:
        text = text.replace(h, "~")
    return re.sub(r"[A-Za-z]:[\\/]Users[\\/][^\\/\s]+", "~", text)


def cut(line: str) -> str:
    line = clean(line)
    return line if len(line) <= MAX_COLS else line[: MAX_COLS - 1] + "…"


def wrap(text: str, color: tuple, width: int = MAX_COLS) -> list[tuple[str, tuple]]:
    """Wrap long real text onto several lines (no words changed)."""
    import textwrap

    return [(ln, color) for ln in textwrap.wrap(text, width)]


def scenes(r: dict) -> list[tuple[str, str, list[tuple[str, tuple]]]]:
    """(prompt, tool name, [(line, color)]) per scene, built only from real values."""
    out = []

    m = r["analyze_repo"]
    langs = ", ".join(f"{k} {v}" for k, v in list(m["languages"].items())[:3])
    lines = [
        (f"repo      {m['repo']} @ {m['commit'][:7]}", FG),
        (f"lines     {langs} …", FG),
        (f"packages  {', '.join(m['packages'])}", FG),
        (f"tests     {m['test_framework']}  ->  {m['test_command']}", GREEN),
        ("largest modules:", DIM),
    ]
    for mod in m["modules"][:5]:
        lines.append((f"  {mod['path']:<34} {mod['lines']:>4} lines", FG))
    out.append(("map this repo", "analyze_repo", lines))

    hs = r["find_hotspots"]
    files = hs["hotspots"]
    lines = [(f"{'#':<3}{'file':<34}{'score':>6}{'churn':>7}{'cx max':>8}", DIM)]
    for f in files[:5]:
        lines.append(
            (
                f"{f['rank']:<3}{f['file']:<34}{f['score']:>6.2f}{f['churn']:>7}{f['complexity_max']:>8}",
                FG,
            )
        )
    if files and files[0].get("top_functions"):
        fn = files[0]["top_functions"][0]
        lines.append((f"most complex in #1: {fn['name']}() line {fn['line']}, cx {fn['complexity']}", YELLOW))
    out.append(("where do bugs likely hide?", "find_hotspots", lines))

    pb = r["get_contribution_playbook"]
    lines = [(f"playbook for {pb['repo']} ({pb['default_branch']} @ {pb['commit'][:7]})", DIM)]
    for s in pb["summary"]:
        if not s.startswith("AI policy"):
            lines.append((f"• {s}", FG))
    ai = pb["ai_policy"]["status"]
    lines.append((f"AI policy: {ai}", RED if ai == "banned" else YELLOW))
    for q in pb["ai_policy"]["quotes"][:1]:
        lines += wrap(f'{q["source"]}: "{q["text"]}"', DIM)
    lines += wrap(pb["ai_policy"]["advice"], RED if ai == "banned" else YELLOW)
    out.append(("what does this project expect from contributors?", "get_contribution_playbook", lines))

    t = r["run_tests"]
    mode = r["sandbox_status"].get("mode", "?")
    counts = "  ".join(f"{k} {t[k]}" for k in ("passed", "failed", "errors", "skipped") if k in t)
    lines = [
        (f"sandbox   {mode}", DIM),
        (f"command   {t.get('command', '')}", FG),
        (f"commit    {str(t.get('commit', ''))[:7]}", FG),
        (counts, GREEN if not t.get("failed") else YELLOW),
    ]
    for s in t.get("next_steps", [])[:2]:
        lines.append((f"next: {s}", DIM))
    out.append(("run its tests in the sandbox", "run_tests", lines))

    if "explain_finding" in r:
        card = r["explain_finding"]["markdown"].splitlines()
        card = card[: card.index("## Why")] if "## Why" in card else card  # top of the card only
        lines = [(ln, CYAN if ln.startswith("#") else FG) for ln in card if ln.strip() and ln != "```"]
        lines = lines[: MAX_LINES - 1] + [("… (rest of the card trimmed)", DIM)]
        out.append(("run static analysis, explain the hit as a teaching card", "explain_finding", lines))
    return out


def render(results: Path, font_path: str) -> None:
    from PIL import Image, ImageDraw, ImageFont

    r = json.loads(results.read_text(encoding="utf-8"))
    font = ImageFont.truetype(font_path, 15)
    bold = ImageFont.truetype(font_path.replace(".ttf", "b.ttf"), 15) if "consola" in font_path else font
    lh = 22
    frames, durations = [], []

    def base(title: str):
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, W, 30], fill=(22, 27, 34))
        for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
            d.ellipse([14 + i * 20, 10, 26 + i * 20, 22], fill=c)
        d.text((80, 7), f"repoflow  ·  {title}", font=font, fill=DIM)
        return img, d

    for prompt, tool, lines in scenes(r):
        lines = [(cut(t), c) for t, c in lines[:MAX_LINES]]
        y0 = 30 + PAD
        # type the prompt in 3 chunks
        for k in (1, 2, 3):
            img, d = base(tool)
            d.text((PAD, y0), "> " + prompt[: len(prompt) * k // 3], font=bold, fill=BLUE)
            frames.append(img)
            durations.append(120)
        # reveal output in 3 steps, then hold
        for k in (1, 2, 3):
            img, d = base(tool)
            d.text((PAD, y0), "> " + prompt, font=bold, fill=BLUE)
            d.text((PAD, y0 + lh), f"  -> {tool}()", font=font, fill=DIM)
            for i, (text, color) in enumerate(lines[: len(lines) * k // 3]):
                d.text((PAD, y0 + lh * (i + 2) + 6), text, font=font, fill=color)
            frames.append(img)
            durations.append(150 if k < 3 else 2600)

    pal = [f.convert("P", palette=Image.ADAPTIVE, colors=32) for f in frames]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    pal[0].save(OUT, save_all=True, append_images=pal[1:], duration=durations, loop=0, optimize=True)
    print(
        f"wrote {OUT}  {OUT.stat().st_size / 1024:.0f} KB  {sum(durations) / 1000:.1f} s  {len(frames)} frames"
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run", action="store_true", help="run the tools and save raw results")
    ap.add_argument("--render", action="store_true", help="render the GIF from saved results")
    ap.add_argument("--results", type=Path, help="results JSON (default: <workspace>/demo_results.json)")
    ap.add_argument(
        "--font", default=os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", "consola.ttf")
    )
    a = ap.parse_args()
    if not (a.run or a.render):
        ap.error("pass --run, --render or both")
    if a.run:
        run()
    if a.render:
        render(a.results or results_path(), a.font)


if __name__ == "__main__":
    main()
