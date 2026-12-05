"""hooks/checkpoint.py — resumable build state, compatible with /oc-resume."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import py, write_json


def cp(home: Path, project: Path, *args: str):
    return py("checkpoint.py", "--project-dir", str(project), *args, env={"HOME": str(home)})


def wm(home: Path) -> dict:
    return json.loads((home / ".onecommand" / "brain" / "working_memory.json").read_text())


def make_project(tmp_path: Path) -> Path:
    p = tmp_path / "Notes"
    (p / "src").mkdir(parents=True)
    (p / "src" / "app.ts").write_text("x")
    (p / "node_modules" / "dep").mkdir(parents=True)
    (p / "node_modules" / "dep" / "index.js").write_text("x")
    write_json(p / ".onecommand-spec.json", {"project_name": "Notes", "app_type": "web-app", "features": ["auth"]})
    return p


def test_start_then_phases_produce_resumable_state(tmp_path, home):
    project = make_project(tmp_path)
    assert cp(home, project, "--oc-root", "/opt/oc", "start").returncode == 0
    state = wm(home)
    assert state["project_name"] == "Notes" and state["current_phase"] == 1
    assert state["plugin_root"] == "/opt/oc" and state["project_dir"] == str(project.resolve())

    out = cp(home, project, "phase", "1", "--summary", "Spec: Notes, 18 criteria")
    assert out.returncode == 0 and "Phase 1 saved" in out.stdout
    cp(home, project, "phase", "2", "--summary", "12 pages", "--status", "warn")
    state = wm(home)
    assert state["phases_completed"] == [1, 2] and state["current_phase"] == 3
    assert state["phase_status"]["2"] == "warn"

    brain = home / ".onecommand" / "brain"
    brief = (brain / "resume_brief.md").read_text()
    assert "NEXT: Phase 3" in brief and "Spec: Notes, 18 criteria" in brief and "⚠️ **Phase 2:**" in brief
    manifest = json.loads((brain / "file_manifest.json").read_text())
    assert manifest["files"] == ["src/app.ts"]  # node_modules and dot-files excluded
    assert any(p.name.endswith("-phase2.json") for p in (brain / "checkpoints").iterdir())


def test_phase_without_start_still_checkpoints(tmp_path, home):
    project = make_project(tmp_path)
    assert cp(home, project, "--oc-root", "/opt/oc", "phase", "3", "--summary", "integration").returncode == 0
    state = wm(home)
    assert state["phases_completed"] == [1, 2, 3] and state["current_phase"] == 4
    assert state["project_name"] == "Notes"


def test_start_continues_an_active_build_for_the_same_project(tmp_path, home):
    project = make_project(tmp_path)
    cp(home, project, "start")
    cp(home, project, "phase", "1", "--summary", "spec")
    build_id = wm(home)["build_id"]
    out = cp(home, project, "start")
    assert "continuing build" in out.stdout
    assert wm(home)["build_id"] == build_id and wm(home)["current_phase"] == 2


def test_finish_marks_build_complete(tmp_path, home):
    project = make_project(tmp_path)
    cp(home, project, "start")
    cp(home, project, "finish")
    state = wm(home)
    assert 8 in state["phases_completed"] and state["finished_at"]
    assert "complete" in (home / ".onecommand" / "brain" / "resume_brief.md").read_text()
    assert "finished" in cp(home, project, "status").stdout


def test_gate_result_appears_in_resume_brief(tmp_path, home):
    project = make_project(tmp_path)
    write_json(project / ".onecommand" / "gate" / "result.json", {
        "passed": False, "stage": "e2e", "failed_steps": ["e2e", "acceptance"],
        "acceptance": {"blocking_passed": 11, "blocking": 18}})
    cp(home, project, "phase", "4", "--summary", "gate failed", "--status", "warn")
    brief = (home / ".onecommand" / "brain" / "resume_brief.md").read_text()
    assert "FAILED (stage e2e, acceptance 11/18, failing: e2e, acceptance)" in brief


def test_corrupt_working_memory_is_reported(tmp_path, home):
    project = make_project(tmp_path)
    (home / ".onecommand" / "brain").mkdir(parents=True)
    (home / ".onecommand" / "brain" / "working_memory.json").write_text("{")
    out = cp(home, project, "status")
    assert out.returncode == 1 and "not valid JSON" in out.stderr


def test_phase_checkpoint_is_refused_while_assigned_skills_were_not_loaded(tmp_path, home):
    from conftest import REPO
    project = make_project(tmp_path)
    write_json(project / ".onecommand-spec.json", {"project_name": "Notes", "app_type": "web-app", "build_targets": ["web"]})
    cat = lambda *a: py("skill-catalog.py", "--project-dir", str(project), *a)  # noqa: E731
    cat("scan", "--oc-root", str(REPO), "--home", str(home))
    assert cat("check").returncode == 0
    r = cp(home, project, "phase", "2", "--summary", "built")
    assert r.returncode == 1 and "NOT saved" in r.stdout and "oc-frontend-design" in r.stdout
    assert not (home / ".onecommand" / "brain" / "working_memory.json").exists()
    for name in ("oc-frontend-design", "oc-ui-ux", "emil", "unslop", "21st-components", "collab-protocol",
                 "emil/emil-design-eng", "emil/animate", "emil/mobile-native", "craft", "craft/design"):
        cat("read", name, "--phase", "2")
    assert cp(home, project, "phase", "2", "--summary", "built").returncode == 0
    r = cp(home, project, "phase", "3", "--summary", "x", "--skills-skipped", "no marketing in a demo")
    assert r.returncode == 0 and wm(home)["skills_skipped"]["3"] == "no marketing in a demo"


def test_a_second_build_does_not_take_the_first_ones_resume_point(tmp_path, home):
    first = make_project(tmp_path)
    second = tmp_path / "Shop"
    second.mkdir()
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("Max' \"Café\" für 5 $ `x`")
    cp(home, first, "start", "--prompt-file", str(prompt))
    cp(home, first, "phase", "1", "--summary", "spec")
    assert wm(home)["prompt"] == "Max' \"Café\" für 5 $ `x`"  # stored verbatim, never through a shell
    out = cp(home, second, "start")
    assert "stays resumable" in out.stdout and wm(home)["project_dir"] == str(second.resolve())

    out = cp(home, first, "resume")
    assert "STATUS: resume phase=2" in out.stdout and f"PROJECT_DIR: {first.resolve()}" in out.stdout
    assert wm(home)["project_dir"] == str(first.resolve())  # the first build is the active one again
    assert "continuing build" in cp(home, first, "start").stdout
    assert cp(home, tmp_path, "resume").stdout.startswith("STATUS: resume")  # elsewhere: the last active build
    cp(home, first, "finish")
    cp(home, second, "finish")
    assert "STATUS: no_active_build" in cp(home, first, "resume").stdout


def test_files_of_an_interrupted_phase_are_listed_for_checking(tmp_path, home):
    import os
    import time
    project = make_project(tmp_path)
    cp(home, project, "start")
    old = time.time() - 3600
    os.utime(project / "src" / "app.ts", (old, old))
    cp(home, project, "phase", "1", "--summary", "spec")
    (project / "src" / "half.ts").write_text("export function sav")
    future = time.time() + 5
    os.utime(project / "src" / "half.ts", (future, future))
    out = cp(home, project, "resume")
    assert "INTERRUPTED_FILES: 1" in out.stdout and "src/half.ts" in out.stdout and "app.ts" not in out.stdout
    brief = (project / ".onecommand" / "build-state" / "resume_brief.md").read_text()
    assert "Phase 2 was interrupted" in brief and "`src/half.ts`" in brief


def test_gate_phases_take_their_status_from_the_gate_and_the_banner_is_honest(tmp_path, home):
    project = make_project(tmp_path)
    cp(home, project, "start")
    gate = project / ".onecommand" / "gate" / "result.json"
    out = cp(home, project, "phase", "4", "--summary", "all good")  # no gate result: nothing to contradict
    assert wm(home)["phase_status"]["4"] == "ok"
    banner = cp(home, project, "verdict")
    assert banner.returncode == 1 and "NOT VERIFIED" in banner.stdout and "never ran" in banner.stdout

    write_json(gate, {"passed": False, "stage": "e2e", "failed_steps": ["acceptance"],
                      "acceptance": {"blocking": 5, "blocking_passed": 3}})
    out = cp(home, project, "phase", "4", "--summary", "all good", "--status", "ok")
    assert "recorded as FAILED" in out.stdout and wm(home)["phase_status"]["4"] == "fail"
    banner = cp(home, project, "verdict")
    assert banner.returncode == 1 and "Build Complete" not in banner.stdout
    assert "quality gate FAILED at: acceptance, 3/5 must-criteria" in banner.stdout and "/oc-resume" in banner.stdout

    write_json(gate, {"passed": True, "stage": "all"})
    review = project / ".onecommand" / "tour" / "review.md"
    review.parent.mkdir(parents=True)
    review.write_text("- [x] home-desktop.png\n- [ ] home-mobile.png\n")
    banner = cp(home, project, "verdict")
    assert banner.returncode == 1 and "1 screenshot(s) not reviewed" in banner.stdout
    review.write_text("- [x] home-desktop.png\n- [x] home-mobile.png\n")
    banner = cp(home, project, "verdict")
    assert banner.returncode == 0 and "Build Complete · verified" in banner.stdout and "NOT VERIFIED" not in banner.stdout
    assert cp(home, project, "phase", "6", "--summary", "regression green").returncode == 0
    assert wm(home)["phase_status"]["6"] == "ok"


def test_a_prepared_design_review_must_pass_for_a_verified_build(tmp_path, home):
    project = make_project(tmp_path)
    cp(home, project, "start")
    write_json(project / ".onecommand" / "gate" / "result.json", {"passed": True, "stage": "all"})
    assert cp(home, project, "verdict").returncode == 0  # nothing prepared (e.g. an API-only build)
    review = project / ".onecommand" / "design-review"
    write_json(review / "packet.json", {"fingerprint": "x"})
    assert "independent design review not done" in cp(home, project, "verdict").stdout
    write_json(review / "verdict.json", {"passed": False, "score": 55})
    out = cp(home, project, "verdict")
    assert out.returncode == 1 and "design review not passed (55/100)" in out.stdout
    write_json(review / "verdict.json", {"passed": True, "score": 82})
    assert cp(home, project, "verdict").returncode == 0


def test_verified_needs_every_gate_stage_not_just_the_last_run(tmp_path, home):
    project = make_project(tmp_path)
    cp(home, project, "start")
    gate = project / ".onecommand" / "gate"
    write_json(gate / "result.json", {"passed": True, "stage": "tour"})  # e.g. a tour re-run after a UI fix
    out = cp(home, project, "verdict")
    assert out.returncode == 1 and "only the gate stage 'tour' ran" in out.stdout
    write_json(gate / "stages.json", {"static": {"passed": True}, "tour": {"passed": True}})
    out = cp(home, project, "verdict")
    assert out.returncode == 1 and "e2e (never ran)" in " ".join(out.stdout.split())
    write_json(gate / "stages.json", {"static": {"passed": True}, "e2e": {"passed": False}, "tour": {"passed": True}})
    assert "e2e (failed)" in " ".join(cp(home, project, "verdict").stdout.split())
    write_json(gate / "stages.json", {s: {"passed": True} for s in ("static", "e2e", "tour")})
    assert cp(home, project, "verdict").returncode == 0
    write_json(gate / "result.json", {"passed": True, "stage": "ml"})
    (gate / "stages.json").unlink()
    assert cp(home, project, "verdict").returncode == 0  # the ML gate is one whole run


def test_screenshots_require_a_review_of_exactly_these_screenshots(tmp_path, home):
    project = make_project(tmp_path)
    cp(home, project, "start")
    write_json(project / ".onecommand" / "gate" / "result.json", {"passed": True, "stage": "all"})
    shot = project / ".onecommand" / "tour" / "001-anon-desktop-root.png"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(b"\x89PNG-1")
    assert "independent design review not done" in cp(home, project, "verdict").stdout  # never prepared
    from conftest import py
    py("design-review.py", "--project-dir", str(project), "prepare")
    packet = json.loads((project / ".onecommand" / "design-review" / "packet.json").read_text())
    write_json(project / ".onecommand" / "design-review" / "verdict.json",
               {"passed": True, "score": 80, "fingerprint": packet["fingerprint"]})
    assert cp(home, project, "verdict").returncode == 0
    shot.write_bytes(b"\x89PNG-2")  # the tour ran again
    out = cp(home, project, "verdict")
    assert out.returncode == 1 and "older than the current" in " ".join(out.stdout.split())


def test_resume_follows_a_moved_project_and_an_interrupted_phase_one(tmp_path, home):
    project = make_project(tmp_path)
    cp(home, project, "start")  # interrupted before the first checkpoint
    assert "STATUS: resume phase=1" in cp(home, project, "resume").stdout
    cp(home, project, "phase", "1", "--summary", "spec")
    moved = tmp_path / "Renamed"
    project.rename(moved)
    out = cp(home, moved, "resume")
    assert "STATUS: resume phase=2" in out.stdout and f"PROJECT_DIR: {moved.resolve()}" in out.stdout
    assert wm(home)["project_dir"] == str(moved.resolve())
    fresh = cp(home, moved, "start", "--new")
    assert "started" in fresh.stdout and wm(home)["phases_completed"] == []  # a fresh prompt is a fresh build
