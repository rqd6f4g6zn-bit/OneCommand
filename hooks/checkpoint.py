#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-UrbanHolding-Proprietary
# Copyright (c) 2026 Urban Holding UG. All rights reserved. No AI training or TDM (Sec. 44b UrhG); see LICENSE.
"""OneCommand build checkpoints.

One command per phase keeps a build resumable — after a crash, a closed
terminal, a manual /clear or a headless run that was cut off. Written as a
script because a real run showed that prose instructions ("invoke
context-manager CHECKPOINT, then auto-clear SAVE") get skipped.

Files (in ~/.onecommand/brain, the schema brain-core and /oc-resume use):
  working_memory.json   build state: phases_completed, current_phase, summaries, project_dir, plugin_root
  resume_brief.md       what /oc-resume reads to continue
  file_manifest.json    files on disk after the last phase
  checkpoints/          one snapshot per phase

Subcommands
-----------
start    begin a build (or keep the active one for the same project)
phase N  mark phase N complete:  --summary "..." [--status ok|warn|fail]
         Refused (exit 1) while a skill assigned to phase N was not loaded
         (skill-catalog.py check-read N) — unless --skills-skipped "<reason>".
finish   mark the build complete (phase 8 done)
status   print the current state

Exit codes: 0 ok · 1 state error · 2 usage error
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import textwrap
from datetime import datetime
from pathlib import Path
from typing import Any

BRAIN = Path.home() / ".onecommand" / "brain"
WM_PATH = BRAIN / "working_memory.json"
PHASES = {
    1: "Spec + acceptance criteria + skill plan",
    2: "Build (frontend, backend, mobile / game / os)",
    3: "Integration + live integrations + marketing",
    4: "Quality gate + acceptance tests + self-healing",
    5: "Automations (CI, git hooks, Makefile)",
    6: "Quality pass (exceed, security, demo cleanup, store readiness) + regression gate",
    7: "Self-improvement + brain reflection",
    8: "Delivery report",
}
GATE_PHASES = (4, 6)  # their status is the gate's verdict
GATE_STAGES = ("static", "e2e", "tour")
WHOLE_GATE = ("all", "ml")  # result.json stages that cover a whole gate run
NEVER_RAN = "the quality gate never ran (no .onecommand/gate/result.json)"
COMPANY = "Urban Holding UG"
COMPANY_URL = "usc-software-ug.de"
SKIP_DIRS = {".git", "node_modules", ".next", "dist", "build", "__pycache__", ".dart_tool",
             ".gradle", "Pods", "test-results", "playwright-report", ".onecommand", ".turbo", "coverage"}


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


def load_wm() -> dict[str, Any] | None:
    try:
        data = json.loads(WM_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except FileNotFoundError:
        return None
    except ValueError as exc:
        raise SystemExit(f"[checkpoint] {WM_PATH} is not valid JSON: {exc}") from None


def read_spec(project: Path) -> dict[str, Any]:
    try:
        return json.loads((project / ".onecommand-spec.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def is_active(wm: dict[str, Any] | None) -> bool:
    return bool(wm) and not wm.get("finished_at") and 8 not in (wm.get("phases_completed") or [])


def new_wm(project: Path, oc_root: str | None) -> dict[str, Any]:
    spec = read_spec(project)
    now = datetime.now()
    return {
        "build_id": f"build_{now.strftime('%Y%m%d_%H%M%S')}",
        "project_name": spec.get("project_name", project.name),
        "app_type": spec.get("app_type", "unknown"),
        "features": spec.get("features", []),
        "started_at": now.isoformat(timespec="seconds"),
        "project_dir": str(project),
        "plugin_root": oc_root or "",
        "current_phase": 1,
        "phases_completed": [],
        "phase_summaries": {},
        "phase_status": {},
        "files_created": [],
        "errors_log": [],
        "decisions_made": {},
        "patterns_applied": [],
        "context_compression_count": 0,
    }


def manifest(project: Path) -> list[str]:
    files = []
    for root, dirs, names in os.walk(project):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for n in names:
            if not n.startswith("."):
                files.append(str(Path(root, n).relative_to(project)))
    return sorted(files)


def gate_line(project: Path) -> str:
    try:
        r = json.loads((project / ".onecommand" / "gate" / "result.json").read_text())
    except (OSError, ValueError):
        return "not run yet"
    acc = r.get("acceptance") or {}
    verdict = "PASSED" if r.get("passed") else ("N/A" if r.get("not_applicable") else "FAILED")
    extra = f", acceptance {acc.get('blocking_passed')}/{acc.get('blocking')}" if acc else ""
    failed = f", failing: {', '.join(r.get('failed_steps') or [])}" if not r.get("passed") else ""
    return f"{verdict} (stage {r.get('stage')}{extra}{failed})"


def resume_brief(wm: dict[str, Any], project: Path) -> str:
    done = sorted(wm.get("phases_completed") or [])
    nxt = wm.get("current_phase", 1)
    lines = [
        "# OneCommand — Resume Brief",
        f"**Generated:** {datetime.now().isoformat(timespec='seconds')}",
        f"**Build ID:** {wm.get('build_id')}",
        f"**Status:** {'complete' if nxt > 8 else f'Phase {max(done) if done else 0} complete — NEXT: Phase {nxt}'}",
        "",
        "## Project",
        f"- **Name:** {wm.get('project_name')}",
        f"- **Type:** {wm.get('app_type')}",
        f"- **Location (PROJECT_DIR):** {project}",
        f"- **Plugin root (OC_ROOT):** {wm.get('plugin_root') or 'resolve as in pre-flight step 4'}",
        f"- **Quality gate:** {gate_line(project)}",
        "",
        "## Completed Phases",
    ]
    for p in done:
        status = wm.get("phase_status", {}).get(str(p), "ok")
        mark = {"ok": "✅", "warn": "⚠️", "fail": "❌"}.get(status, "✅")
        lines.append(f"- {mark} **Phase {p}:** {wm.get('phase_summaries', {}).get(str(p), PHASES.get(p, ''))}")
    if nxt <= 8:
        lines += ["", f"## Remaining Phases (continue from Phase {nxt})"]
        lines += [f"- ⏳ **Phase {p}:** {PHASES[p]}" for p in range(nxt, 9)]
    progress = wm.get("phase_in_progress") or {}
    if nxt <= 8 and progress.get("n") == nxt:
        touched = touched_since(project, progress.get("started_at", ""))
        if touched:
            lines += ["", f"## Phase {nxt} was interrupted — these files were written after it began",
                      "They may be half-finished. Open each one before relying on it: complete it or rewrite it.",
                      "A file that exists is not a file that is done."]
            lines += [f"- `{f}`" for f in touched]
    lines += [
        "",
        "## Rules for the resumed run",
        "- Do not repeat completed phases. Files from completed phases stay as they are (see file_manifest.json).",
        "- Files of the interrupted phase (listed above, if any) are checked and finished, never skipped unseen.",
        "- Read `.onecommand-spec.json` and `.onecommand/skill-plan.md` in PROJECT_DIR before continuing.",
        "- Dispatch phase agents in the foreground (`run_in_background: false`) and checkpoint after each phase.",
    ]
    return "\n".join(lines) + "\n"


def state_dir(project: Path) -> Path:
    """Per-project copy of the build state. ~/.onecommand/brain only holds the build that ran last,
    so a second build used to wipe the resume point of the first."""
    return project / ".onecommand" / "build-state"


def load_project_wm(project: Path) -> dict[str, Any] | None:
    try:
        data = json.loads((state_dir(project) / "working_memory.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def touched_since(project: Path, since_iso: str, limit: int = 40) -> list[str]:
    """Files written since a phase began — after a crash they may be half-finished."""
    try:
        since = datetime.fromisoformat(since_iso).timestamp()
    except (TypeError, ValueError):
        return []
    out = []
    for rel in manifest(project):
        try:
            if (project / rel).stat().st_mtime >= since:
                out.append(rel)
        except OSError:
            continue
    return out[:limit]


def persist(wm: dict[str, Any], project: Path, label: str) -> None:
    files = manifest(project)
    wm["files_created"] = files[:2000]
    wm["updated_at"] = datetime.now().isoformat(timespec="seconds")
    brief = resume_brief(wm, project)
    write_json(WM_PATH, wm)
    write_json(BRAIN / "file_manifest.json", {"files": files, "count": len(files), "project_dir": str(project)})
    (BRAIN / "resume_brief.md").write_text(brief, encoding="utf-8")
    write_json(BRAIN / "checkpoints" / f"{wm['build_id']}-{label}.json", wm)
    try:  # the project keeps its own copy, so another build cannot overwrite this one's resume point
        write_json(state_dir(project) / "working_memory.json", wm)
        (state_dir(project) / "resume_brief.md").write_text(brief, encoding="utf-8")
    except OSError as exc:
        print(f"[checkpoint] note: could not write the project copy of the build state ({exc})")


# ─── commands ─────────────────────────────────────────────────────────────────

def project_of(args: argparse.Namespace) -> Path:
    return Path(args.project_dir).expanduser().resolve()


def cmd_start(args: argparse.Namespace) -> int:
    project = project_of(args)
    wm = load_wm()
    if is_active(wm) and Path(wm.get("project_dir", "")) == project and not args.new:
        if args.oc_root and not wm.get("plugin_root"):
            wm["plugin_root"] = args.oc_root
        persist(wm, project, "start")
        print(f"[checkpoint] continuing build {wm['build_id']} — next phase {wm['current_phase']}")
        return 0
    own = load_project_wm(project)
    if is_active(own) and not args.new:
        if args.oc_root:
            own["plugin_root"] = args.oc_root
        persist(own, project, "start")
        print(f"[checkpoint] continuing build {own['build_id']} from this project's saved state — "
              f"next phase {own['current_phase']}")
        return 0
    if is_active(wm) and Path(wm.get("project_dir", "")) != project:
        print(f"[checkpoint] note: the unfinished build {wm.get('build_id')} in {wm.get('project_dir')} stays "
              f"resumable — run /oc-resume inside that folder")
    wm = new_wm(project, args.oc_root)
    wm["phase_in_progress"] = {"n": 1, "started_at": wm["started_at"]}
    prompt_file = getattr(args, "prompt_file", None)
    if prompt_file:
        try:
            wm["prompt"] = Path(prompt_file).expanduser().read_text(encoding="utf-8").strip()
        except OSError as exc:
            print(f"[checkpoint] note: prompt file not readable ({exc})")
    persist(wm, project, "start")
    print(f"[checkpoint] build {wm['build_id']} started for {wm['project_name']} in {project}")
    return 0


def skills_loaded(project: Path, n: int) -> tuple[bool, str]:
    """skill-catalog.py check-read N — only when the build has a skill catalog."""
    if not (project / ".onecommand" / "skills-catalog.json").exists():
        return True, ""
    import subprocess
    script = Path(__file__).resolve().parent / "skill-catalog.py"
    r = subprocess.run([sys.executable, str(script), "--project-dir", str(project), "check-read", str(n)],
                       capture_output=True, text=True)
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def cmd_phase(args: argparse.Namespace) -> int:
    project = project_of(args)
    ok, report = skills_loaded(project, args.n)
    if not ok and not args.skills_skipped:
        print(report)
        print(f"[checkpoint] ✗ Phase {args.n} NOT saved — the skills above were assigned but never loaded. "
              "Re-dispatch the owning agent to load and apply them, then run this checkpoint again "
              "(or pass --skills-skipped \"<reason>\" if a skill truly does not apply).")
        return 1
    wm = load_wm()
    if not is_active(wm) or Path(wm.get("project_dir", "")) != project:
        wm = new_wm(project, args.oc_root)  # robust: a forgotten `start` must not lose the checkpoint
    if args.oc_root:
        wm["plugin_root"] = args.oc_root
    spec = read_spec(project)
    for key in ("project_name", "app_type", "features"):
        if spec.get(key) and wm.get(key) in (None, "unknown", [], project.name):
            wm[key] = spec[key]
    done = set(wm.get("phases_completed") or [])
    done.update(range(1, args.n))  # phases before N are complete by definition
    done.add(args.n)
    wm["phases_completed"] = sorted(done)
    wm["current_phase"] = args.n + 1
    status = args.status
    if args.n in GATE_PHASES and status == "ok":
        verified, reasons = verdict_of(project)
        if not verified and reasons != [NEVER_RAN]:  # the gate decides, not the wording of the agent that ran it
            status = "fail"
            print(f"[checkpoint] ⚠ Phase {args.n} recorded as FAILED, not ok — {'; '.join(reasons)}")
    wm.setdefault("phase_summaries", {})[str(args.n)] = args.summary
    wm.setdefault("phase_status", {})[str(args.n)] = status
    args.status = status
    wm["phase_in_progress"] = ({"n": args.n + 1, "started_at": datetime.now().isoformat(timespec="seconds")}
                               if args.n < 8 else {})
    if not ok:
        wm.setdefault("skills_skipped", {})[str(args.n)] = args.skills_skipped
    if args.n == 8:
        wm["finished_at"] = datetime.now().isoformat(timespec="seconds")
    persist(wm, project, f"phase{args.n}")
    nxt = "build complete" if args.n == 8 else f"next: Phase {args.n + 1}"
    print(f"[checkpoint] ✓ Phase {args.n} saved ({args.status}) — {nxt} · resumable with /oc-resume")
    return 0


def cmd_finish(args: argparse.Namespace) -> int:
    args.n, args.status = 8, args.status or "ok"
    args.skills_skipped = getattr(args, "skills_skipped", None)
    args.summary = args.summary or "Delivery report written"
    return cmd_phase(args)


def screenshots_fingerprint(shots: list[Path]) -> str:
    """Same fingerprint as hooks/design-review.py: names and bytes of the tour screenshots."""
    import hashlib
    h = hashlib.sha256()
    for p in shots:
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def verdict_of(project: Path) -> tuple[bool, list[str]]:
    """Is the build verified? Gate passed (or not applicable) and the screenshot review is complete."""
    reasons: list[str] = []
    try:
        r = json.loads((project / ".onecommand" / "gate" / "result.json").read_text())
    except (OSError, ValueError):
        return False, [NEVER_RAN]
    if not r.get("passed") and not r.get("not_applicable"):
        acc = r.get("acceptance") or {}
        failing = ", ".join(r.get("failed_steps") or []) or "unknown step"
        extra = f", {acc.get('blocking_passed')}/{acc.get('blocking')} must-criteria" if acc else ""
        reasons.append(f"quality gate FAILED at: {failing}{extra}")
    elif not r.get("not_applicable"):
        # result.json is the LAST run and may cover one stage only (a tour re-run after a UI fix).
        # "Verified" needs every stage: the per-stage record, or one run of the whole gate.
        try:
            stages = json.loads((project / ".onecommand" / "gate" / "stages.json").read_text())
        except (OSError, ValueError):
            stages = None
        if stages is not None:
            open_stages = [f"{s} ({'failed' if s in stages else 'never ran'})" for s in GATE_STAGES
                           if not (stages.get(s) or {}).get("passed")]
            if open_stages:
                reasons.append(f"gate stage(s) not passed: {', '.join(open_stages)}")
        elif r.get("stage") not in WHOLE_GATE:
            reasons.append(f"only the gate stage '{r.get('stage')}' ran — run the whole gate (--stage all)")
    review = project / ".onecommand" / "tour" / "review.md"
    if review.exists():
        text = review.read_text(encoding="utf-8", errors="replace")
        open_items = text.count("- [ ] ")
        if open_items:
            reasons.append(f"screenshot review open: {open_items} screenshot(s) not reviewed")
    # Independent design review: required once it was prepared (web builds with tour screenshots).
    review_dir = project / ".onecommand" / "design-review"
    tour_dir = project / ".onecommand" / "tour"
    shots = sorted(tour_dir.glob("*.png")) if tour_dir.is_dir() else []
    # Required whenever the tour produced screenshots — not only when someone remembered to prepare it —
    # and only a review of the CURRENT screenshots counts.
    if shots or (review_dir / "packet.json").exists():
        try:
            design = json.loads((review_dir / "verdict.json").read_text())
        except (OSError, ValueError):
            design = None
        if design is None:
            reasons.append("independent design review not done")
        elif shots and design.get("fingerprint") != screenshots_fingerprint(shots):
            reasons.append("design review is older than the current screenshots")
        elif not design.get("passed"):
            reasons.append(f"design review not passed ({design.get('score')}/100)")
    return not reasons, reasons


def cmd_verdict(args: argparse.Namespace) -> int:
    """The closing banner. It says "complete" only for a verified build."""
    project = project_of(args)
    verified, reasons = verdict_of(project)
    width = 62
    row = lambda text: "|" + text.center(width)[:width] + "|"  # noqa: E731
    bar = "+" + "=" * width + "+"
    fence = "`" * 3
    head = "✅ OneCommand — Build Complete · verified" if verified else "⚠️ OneCommand — Build finished · NOT VERIFIED"
    lines = [fence, bar, row(head), bar]
    if not verified:
        for reason in reasons:
            lines += [row(part) for part in textwrap.wrap(reason, width - 4)]
        lines += [row("Details: ONECOMMAND-DELIVERY.md · .onecommand/gate/errors.txt"),
                  row("Continue: /oc-resume (repairs and re-runs the gate)"), bar]
    lines += [row("OneCommand — Built by " + COMPANY), row(f"Copyright © {datetime.now().year} {COMPANY}"),
              row("Alle Rechte vorbehalten · All rights reserved"), row(f">> {COMPANY_URL} <<"), bar, fence,
              f"[>> {COMPANY_URL} <<](https://{COMPANY_URL})"]
    print("\n".join(lines))
    return 0 if verified else 1


def cmd_resume(args: argparse.Namespace) -> int:
    """Which build continues here? This project's own saved state wins over the global "last build"."""
    project = project_of(args)
    own, last = load_project_wm(project), load_wm()
    wm = own if is_active(own) else None
    if wm is not None:
        # The state file travels with the folder: after a move or rename the folder we are in is the
        # project, whatever path was stored when the build started.
        wm["project_dir"] = str(project)
    if wm is None and is_active(last) and (last.get("phases_completed") or last.get("phase_in_progress")):
        wm = last
    if wm is None:
        print("STATUS: no_active_build")
        return 0
    target = Path(wm.get("project_dir") or project)
    if not target.is_dir():
        print(f"STATUS: error — the project folder of build {wm.get('build_id')} no longer exists: {target}")
        return 1
    persist(wm, target, "resume")
    print(f"STATUS: resume phase={wm.get('current_phase', 1)}")
    print(f"PROJECT: {wm.get('project_name', '?')} ({wm.get('app_type', '?')})")
    print(f"PHASES_DONE: {wm.get('phases_completed', [])}")
    print(f"BUILD_ID: {wm.get('build_id', '?')}")
    print(f"PROJECT_DIR: {target}")
    print(f"OC_ROOT: {wm.get('plugin_root') or ''}")
    progress = wm.get("phase_in_progress") or {}
    touched = touched_since(target, progress.get("started_at", "")) if progress.get("n") == wm.get("current_phase") else []
    print(f"INTERRUPTED_FILES: {len(touched)}" + (f" — check them before continuing: {', '.join(touched[:12])}" if touched else ""))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    wm = load_wm()
    if not wm:
        print("[checkpoint] no build recorded")
        return 0
    state = "active" if is_active(wm) else "finished"
    print(f"[checkpoint] {wm.get('build_id')} · {wm.get('project_name')} · {state} · "
          f"done {wm.get('phases_completed')} · next {wm.get('current_phase')} · {wm.get('project_dir')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project-dir", default=".")
    parser.add_argument("--oc-root", help="plugin root, stored for /oc-resume")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("start", help="begin (or continue) a build")
    p.add_argument("--new", action="store_true", help="always start a new build")
    p.add_argument("--prompt-file", help="file holding the user's prompt verbatim; stored with the build")
    p.set_defaults(func=cmd_start)

    p = sub.add_parser("resume", help="find the build to continue here and make it the active one")
    p.set_defaults(func=cmd_resume)

    p = sub.add_parser("verdict", help="print the closing banner: complete only when the gate verified the build")
    p.set_defaults(func=cmd_verdict)

    p = sub.add_parser("phase", help="mark a phase complete")
    p.add_argument("n", type=int, choices=list(PHASES))
    p.add_argument("--summary", required=True)
    p.add_argument("--status", choices=("ok", "warn", "fail"), default="ok")
    p.add_argument("--skills-skipped", help="save although check-read fails; the reason is recorded")
    p.set_defaults(func=cmd_phase)

    p = sub.add_parser("finish", help="mark the build complete")
    p.add_argument("--summary")
    p.add_argument("--status", choices=("ok", "warn", "fail"))
    p.set_defaults(func=cmd_finish)

    p = sub.add_parser("status", help="print the current state")
    p.set_defaults(func=cmd_status)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SystemExit as exc:
        if isinstance(exc.code, str):
            print(exc.code, file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
