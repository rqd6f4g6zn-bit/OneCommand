#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-UrbanHolding-Proprietary
# Copyright (c) 2026 Urban Holding UG. All rights reserved. No AI training or TDM (Sec. 44b UrhG); see LICENSE.
"""OneCommand independent design review.

The agent that built a page is the worst judge of it: it knows what it meant to build and sees
that instead of the screenshot. So the look of a build is judged by a second reviewer with a
fresh context that gets only the design brief and the screenshots of the UI tour — no code, no
build history — and scores a fixed rubric. The script, not the reviewer, computes the verdict.

Subcommands
-----------
prepare   Write .onecommand/design-review/packet.md (brief, screenshots, rubric, the exact
          result format) from the latest UI tour. Dispatch a fresh subagent with only this file.
check     Validate .onecommand/design-review/result.json written by the reviewer and compute the
          score: every screenshot looked at, every rubric item scored 0–4 with evidence that
          names a screenshot, weak items with a concrete fix, three improvements named, and the
          review must belong to the current screenshots. Fails below --min-score (default 70)
          or when any item scores 0 or 1.
status    One line for the delivery report and the benchmark.

Exit codes: 0 ok · 1 review missing, invalid or below the bar · 2 usage or input error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RUBRIC: list[tuple[str, str, str]] = [
    ("identity", "Brand identity",
     "With the logo covered, the brand is still recognisable: palette, typefaces and the signature element of the brief are visible."),
    ("hierarchy", "Hierarchy",
     "On every screen the first glance lands on the most important thing; one clear primary action."),
    ("typography", "Typography",
     "A deliberate type scale, comfortable line lengths, consistent weights; no fallback or system fonts."),
    ("spacing", "Spacing and alignment",
     "Even rhythm, aligned edges, no cramped corners and no accidental empty areas."),
    ("colour", "Colour and contrast",
     "Text is easy to read, the accent is used sparingly, states (hover, active, error, disabled) are distinguishable."),
    ("consistency", "Component consistency",
     "Buttons, inputs, tables, cards and badges look like one system on every screen."),
    ("content", "Content",
     "Believable data in the UI's language; no lorem ipsum, placeholder images, raw IDs, ISO dates or code values."),
    ("mobile", "Phone",
     "Phone screenshots are usable: nothing overflows, navigation reachable, tap targets large enough, tables readable."),
    ("polish", "Finish",
     "Nothing looks unfinished: empty states, icons, borders, shadows and details are resolved."),
    ("distinct", "Distinctiveness",
     "The product would not be mistaken for a stock admin template or a default component library."),
]
SCALE = "0 = broken · 1 = poor · 2 = acceptable with clear weaknesses · 3 = good · 4 = excellent, nothing to add"
MIN_EVIDENCE = 25


def review_dir(project: Path) -> Path:
    return project / ".onecommand" / "design-review"


def write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".dr-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.replace(tmp, path)


def screenshots(project: Path) -> list[Path]:
    tour = project / ".onecommand" / "tour"
    return sorted(tour.glob("*.png")) if tour.is_dir() else []


def fingerprint(shots: list[Path]) -> str:
    h = hashlib.sha256()
    for p in shots:
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError as exc:
        raise SystemExit(f"[design-review] {path} is not valid JSON: {exc}") from None


# ─── prepare ──────────────────────────────────────────────────────────────────

def cmd_prepare(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    shots = screenshots(project)
    if not shots:
        print("[design-review] no screenshots in .onecommand/tour — run the UI tour first "
              "(quality-gate.sh --stage tour)")
        return 1
    brief_path = project / ".onecommand" / "design.md"
    brief = brief_path.read_text(encoding="utf-8", errors="replace").strip() if brief_path.exists() else ""
    out = review_dir(project)
    stamp = fingerprint(shots)
    template = {
        "reviewer": "independent",
        "screenshots_seen": [p.name for p in shots],
        "items": {key: {"score": None, "evidence": "", "screenshots": [], "fix": ""} for key, _, _ in RUBRIC},
        "improvements": ["", "", ""],
    }
    lines = [
        "# Independent design review",
        "",
        "You are a senior product designer reviewing a product you did not build. You have this file and the",
        "screenshots — nothing else. **Do not open the source code, the spec or any other project file**: a user",
        "sees only the screen, and so do you. Judge what is in the pictures, not what was probably intended.",
        "",
        "## How to review",
        "",
        "1. Open **every** screenshot listed below with the Read tool, desktop and phone.",
        "2. Compare what you see with the design brief. A line of the brief that is not visible is a finding.",
        "3. Score each rubric item from 0 to 4. Be the customer's advocate: 4 means nothing to add, and is rare.",
        f"   Scale: {SCALE}.",
        "4. For every item write `evidence`: what you saw, and in which screenshot(s) (file names in `screenshots`).",
        "   Items scored 0–2 need a `fix`: the concrete change, e.g. \"table header: 12 px uppercase is unreadable",
        "   on the phone — use 14 px sentence case\".",
        "5. Name the three improvements with the largest effect in `improvements`, most important first — also",
        "   for a good design.",
        f"6. Write your result to `{out / 'result.json'}` in exactly the format at the end of this file.",
        "   Do not compute a total and do not write a verdict: the check script does both.",
        "",
        "## Design brief (.onecommand/design.md)",
        "",
        brief or "_No design brief was written. That alone caps `identity` at 1: there is nothing the design can be held to._",
        "",
        "## Screenshots",
        "",
    ]
    lines += [f"- `{p}`" for p in shots]
    lines += ["", "## Rubric", "", "| Key | Item | What 4 looks like |", "|---|---|---|"]
    lines += [f"| `{key}` | {title} | {desc} |" for key, title, desc in RUBRIC]
    lines += ["", "## Result format", "", "```json", json.dumps(template, indent=2, ensure_ascii=False), "```", ""]
    write_atomic(out / "packet.md", "\n".join(lines))
    write_atomic(out / "packet.json", json.dumps({"fingerprint": stamp, "screenshots": [p.name for p in shots],
                                                  "prepared_at": datetime.now(timezone.utc).isoformat(timespec="seconds")},
                                                 indent=2) + "\n")
    stale = out / "result.json"
    previous = read_json(stale) if stale.exists() else None
    if previous is not None and (read_json(out / "verdict.json") or {}).get("fingerprint") != stamp:
        stale.unlink()  # the screenshots changed: the old review no longer describes this build
        (out / "verdict.json").unlink(missing_ok=True)
        print("[design-review] the screenshots changed since the last review — it was discarded")
    print(f"[design-review] packet ready: {out / 'packet.md'} ({len(shots)} screenshots)")
    print("Dispatch a fresh general-purpose subagent with only this task: "
          f"\"Read {out / 'packet.md'} and follow it exactly.\" Then run: design-review.py check")
    return 0


# ─── check ────────────────────────────────────────────────────────────────────

def evaluate(result: Any, shots: list[str], min_score: int) -> dict[str, Any]:
    errors: list[str] = []
    findings: list[dict[str, Any]] = []
    scores: dict[str, int] = {}
    if not isinstance(result, dict):
        return {"valid": False, "errors": ["result.json must be a JSON object in the packet's format"], "passed": False}
    seen = set(result.get("screenshots_seen") or [])
    missing = [s for s in shots if s not in seen]
    if missing:
        errors.append(f"{len(missing)} screenshot(s) not reviewed: {', '.join(missing[:8])}")
    items = result.get("items") if isinstance(result.get("items"), dict) else {}
    cited: set[str] = set()
    for key, title, _ in RUBRIC:
        item = items.get(key)
        if not isinstance(item, dict):
            errors.append(f"{key}: missing")
            continue
        score = item.get("score")
        if not isinstance(score, int) or isinstance(score, bool) or not 0 <= score <= 4:
            errors.append(f"{key}: score must be a whole number from 0 to 4")
            continue
        evidence = str(item.get("evidence") or "").strip()
        refs = [r for r in item.get("screenshots") or [] if isinstance(r, str)]
        unknown = [r for r in refs if r not in shots]
        if len(evidence) < MIN_EVIDENCE:
            errors.append(f"{key}: evidence too short — say what you saw")
        if not refs or unknown:
            errors.append(f"{key}: name the screenshot(s) the score is based on"
                          + (f" (unknown: {', '.join(unknown[:3])})" if unknown else ""))
        fix = str(item.get("fix") or "").strip()
        if score <= 2 and len(fix) < 15:
            errors.append(f"{key}: a score of {score} needs a concrete fix")
        scores[key] = score
        cited.update(refs)
        if score <= 2:
            findings.append({"item": key, "title": title, "score": score, "evidence": evidence, "fix": fix,
                             "screenshots": refs})
    improvements = [str(i).strip() for i in result.get("improvements") or [] if str(i).strip()]
    if len(improvements) < 3:
        errors.append("name three improvements, most important first")
    if len(scores) == len(RUBRIC) and all(v == 4 for v in scores.values()):
        errors.append("every item scored 4 — a review that finds nothing was not a review; look again and "
                      "score the weakest areas honestly")
    if shots and len(cited) < min(len(shots), 2):
        errors.append("the evidence cites fewer than two different screenshots")
    if any(n.endswith(("mobile.png",)) or "-mobile-" in n for n in shots) and "mobile" in scores:
        mobile_refs = [r for r in (items.get("mobile") or {}).get("screenshots") or [] if "mobile" in str(r)]
        if not mobile_refs:
            errors.append("mobile: base the phone score on a phone screenshot")

    total = round(sum(scores.values()) / (4 * len(RUBRIC)) * 100) if len(scores) == len(RUBRIC) else None
    blocking = [f for f in findings if f["score"] <= 1]
    passed = not errors and total is not None and total >= min_score and not blocking
    return {"valid": not errors, "errors": errors, "score": total, "min_score": min_score, "scores": scores,
            "findings": sorted(findings, key=lambda f: f["score"]), "blocking": [f["item"] for f in blocking],
            "improvements": improvements[:3], "passed": passed}


def cmd_check(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    out = review_dir(project)
    shots = screenshots(project)
    packet = read_json(out / "packet.json")
    if packet is None:
        print("[design-review] no review prepared — run: design-review.py prepare")
        return 1
    stamp = fingerprint(shots)
    if packet.get("fingerprint") != stamp:
        print("[design-review] the screenshots changed after the packet was written (the tour ran again) — "
              "run prepare and review the current screenshots")
        return 1
    result = read_json(out / "result.json")
    if result is None:
        print(f"[design-review] no result yet — the reviewer must write {out / 'result.json'}")
        return 1
    verdict = evaluate(result, [p.name for p in shots], args.min_score)
    verdict.update(version=1, fingerprint=stamp, checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    write_atomic(out / "verdict.json", json.dumps(verdict, indent=2, ensure_ascii=False) + "\n")
    for e in verdict["errors"]:
        print(f"  ✗ review incomplete — {e}")
    if not verdict["valid"]:
        print("[design-review] the review does not meet the format — send the reviewer back with these points")
        return 1
    for f in verdict["findings"]:
        mark = "✗" if f["score"] <= 1 else "⚠"
        print(f"  {mark} {f['title']} {f['score']}/4 — {f['evidence']}\n      fix: {f['fix']} ({', '.join(f['screenshots'][:3])})")
    md = [f"# Design review — {verdict['score']}/100 ({'passed' if verdict['passed'] else 'below the bar'})", "",
          "| Item | Score |", "|---|---|"]
    md += [f"| {title} | {verdict['scores'][key]}/4 |" for key, title, _ in RUBRIC]
    md += ["", "## Findings to fix", ""] + ([f"- **{f['title']} ({f['score']}/4):** {f['evidence']} → {f['fix']}"
                                             for f in verdict["findings"]] or ["- none"])
    md += ["", "## Largest improvements", ""] + [f"{i}. {text}" for i, text in enumerate(verdict["improvements"], 1)]
    write_atomic(out / "review.md", "\n".join(md) + "\n")
    if verdict["passed"]:
        print(f"[design-review] PASSED — {verdict['score']}/100 (bar {args.min_score}), "
              f"{len(verdict['findings'])} weaker item(s) noted in {out / 'review.md'}")
        return 0
    why = (f"item(s) scored 0–1: {', '.join(verdict['blocking'])}" if verdict["blocking"]
           else f"{verdict['score']}/100 is below the bar of {args.min_score}")
    print(f"[design-review] NOT PASSED — {why}. Hand the findings above to the frontend agent, fix them in the "
          f"shared components and tokens first, re-run the tour, then prepare and review again (max 2 rounds).")
    return 1


def cmd_status(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    out = review_dir(project)
    verdict = read_json(out / "verdict.json")
    if not (out / "packet.json").exists():
        print("[design-review] not prepared")
        return 1
    if verdict is None or verdict.get("fingerprint") != fingerprint(screenshots(project)):
        print("[design-review] pending — the current screenshots have not been reviewed")
        return 1
    print(f"[design-review] {'PASSED' if verdict.get('passed') else 'NOT PASSED'} — {verdict.get('score')}/100, "
          f"{len(verdict.get('findings') or [])} finding(s)")
    return 0 if verdict.get("passed") else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project-dir", default=".")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prepare", help="write the review packet from the latest UI tour").set_defaults(func=cmd_prepare)
    p = sub.add_parser("check", help="validate the reviewer's result and compute the verdict")
    p.add_argument("--min-score", type=int, default=int(os.environ.get("OC_DESIGN_MIN_SCORE", "70")))
    p.set_defaults(func=cmd_check)
    sub.add_parser("status", help="one-line state of the review").set_defaults(func=cmd_status)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SystemExit as exc:
        if isinstance(exc.code, str):
            print(exc.code, file=sys.stderr)
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())
