"""hooks/change.py — /oc-change: plan, spec patch, apply with history, regression check, finish."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

from conftest import HOOKS, py, write_json

spec_loader = importlib.util.spec_from_file_location("blueprint_mod", HOOKS / "blueprint.py")
blueprint = importlib.util.module_from_spec(spec_loader)
spec_loader.loader.exec_module(blueprint)


def criterion(cid: str, title: str, feature: str = "notes") -> dict:
    return {"id": cid, "feature": feature, "title": title, "priority": "must", "verification": "e2e", "start": "/",
            "steps": ["Fill 'Title'", "Click 'Add note'"], "expected": [f"Text '{title}' is visible"]}


SPEC = {"project_name": "Notes", "app_type": "web-app", "build_targets": ["web"], "features": ["notes", "export"],
        "pages": ["/", "/export"],
        "acceptance_criteria": [criterion("AC-001", "Added note appears in the list"),
                                criterion("AC-002", "Empty title shows 'Title is required'"),
                                criterion("AC-003", "CSV export lists every note", "export")]}


def git(p: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=p, check=True, capture_output=True)


def gate_files(p: Path, statuses: dict[str, str], *, passed: bool = True, finished: str = "2999-01-01T00:00:00Z",
               stage: str = "all", warnings: list[str] | None = None) -> None:
    d = p / ".onecommand" / "gate"
    write_json(d / "result.json", {"passed": passed, "stage": stage, "finished_at": finished,
                                   "failed_steps": [] if passed else ["e2e"], "warnings": warnings or []})
    write_json(d / "acceptance.json", {"criteria": [{"id": k, "status": v} for k, v in statuses.items()]})


@pytest.fixture
def proj(tmp_path: Path) -> Path:
    p = tmp_path / "notes"
    p.mkdir()
    write_json(p / ".onecommand-spec.json", SPEC)
    write_json(p / "package.json", {"name": "notes", "version": "1.2.3"})
    (p / "CHANGELOG.md").write_text("# Changelog\n\n## [1.2.3] — 2026-11-01\n\n- Initial build\n")
    (p / ".gitignore").write_text(".onecommand/\n")
    gate_files(p, {"AC-001": "passed", "AC-002": "passed", "AC-003": "passed"}, finished="2000-01-01T00:00:00Z")
    git(p, "init", "-q")
    git(p, "add", "-A")
    git(p, "commit", "-qm", "base")
    return p


def change(p: Path, *args: str):
    return py("change.py", "--project-dir", str(p), *args)


def record(p: Path, cid: str = "CHG-001") -> dict:
    return json.loads((p / ".onecommand" / "changes" / f"{cid}.json").read_text())


def fill(p: Path, cid: str = "CHG-001", **fields) -> None:
    r = record(p, cid)
    r.update({"areas": ["frontend", "backend"], "summary": "Notizen lassen sich anheften.", "affected_pages": ["/"]})
    r.update(fields)
    write_json(p / ".onecommand" / "changes" / f"{cid}.json", r)


PATCH = {
    "add": {"features": ["pinning"], "acceptance_criteria": [criterion("AC-004", "Pinned note stays on top", "pinning")]},
    "change": {"acceptance_criteria": [criterion("AC-002", "Empty title shows 'Bitte einen Titel eingeben'")]},
    "remove": {"acceptance_criteria": [{"id": "AC-003", "reason": "Export moves to the accounting tool"}],
               "pages": [{"value": "/export", "reason": "Export moves to the accounting tool"}],
               "features": [{"value": "export", "reason": "Export moves to the accounting tool"}]},
}


# ─── plan ─────────────────────────────────────────────────────────────────────

def test_plan_records_baseline(proj):
    r = change(proj, "plan", "--request", "Notizen anheften", "--kind", "feature")
    assert r.returncode == 0, r.stdout
    assert "next criterion id: AC-004" in r.stdout and "3 passing criteria protected" in r.stdout
    rec = record(proj)
    assert rec["status"] == "planned" and rec["version_bump"] == "minor"
    assert rec["base"]["acceptance"] == {"AC-001": "passed", "AC-002": "passed", "AC-003": "passed"}
    assert rec["base"]["git"] and rec["base"]["version"] == "1.2.3" and rec["warnings"] == []


def test_plan_refuses_second_open_change_and_non_projects(proj, tmp_path):
    change(proj, "plan", "--request", "A")
    r = change(proj, "plan", "--request", "B")
    assert r.returncode == 1 and "CHG-001 is still planned" in r.stdout
    assert change(tmp_path, "plan", "--request", "x").returncode == 3


def test_plan_warns_about_dirty_tree_and_failed_gate(proj):
    (proj / "new.txt").write_text("x")
    gate_files(proj, {"AC-001": "failed"}, passed=False)
    r = change(proj, "plan", "--request", "Fix", "--kind", "fix")
    assert "uncommitted changes" in r.stdout and "last gate run failed" in r.stdout
    assert record(proj)["version_bump"] == "patch"


# ─── apply ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("patch,fields,message", [
    ({}, {}, "spec_patch is empty"),
    ({"add": {"pages": ["/pins"]}}, {}, "a feature must add or change at least one acceptance criterion"),
    ({"add": {"acceptance_criteria": [criterion("AC-002", "x")]}}, {}, "AC-002 already exists"),
    ({"add": {"acceptance_criteria": [criterion("AC-4", "x")]}}, {}, "is not AC-###"),
    ({"change": {"acceptance_criteria": [criterion("AC-009", "x")]}}, {}, "AC-009 is not an active criterion"),
    ({"remove": {"acceptance_criteria": [{"id": "AC-003"}]}}, {"kind": "removal"}, "every removal needs a reason"),
    ({"remove": {"pages": [{"value": "/nope", "reason": "r"}]}}, {"kind": "removal"}, "'/nope' is not in the spec"),
    ({"set": {"acceptance_criteria": []}}, {"kind": "design"}, "never replaced"),
    (PATCH, {"areas": []}, "areas is empty"),
    (PATCH, {"summary": ""}, "summary is empty"),
    (PATCH, {"migration": {"needed": True, "destructive": True, "data_plan": ""}}, "needs a data_plan"),
])
def test_invalid_patches(proj, patch, fields, message):
    change(proj, "plan", "--request", "x")
    fill(proj, spec_patch={"set": {}, "add": {}, "change": {}, "remove": {}, **patch}, **fields)
    r = change(proj, "apply")
    assert r.returncode == 1 and message in r.stdout, r.stdout
    assert json.loads((proj / ".onecommand-spec.json").read_text()) == SPEC


def test_apply_adds_changes_retires_and_keeps_history(proj):
    change(proj, "plan", "--request", "Notizen anheften, Export weg")
    fill(proj, spec_patch=PATCH)
    r = change(proj, "apply")
    assert r.returncode == 0, r.stdout
    spec = json.loads((proj / ".onecommand-spec.json").read_text())
    ids = {c["id"]: c for c in spec["acceptance_criteria"]}
    assert set(ids) == {"AC-001", "AC-002", "AC-004"}
    assert ids["AC-004"]["change"] == "CHG-001" and ids["AC-002"]["revision"] == 2
    assert spec["retired_criteria"][0]["id"] == "AC-003" and "accounting" in spec["retired_criteria"][0]["reason"]
    assert spec["pages"] == ["/"] and spec["features"] == ["notes", "pinning"]
    assert spec["change_log"][0]["id"] == "CHG-001"
    assert json.loads((proj / ".onecommand" / "spec-history" / "CHG-001.json").read_text()) == SPEC
    rec = record(proj)
    assert rec["status"] == "applied" and rec["criteria"] == {"added": ["AC-004"], "changed": ["AC-002"], "removed": ["AC-003"]}
    assert change(proj, "apply").returncode == 1   # only once


def test_apply_refuses_hand_edited_spec(proj):
    change(proj, "plan", "--request", "x")
    fill(proj, spec_patch=PATCH)
    write_json(proj / ".onecommand-spec.json", {**SPEC, "project_name": "Edited"})
    r = change(proj, "apply")
    assert r.returncode == 1 and "changed since CHG-001 was planned" in r.stdout


def test_apply_restores_spec_when_validators_fail(proj):
    change(proj, "plan", "--request", "x")
    bad = {**criterion("AC-004", "Pinned"), "steps": []}
    fill(proj, spec_patch={"add": {"acceptance_criteria": [bad]}})
    r = change(proj, "apply")
    assert r.returncode == 1 and "acceptance-report.py" in r.stdout and "restored the previous spec" in r.stdout
    assert json.loads((proj / ".onecommand-spec.json").read_text()) == SPEC
    assert record(proj)["status"] == "planned"


def test_new_ids_continue_after_retired_ones(proj):
    spec = {**SPEC, "retired_criteria": [{**criterion("AC-007", "old"), "reason": "gone"}]}
    write_json(proj / ".onecommand-spec.json", spec)
    r = change(proj, "plan", "--request", "x")
    assert "next criterion id: AC-008" in r.stdout


# ─── check ────────────────────────────────────────────────────────────────────

def applied(proj: Path) -> None:
    change(proj, "plan", "--request", "Notizen anheften")
    fill(proj, spec_patch=PATCH)
    assert change(proj, "apply").returncode == 0


def test_check_verifies_when_everything_passes(proj):
    applied(proj)
    gate_files(proj, {"AC-001": "passed", "AC-002": "passed", "AC-004": "passed"})
    r = change(proj, "check")
    assert r.returncode == 0, r.stdout
    assert record(proj)["status"] == "verified"
    report = (proj / ".onecommand" / "changes" / "CHG-001-report.md").read_text()
    assert "new: AC-004" in report and "protected (passed at the baseline, untouched): 1" in report


def test_check_finds_regression_and_missing_new_test(proj):
    applied(proj)
    gate_files(proj, {"AC-001": "failed", "AC-002": "passed"})
    r = change(proj, "check")
    assert r.returncode == 1
    assert "regression — passed before the change, not now: AC-001 (failed)" in r.stdout
    assert "AC-004 (Pinned note stays on top) is missing" in r.stdout
    assert record(proj)["status"] == "failed"


def test_check_needs_a_fresh_full_gate(proj):
    applied(proj)
    gate_files(proj, {"AC-001": "passed", "AC-002": "passed", "AC-004": "passed"}, finished="2001-01-01T00:00:00Z")
    assert "older than the change" in change(proj, "check").stdout
    gate_files(proj, {"AC-001": "passed", "AC-002": "passed", "AC-004": "passed"}, stage="e2e")
    assert "run the full gate" in change(proj, "check").stdout


def test_check_flags_silent_test_edits(proj):
    applied(proj)
    gate_files(proj, {"AC-001": "passed", "AC-002": "passed", "AC-004": "passed"},
               warnings=["test-changes: acceptance tests changed without an entry"])
    assert "without an entry in .onecommand/test-changes.md" in change(proj, "check").stdout


def test_check_catches_undeclared_destructive_migration(proj):
    applied(proj)
    gate_files(proj, {"AC-001": "passed", "AC-002": "passed", "AC-004": "passed"})
    mig = proj / "prisma" / "migrations" / "20261205_pin" / "migration.sql"
    mig.parent.mkdir(parents=True)
    mig.write_text('ALTER TABLE "Note" ADD COLUMN "pinned" BOOLEAN NOT NULL DEFAULT false;\nALTER TABLE "Note" DROP COLUMN "exportedAt";\n')
    r = change(proj, "check")
    assert r.returncode == 1 and "can destroy existing data" in r.stdout
    rec = record(proj)
    rec["migration"] = {"needed": True, "destructive": True, "data_plan": "Column was never filled; backup before deploy"}
    write_json(proj / ".onecommand" / "changes" / "CHG-001.json", rec)
    r = change(proj, "check")
    assert r.returncode == 0, r.stdout
    assert "destructive step declared" in r.stdout


def test_additive_migration_needs_no_declaration(proj):
    applied(proj)
    gate_files(proj, {"AC-001": "passed", "AC-002": "passed", "AC-004": "passed"})
    mig = proj / "prisma" / "migrations" / "20261205_pin" / "migration.sql"
    mig.parent.mkdir(parents=True)
    mig.write_text('ALTER TABLE "Note" ADD COLUMN "pinned" BOOLEAN NOT NULL DEFAULT false;\n')
    assert change(proj, "check").returncode == 0


# ─── finish / abandon / list ──────────────────────────────────────────────────

def test_finish_bumps_version_and_writes_changelog(proj):
    applied(proj)
    assert change(proj, "finish").returncode == 1   # not verified yet
    gate_files(proj, {"AC-001": "passed", "AC-002": "passed", "AC-004": "passed"})
    change(proj, "check")
    r = change(proj, "finish")
    assert r.returncode == 0, r.stdout
    assert json.loads((proj / "package.json").read_text())["version"] == "1.3.0"
    log = (proj / "CHANGELOG.md").read_text()
    assert log.index("## [1.3.0]") < log.index("## [1.2.3]")
    assert "Notizen lassen sich anheften. (CHG-001)" in log and "AC-004, AC-002" in log
    assert record(proj)["version"] == {"from": "1.2.3", "to": "1.3.0"}
    listing = change(proj, "list").stdout
    assert "CHG-001  finished" in listing and "1.2.3 → 1.3.0" in listing
    assert change(proj, "plan", "--request", "next").returncode == 0   # a new change can start


def test_abandon_restores_the_spec(proj):
    applied(proj)
    r = change(proj, "abandon", "--reason", "customer changed their mind", "--restore-spec")
    assert r.returncode == 0 and "spec restored" in r.stdout
    assert json.loads((proj / ".onecommand-spec.json").read_text()) == SPEC
    assert record(proj)["status"] == "abandoned"


def test_show_describes_the_patch(proj):
    applied(proj)
    out = change(proj, "show").stdout
    assert "add acceptance_criteria: AC-004 — Pinned note stays on top" in out
    assert "remove pages: /export — Export moves to the accounting tool" in out


# ─── blueprint integration ────────────────────────────────────────────────────

def test_blueprint_check_accepts_retired_criteria_with_reason(tmp_path):
    out = tmp_path / "spec.json"
    assert py("blueprint.py", "expand", "crm", "--tier", "mvp", "--out", str(out)).returncode == 0
    spec = json.loads(out.read_text())
    errors, _ = blueprint.check(spec)
    base_errors = len(errors)
    sourced = next(c for c in spec["acceptance_criteria"] if c.get("source"))
    spec["acceptance_criteria"].remove(sourced)
    errors, _ = blueprint.check(spec)
    assert any("was dropped" in e for e in errors)
    spec["retired_criteria"] = [{**sourced, "reason": "customer does not need it", "change": "CHG-001"}]
    errors, notes = blueprint.check(spec)
    assert not any("was dropped" in e for e in errors) and len([e for e in errors if "was dropped" in e]) == 0
    assert any("retired by CHG-001" in n for n in notes)
    assert len(errors) <= base_errors + 1   # a module may now lack a must-criterion — that is reported, not hidden
