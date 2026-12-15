#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-UrbanHolding-Proprietary
# Copyright (c) 2026 Urban Holding UG. All rights reserved. No AI training or TDM (Sec. 44b UrhG); see LICENSE.
"""OneCommand test quality — do the acceptance tests prove their criteria?

A green Playwright run only means "the tests passed". A build once would have passed the gate
with tests that merely opened the page: the criterion "Empty title shows 'Title is required'"
was "verified" by a test that never clicked and never looked for that text. Two checks close
that hole.

Subcommands
-----------
lint     Static check of every automated criterion's test (found by the AC id in its title):
         forbidden constructs (skip/fixme/only/fail, expect(true), swallowed assertions), no
         assertion at all, only weak assertions (page body visible, res.ok() truthy), no user
         action although the criterion has steps, and none of the criterion's quoted texts or
         status codes asserted. Errors fail the gate; partial coverage is a warning.
mutate   Removal check: takes up to --max must-criteria whose quoted UI texts occur in the app's
         source, changes those texts in the source, rebuilds, runs exactly those tests and expects
         every one of them to FAIL. A test that stays green on a broken app is reported. The
         source is always restored (also after a crash or a kill) and rebuilt. The result is
         cached by a hash of spec + tests + mutated files, so an unchanged suite is not re-checked.

Exit codes: 0 ok · 1 findings · 2 usage or input error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

LOG = logging.getLogger("test-quality")

AUTOMATED = ("e2e", "api")
TEST_SUFFIXES = (".spec.ts", ".spec.js", ".spec.mjs", ".test.ts", ".test.js")
SOURCE_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".vue", ".svelte", ".astro", ".html", ".json", ".php")
SKIP_DIRS = {"node_modules", ".next", "dist", "build", "out", ".git", ".onecommand", "e2e", "tests", "test",
             "__tests__", "coverage", "playwright-report", "test-results", "prisma", "public", "docs", "vendor",
             ".turbo", ".vercel", ".cache"}
PRUNE_DIRS = {"node_modules", ".next", "dist", "build", "out", "coverage", "playwright-report", "test-results", "vendor"}
SKIP_FILES = {"package.json", "package-lock.json", "tsconfig.json", ".onecommand-spec.json", "components.json"}

ID_IN_TITLE = re.compile(r"\bAC-\d{3,}\b")
TEST_CALL = re.compile(r"\btest(?:\.(?:skip|fixme|only|fail|slow))?\s*\(\s*(['\"`])((?:\\.|(?!\1).)*)\1")
QUOTED = re.compile(r"'([^'\n]{2,})'|\"([^\"\n]{2,})\"|“([^”\n]{2,})”|„([^“”\n]{2,})[“”]|‚([^‘’\n]{2,})[‘’]|`([^`\n]{2,})`")
STATUS_CODE = re.compile(r"\b([1-5]\d\d)\b")
STATUS_CONTEXT = re.compile(r"\b(status|returns?|responds?|http|code)\b", re.I)

FORBIDDEN = [
    (re.compile(r"\btest\.(skip|fixme|only|fail)\b"), "uses test.{0} — a criterion is verified or it is not"),
    (re.compile(r"\bexpect\s*\(\s*(true|false|1|0|null|undefined)\s*\)"), "asserts a constant (expect({0}))"),
    (re.compile(r"\.catch\s*\(\s*\(\s*\)\s*=>\s*(\{\s*\}|undefined|null|false)\s*\)"), "swallows a failure with .catch(() => …)"),
]
WARNED = [
    (re.compile(r"\bwaitForTimeout\s*\("), "uses waitForTimeout — rely on auto-waiting expect()"),
    (re.compile(r"\btry\s*\{"), "wraps code in try/catch — an assertion inside it cannot fail the test"),
]
ACTION = re.compile(
    r"\.(click|dblclick|fill|type|press|pressSequentially|check|uncheck|selectOption|setInputFiles|dragTo|tap|hover|"
    r"setChecked|clear|focus)\s*\(|\brequest\.(get|post|put|patch|delete|fetch|head)\s*\(|\bfetch\s*\(|"
    r"\bpage\.keyboard\.|\bpage\.mouse\.|\.reload\s*\(")
# A helper that receives the page or request fixture acts for the test (signUpAndLogin(page), createNote(page, …)).
HELPER_CALL = re.compile(r"\bawait\s+(?!expect\b)[A-Za-z_$][\w$.]*\s*\(\s*(page|request|context|browser)\b")
NAVIGATION_ONLY = re.compile(r"^\s*(open|visit|go ?to|navigate( to)?|load|öffne|besuche|rufe)\b", re.I)
EXPECT = re.compile(r"\bexpect(?:\.soft|\.poll)?\s*\(")
WEAK_EXPECT = re.compile(
    r"\bexpect\s*\(\s*(?:"
    r"(?:await\s+)?[\w$.]*\.ok\s*\(\s*\)"                                   # expect(res.ok())
    r"|page\.locator\s*\(\s*['\"`](?:body|html|main|#root|#__next|\*)['\"`]\s*\)"  # expect(page.locator('body'))
    r"|page\s*"                                                             # expect(page) — judged by its matcher below
    r")\s*\)\s*\.\s*(?:not\s*\.\s*)?(toBeTruthy|toBeDefined|toBeVisible|toBeAttached|not\.toBeNull|toHaveCount|toBeOK)\b")


# ─── helpers ──────────────────────────────────────────────────────────────────

def load_json(path: Path, what: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"[test-quality] {what} not found: {path}") from None
    except ValueError as exc:
        raise SystemExit(f"[test-quality] {what} is not valid JSON ({path}): {exc}") from None


def write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tq-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.replace(tmp, path)


def strip_comments(code: str) -> str:
    """Remove // and /* */ comments, keeping strings and template literals intact."""
    out: list[str] = []
    i, n = 0, len(code)
    while i < n:
        ch = code[i]
        if ch in "'\"`":
            j = i + 1
            while j < n and code[j] != ch:
                j += 2 if code[j] == "\\" else 1
            out.append(code[i:j + 1])
            i = j + 1
        elif code.startswith("//", i):
            j = code.find("\n", i)
            i = n if j == -1 else j
        elif code.startswith("/*", i):
            j = code.find("*/", i + 2)
            i = n if j == -1 else j + 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def call_end(code: str, open_paren: int) -> int:
    """Index after the parenthesis that closes the call opened at open_paren (strings skipped)."""
    depth, i, n = 0, open_paren, len(code)
    while i < n:
        ch = code[i]
        if ch in "'\"`":
            i += 1
            while i < n and code[i] != ch:
                i += 2 if code[i] == "\\" else 1
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def test_files(test_dir: Path) -> list[Path]:
    if not test_dir.is_dir():
        return []
    out: list[Path] = []
    for base, dirs, files in os.walk(test_dir):  # pruned walk: the directory may be the project root
        dirs[:] = [d for d in dirs if d not in PRUNE_DIRS and not d.startswith(".")]
        out += [Path(base) / name for name in files if name.endswith(TEST_SUFFIXES)]
    return sorted(out)


def collect_tests(test_dir: Path) -> dict[str, list[dict[str, str]]]:
    """criterion id → [{file, title, call (whole test(...) call), body}] for every test in test_dir."""
    found: dict[str, list[dict[str, str]]] = {}
    for path in test_files(test_dir):
        code = strip_comments(path.read_text(encoding="utf-8", errors="replace"))
        for m in TEST_CALL.finditer(code):
            title = m.group(2)
            ids = set(ID_IN_TITLE.findall(title))
            if not ids:
                continue
            open_paren = code.index("(", m.start())
            call = code[m.start():call_end(code, open_paren)]
            body = call[call.index(title) + len(title):]
            for cid in ids:
                found.setdefault(cid, []).append({"file": str(path), "title": title, "call": call, "body": body})
    return found


def literals_of(line: str) -> list[str]:
    """Quoted texts and HTTP status codes an `expected` line asks a test to check."""
    out = [next(g for g in m.groups() if g) for m in QUOTED.finditer(line)]
    if STATUS_CONTEXT.search(line):
        out += STATUS_CODE.findall(QUOTED.sub("", line))
    return [x.strip() for x in out if x.strip()]


def mentions(body: str, literal: str) -> bool:
    plain = body.replace("\\'", "'").replace('\\"', '"').replace("\\/", "/")
    return literal in plain or literal.lower() in plain.lower() and len(literal) > 3


def criteria_of(spec: dict) -> list[dict]:
    return [c for c in spec.get("acceptance_criteria") or []
            if isinstance(c, dict) and c.get("id") and c.get("verification") in AUTOMATED]


# ─── lint ─────────────────────────────────────────────────────────────────────

def lint_criterion(crit: dict, tests: list[dict[str, str]]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    cid = crit["id"]
    call = "\n".join(t["call"] for t in tests)
    body = "\n".join(t["body"] for t in tests)

    for pattern, message in FORBIDDEN:
        hit = pattern.search(call)
        if hit:
            errors.append(f"{cid}: {message.format(hit.group(1) if hit.groups() else '')}")
    for pattern, message in WARNED:
        if pattern.search(body):
            warnings.append(f"{cid}: {message}")

    expects = [m.start() for m in EXPECT.finditer(body)]
    if not expects:
        errors.append(f"{cid}: the test has no expect(...) — it cannot fail when the behaviour is missing")
        return errors, warnings
    weak = len(WEAK_EXPECT.findall(body))
    weak += len(re.findall(r"\bexpect\s*\(\s*page\s*\)\s*\.\s*toHaveTitle\s*\(\s*/\.\*/", body))
    if weak >= len(expects):
        errors.append(f"{cid}: every assertion is generic (page visible, response ok) — assert what the criterion "
                      f"promises: {'; '.join(map(str, crit.get('expected') or []))[:200]}")

    steps = [s for s in crit.get("steps") or [] if isinstance(s, str)]
    needs_action = crit.get("verification") == "e2e" and any(not NAVIGATION_ONLY.match(s) for s in steps)
    if needs_action and not (ACTION.search(body) or HELPER_CALL.search(body)):
        errors.append(f"{cid}: the criterion has steps ({'; '.join(steps)[:160]}) but the test performs no action "
                      f"(click, fill, request …)")
    if crit.get("verification") == "api" and not re.search(r"\brequest\b|\bfetch\s*\(", body):
        errors.append(f"{cid}: an api criterion needs an HTTP request in its test")

    expected = [e for e in crit.get("expected") or [] if isinstance(e, str)]
    lines = [(e, literals_of(e)) for e in expected]
    with_literals = [(e, lits) for e, lits in lines if lits]
    uncovered = [(e, lits) for e, lits in with_literals if not any(mentions(body, lit) for lit in lits)]
    if with_literals and len(uncovered) == len(with_literals):
        wanted = ", ".join(repr(lit) for _, lits in with_literals for lit in lits)[:240]
        errors.append(f"{cid}: none of the texts or codes the criterion names is asserted ({wanted})")
    else:
        for e, lits in uncovered:
            warnings.append(f"{cid}: expected line not asserted literally: \"{e}\" ({', '.join(map(repr, lits))})")
    if len(expects) < len(expected):
        warnings.append(f"{cid}: {len(expected)} expected lines but only {len(expects)} assertion(s)")
    return errors, warnings


def run_lint(spec: dict, test_dir: Path) -> dict[str, Any]:
    tests = collect_tests(test_dir)
    errors: list[str] = []
    warnings: list[str] = []
    checked = 0
    for crit in criteria_of(spec):
        mine = tests.get(crit["id"])
        if not mine:
            continue  # a missing test is reported by acceptance-report.py (status "missing")
        checked += 1
        e, w = lint_criterion(crit, mine)
        errors += e
        warnings += w
    return {"version": 1, "passed": not errors, "checked": checked, "test_files": len(test_files(test_dir)),
            "errors": errors, "warnings": warnings}


def cmd_lint(args: argparse.Namespace) -> int:
    spec = load_json(Path(args.spec), "spec")
    report = run_lint(spec, Path(args.test_dir))
    if args.out:
        write_atomic(Path(args.out), json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    for w in report["warnings"]:
        print(f"  ⚠ {w}")
    for e in report["errors"]:
        print(f"  ✗ {e}")
    if report["errors"]:
        bad = len({e.split(":", 1)[0] for e in report["errors"]})
        print(f"[test-quality] {bad} test(s) do not prove their criterion. Rewrite them so that "
              f"they perform the steps and assert the expected results (skill guide: craft/tests) — "
              f"never weaken the criterion.")
        return 1
    print(f"[test-quality] lint OK — {report['checked']} criteria have tests that act and assert "
          f"({len(report['warnings'])} warning(s))")
    return 0


# ─── mutate ───────────────────────────────────────────────────────────────────

def source_files(project: Path) -> list[Path]:
    out: list[Path] = []
    for root, dirs, files in os.walk(project):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for name in files:
            if name.endswith(SOURCE_SUFFIXES) and name not in SKIP_FILES and not name.endswith(TEST_SUFFIXES) \
                    and ".config." not in name and not name.endswith(".d.ts"):
                out.append(Path(root) / name)
    return sorted(out)


def mutated(text: str) -> str:
    """A visibly different text of the same shape: 'Title is required' → 'Title is requireX-oc'."""
    return text[:-1] + ("X" if text[-1] != "X" else "Y") + "-oc"


def plan_mutations(spec: dict, tests: dict[str, list[dict[str, str]]], project: Path, limit: int) -> list[dict[str, Any]]:
    """Pick criteria whose quoted UI text is asserted by their test AND occurs in the app source."""
    sources = {p: p.read_text(encoding="utf-8", errors="replace") for p in source_files(project)}
    plans: list[dict[str, Any]] = []
    used: set[str] = set()
    ordered = sorted(criteria_of(spec), key=lambda c: (c.get("priority") != "must", c.get("verification") != "e2e"))
    for crit in ordered:
        if len(plans) >= limit:
            break
        mine = tests.get(crit["id"])
        if not mine or crit.get("verification") != "e2e":
            continue
        body = "\n".join(t["body"] for t in mine)
        literals = [lit for e in crit.get("expected") or [] if isinstance(e, str) for lit in literals_of(e)
                    if not lit.isdigit() and len(lit) >= 6 and " " in lit]
        for lit in sorted(literals, key=len, reverse=True):
            if lit in used or not mentions(body, lit):
                continue
            files = [p for p, text in sources.items() if lit in text]
            if 1 <= len(files) <= 3:
                plans.append({"id": crit["id"], "title": crit.get("title"), "literal": lit,
                              "files": [str(p) for p in files]})
                used.add(lit)
                break
    return plans


def fingerprint(spec_path: Path, test_dir: Path, plans: list[dict[str, Any]]) -> str:
    h = hashlib.sha256()
    paths = [spec_path, *test_files(test_dir), *sorted({Path(f) for p in plans for f in p["files"]})]
    for p in paths:
        h.update(str(p).encode())
        h.update(p.read_bytes() if p.exists() else b"")
    return h.hexdigest()


def run(cmd: str, cwd: Path, timeout: int, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    LOG.info("run: %s", cmd)
    try:
        return subprocess.run(shlex.split(cmd), cwd=cwd, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, **(env or {})})
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(cmd, 124, exc.stdout or "", f"timed out after {timeout}s")
    except FileNotFoundError as exc:
        return subprocess.CompletedProcess(cmd, 127, "", str(exc))


def outcomes(results_path: Path) -> dict[str, str]:
    """criterion id → 'passed' | 'failed' from a Playwright JSON report (a retry pass counts as passed)."""
    if not results_path.exists():
        return {}
    try:
        data = json.loads(results_path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    out: dict[str, str] = {}

    def walk(suite: dict) -> None:
        for spec in suite.get("specs") or []:
            for test in spec.get("tests") or []:
                ok = test.get("status") in ("expected", "flaky")
                for cid in ID_IN_TITLE.findall(spec.get("title", "")):
                    out[cid] = "passed" if ok and out.get(cid, "passed") == "passed" else "failed"
        for child in suite.get("suites") or []:
            walk(child)

    for suite in data.get("suites") or []:
        walk(suite)
    return out


def cmd_mutate(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    spec_path = project / args.spec
    spec = load_json(spec_path, "spec")
    test_dir = project / args.test_dir
    out_dir = project / ".onecommand" / "gate"
    out_path = out_dir / "mutation.json"
    backup_dir = out_dir / "mutation-backup"

    restore_leftover(backup_dir, project)
    plans = plan_mutations(spec, collect_tests(test_dir), project, args.max)
    if not plans:
        write_atomic(out_path, json.dumps({"version": 1, "passed": True, "checked": 0, "skipped":
                     "no criterion names a UI text that occurs in the app source"}, indent=2) + "\n")
        print("[test-quality] removal check skipped — no criterion names a UI text found in the app source")
        return 0
    stamp = fingerprint(spec_path, test_dir, plans)
    previous = json.loads(out_path.read_text()) if out_path.exists() else {}
    if previous.get("fingerprint") == stamp and previous.get("passed") and not args.force:
        print(f"[test-quality] removal check unchanged since the last pass ({previous.get('checked')} tests) — skipped")
        return 0

    originals: dict[Path, str] = {}
    for plan in plans:
        for f in plan["files"]:
            originals.setdefault(Path(f), Path(f).read_text(encoding="utf-8", errors="replace"))
    backup_dir.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for index, (path, text) in enumerate(originals.items()):
        (backup_dir / f"{index}.bak").write_text(text, encoding="utf-8")
        manifest[f"{index}.bak"] = str(path)
    write_atomic(backup_dir / "manifest.json", json.dumps(manifest, indent=2))

    def restore(*_: Any) -> None:
        for path, text in originals.items():
            path.write_text(text, encoding="utf-8")
        shutil.rmtree(backup_dir, ignore_errors=True)

    def on_signal(signum: int, _frame: Any) -> None:
        restore()
        sys.exit(128 + signum)

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, on_signal)

    results_path = out_dir / "mutation-playwright.json"
    results_path.unlink(missing_ok=True)
    inconclusive = ""
    try:
        for plan in plans:
            for f in plan["files"]:
                p = Path(f)
                p.write_text(p.read_text(encoding="utf-8", errors="replace").replace(plan["literal"], mutated(plan["literal"])),
                             encoding="utf-8")
        if args.build_cmd:
            built = run(args.build_cmd, project, args.timeout)
            if built.returncode != 0:
                inconclusive = f"the app did not build with the changed texts (exit {built.returncode})"
        if not inconclusive:
            grep = "|".join(re.escape(p["id"]) + r"\b" for p in plans)
            tested = run(f"{args.test_cmd} -g {shlex.quote(grep)} --retries=0 --reporter=json", project, args.timeout,
                         env={"PLAYWRIGHT_JSON_OUTPUT_NAME": str(results_path), "CI": "true"})
            (out_dir / "mutation-run.log").write_text((tested.stdout or "")[-20000:] + (tested.stderr or "")[-5000:],
                                                  encoding="utf-8")
    finally:
        restore()
        if args.build_cmd:
            rebuilt = run(args.build_cmd, project, args.timeout)
            if rebuilt.returncode != 0:
                print(f"[test-quality] ✗ rebuild after the removal check failed (exit {rebuilt.returncode}) — "
                      f"run the static stage again")

    got = outcomes(results_path)
    if not inconclusive and not got:
        inconclusive = "the test run produced no results (see .onecommand/gate/mutation-run.log)"
    if inconclusive:
        write_atomic(out_path, json.dumps({"version": 1, "passed": True, "checked": 0, "inconclusive": inconclusive,
                                           "plans": plans}, indent=2, ensure_ascii=False) + "\n")
        print(f"  ⚠ removal check inconclusive — {inconclusive}")
        return 0

    survivors = [p for p in plans if got.get(p["id"]) == "passed"]
    not_run = [p for p in plans if p["id"] not in got]
    report = {"version": 1, "passed": not survivors, "checked": len(plans) - len(not_run), "fingerprint": stamp,
              "plans": plans, "survivors": [p["id"] for p in survivors], "not_run": [p["id"] for p in not_run]}
    write_atomic(out_path, json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    for p in survivors:
        rel = ", ".join(os.path.relpath(f, project) for f in p["files"])
        print(f"  ✗ {p['id']}: the text '{p['literal']}' was changed in {rel} and the test still passed — "
              f"it does not check what the criterion promises (\"{p['title']}\")")
    if survivors:
        print(f"[test-quality] removal check FAILED — {len(survivors)} of {report['checked']} tests stay green on a "
              f"broken app. Make each one assert the criterion's expected results (skill guide: craft/tests).")
        return 1
    print(f"[test-quality] removal check OK — {report['checked']} tests turned red when their feature was broken")
    return 0


def restore_leftover(backup_dir: Path, project: Path) -> None:
    """A previous run was killed hard (SIGKILL, power loss): put the original sources back first."""
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.exists():
        shutil.rmtree(backup_dir, ignore_errors=True)
        return
    try:
        manifest = json.loads(manifest_path.read_text())
    except ValueError:
        manifest = {}
    for name, target in manifest.items():
        bak = backup_dir / name
        # The manifest lives in the project and could name anything: resolve first, so "../.." cannot
        # point the restore at a file outside the project.
        resolved = Path(target).resolve()
        if not bak.exists() or not resolved.is_relative_to(project) or not resolved.is_file():
            continue
        resolved.write_text(bak.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"[test-quality] restored {os.path.relpath(resolved, project)} from an interrupted removal check")
    shutil.rmtree(backup_dir, ignore_errors=True)


# ─── cli ──────────────────────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    p_lint = sub.add_parser("lint", help="static check: does every test act and assert its criterion?")
    p_lint.add_argument("--spec", default=".onecommand-spec.json")
    p_lint.add_argument("--test-dir", default="e2e/acceptance")
    p_lint.add_argument("--out", default="", help="write the findings as JSON")
    p_lint.set_defaults(func=cmd_lint)

    p_mut = sub.add_parser("mutate", help="removal check: break UI texts, the matching tests must fail")
    p_mut.add_argument("--project-dir", default=".")
    p_mut.add_argument("--spec", default=".onecommand-spec.json", help="relative to the project directory")
    p_mut.add_argument("--test-dir", default="e2e/acceptance", help="relative to the project directory")
    p_mut.add_argument("--build-cmd", default="", help="rebuild command, empty when the app needs no build")
    p_mut.add_argument("--test-cmd", default="npx --no-install playwright test")
    p_mut.add_argument("--max", type=int, default=3, help="criteria to check (default 3)")
    p_mut.add_argument("--timeout", type=int, default=900, help="seconds per command")
    p_mut.add_argument("--force", action="store_true", help="ignore the cached result")
    p_mut.set_defaults(func=cmd_mutate)

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="[test-quality] %(levelname)s %(message)s")
    try:
        return args.func(args)
    except SystemExit as exc:
        if isinstance(exc.code, str):
            print(exc.code, file=sys.stderr)
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())
