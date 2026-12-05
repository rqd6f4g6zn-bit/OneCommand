"""hooks/test-quality.py — do the acceptance tests prove their criteria?"""

from __future__ import annotations

import json
from pathlib import Path

from conftest import REPO, py, write_json

FIXTURE = REPO / "tests" / "fixtures" / "notes-app"
SPEC = json.loads((FIXTURE / ".onecommand-spec.json").read_text())

HOLLOW = """import { test, expect } from '@playwright/test';

test('AC-001: Added note appears in the list and is still there after reload', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('body')).toBeVisible();
});

test('AC-002: Empty title shows "Title is required"', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Add note' })).toBeVisible();
});

test('AC-003: GET /api/notes returns the seeded note', async ({ request }) => {
  const res = await request.get('/api/notes');
  expect(res.ok()).toBeTruthy();
});
"""


def project(tmp_path: Path, tests: str, spec: dict = SPEC) -> Path:
    write_json(tmp_path / ".onecommand-spec.json", spec)
    d = tmp_path / "e2e" / "acceptance"
    d.mkdir(parents=True)
    (d / "notes.spec.ts").write_text(tests)
    return tmp_path


def lint(root: Path):
    out = root / "tq.json"
    proc = py("test-quality.py", "lint", "--spec", str(root / ".onecommand-spec.json"),
              "--test-dir", str(root / "e2e" / "acceptance"), "--out", str(out))
    return proc, json.loads(out.read_text())


def test_the_fixture_suite_passes(tmp_path):
    proc, report = lint(project(tmp_path, (FIXTURE / "e2e" / "acceptance" / "notes.spec.ts").read_text()))
    assert proc.returncode == 0, proc.stdout
    assert report["passed"] and report["checked"] == 3 and not report["errors"]


def test_hollow_tests_are_rejected_per_criterion(tmp_path):
    proc, report = lint(project(tmp_path, HOLLOW))
    assert proc.returncode == 1
    text = "\n".join(report["errors"])
    assert "AC-001: every assertion is generic" in text
    assert "AC-002: the criterion has steps" in text and "performs no action" in text
    assert "AC-002: none of the texts or codes the criterion names is asserted ('Title is required')" in text
    assert "AC-003: none of the texts or codes" in text and "'200'" in text
    assert "3 test(s) do not prove their criterion" in proc.stdout and "craft/tests" in proc.stdout


def test_forbidden_constructs_and_missing_assertions(tmp_path):
    tests = """import { test, expect } from '@playwright/test';
test.skip('AC-001: skipped', async ({ page }) => { await page.getByRole('button').click(); await expect(page.getByText('x')).toBeVisible(); });
test('AC-002: constant', async ({ page }) => {
  await page.getByRole('button', { name: 'Add note' }).click();
  // await expect(page.getByRole('alert')).toHaveText('Title is required');
  expect(true).toBe(true);
});
test('AC-003: no assertion', async ({ request }) => { await request.get('/api/notes'); });
"""
    proc, report = lint(project(tmp_path, tests))
    text = "\n".join(report["errors"])
    assert proc.returncode == 1
    assert "AC-001: uses test.skip" in text
    assert "AC-002: asserts a constant (expect(true))" in text
    assert "AC-002: none of the texts" in text  # the commented-out assertion does not count
    assert "AC-003: the test has no expect(...)" in text


def test_helpers_count_as_actions_and_partial_coverage_only_warns(tmp_path):
    spec = json.loads(json.dumps(SPEC))
    spec["acceptance_criteria"] = [{
        "id": "AC-001", "feature": "notes", "title": "Saved note is listed", "priority": "must", "verification": "e2e",
        "start": "/", "steps": ["Create note 'Milk'"],
        "expected": ["Toast 'Note saved'", "List shows 'Milk'", "URL is /notes"],
    }]
    tests = """import { test, expect } from '@playwright/test';
import { createNote } from './helpers';
test('AC-001: Saved note is listed', async ({ page }) => {
  await createNote(page, 'Milk');
  await expect(page.getByRole('listitem')).toContainText('Milk');
  await expect(page).toHaveURL(/\\/notes$/);
});
"""
    proc, report = lint(project(tmp_path, tests, spec))
    assert proc.returncode == 0, proc.stdout
    assert any("Note saved" in w for w in report["warnings"])


def test_a_criterion_without_a_test_is_left_to_the_acceptance_report(tmp_path):
    proc, report = lint(project(tmp_path, "import { test } from '@playwright/test';\n"))
    assert proc.returncode == 0 and report["checked"] == 0


def test_mutation_plan_picks_asserted_ui_texts_from_the_app_source(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("tq", REPO / "hooks" / "test-quality.py")
    tq = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tq)
    root = project(tmp_path, (FIXTURE / "e2e" / "acceptance" / "notes.spec.ts").read_text())
    (root / "src").mkdir()
    (root / "src" / "server.ts").write_text("const msg = 'Title is required';\n")
    (root / "node_modules" / "x").mkdir(parents=True)
    (root / "node_modules" / "x" / "index.js").write_text("'Title is required'")
    plans = tq.plan_mutations(SPEC, tq.collect_tests(root / "e2e" / "acceptance"), root, 3)
    assert [(p["id"], p["literal"]) for p in plans] == [("AC-002", "Title is required")]
    assert plans[0]["files"] == [str(root / "src" / "server.ts")]
    assert tq.mutated("Title is required") == "Title is requireX-oc"


def test_interrupted_mutation_is_restored_on_the_next_run(tmp_path):
    root = project(tmp_path, (FIXTURE / "e2e" / "acceptance" / "notes.spec.ts").read_text())
    (root / "src").mkdir()
    src = root / "src" / "server.ts"
    src.write_text("const msg = 'Title is requireX-oc';\n")
    backup = root / ".onecommand" / "gate" / "mutation-backup"
    backup.mkdir(parents=True)
    (backup / "0.bak").write_text("const msg = 'Title is required';\n")
    write_json(backup / "manifest.json", {"0.bak": str(src)})
    proc = py("test-quality.py", "mutate", "--project-dir", str(root), "--test-cmd", "false")
    assert "restored src/server.ts" in proc.stdout
    assert src.read_text() == "const msg = 'Title is required';\n" and not backup.exists()
    assert proc.returncode == 0 and "inconclusive" in proc.stdout  # `false` produced no results: never a false verdict


def test_restore_never_writes_outside_the_project(tmp_path):
    root = project(tmp_path / "proj", (FIXTURE / "e2e" / "acceptance" / "notes.spec.ts").read_text())
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me")
    backup = root / ".onecommand" / "gate" / "mutation-backup"
    backup.mkdir(parents=True)
    (backup / "0.bak").write_text("overwritten")
    write_json(backup / "manifest.json", {"0.bak": str(root / ".." / "outside.txt")})
    py("test-quality.py", "mutate", "--project-dir", str(root), "--test-cmd", "false")
    assert outside.read_text() == "keep me"


def test_tests_are_found_from_the_project_root_without_walking_node_modules(tmp_path):
    root = project(tmp_path, (FIXTURE / "e2e" / "acceptance" / "notes.spec.ts").read_text())
    (root / "node_modules" / "pkg").mkdir(parents=True)
    (root / "node_modules" / "pkg" / "x.spec.ts").write_text("test('AC-001: fake', async () => {});")
    proc = py("test-quality.py", "lint", "--spec", str(root / ".onecommand-spec.json"), "--test-dir", str(root))
    assert proc.returncode == 0 and "3 criteria" in proc.stdout
