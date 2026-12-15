#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-UrbanHolding-Proprietary
# Copyright (c) 2026 Urban Holding UG. All rights reserved. No AI training or TDM (Sec. 44b UrhG); see LICENSE.
"""OneCommand change requests — evolve a built project instead of rebuilding it.

A OneCommand build delivers a verified system: every acceptance criterion has a passing test. A customer
then asks for "Online-Zahlung dazu" or "die Farben wie im neuen Logo". Building that by hand loses what made
the build trustworthy: nobody updates the spec, new behaviour gets no criterion, and an old criterion breaks
unnoticed. /oc-change keeps the contract: the change is written as a patch to the spec, new and changed
behaviour gets criteria, the gate runs everything, and every criterion that passed before must still pass.

Records live in <project>/.onecommand/changes/CHG-###.json; the spec before each change in
.onecommand/spec-history/CHG-###.json.

Subcommands
-----------
plan      --request "…"   Start a change: next CHG id, baseline (git commit, spec hash, acceptance verdicts,
                          gate result), an empty spec_patch to fill. Refuses while another change is open.
show      [--change ID]   The record and a readable summary of its spec patch.
apply     [--change ID]   Validate the spec patch and apply it to .onecommand-spec.json (history kept).
check     [--change ID]   After the build and the gate: gate passed after apply, every new/changed criterion
                          passes, every criterion that passed at the baseline still passes, no destructive
                          database migration that the change did not declare. Writes CHG-###-report.md.
finish    [--change ID]   After a passed check: bump package.json version, add a CHANGELOG.md entry, close it.
abandon   [--change ID] --reason "…"   Close an open change without applying further steps.
list                      Every change with its status.

spec_patch (filled by the agent after `plan`, before `apply`):
  "set":    {"design_direction": "…", "production_dependencies": ["payments"]}       top-level keys
  "add":    {"features": ["payments"], "pages": ["/checkout"], "acceptance_criteria": [{…, "id": "AC-031"}],
             "api_contract.endpoints": [{…}], "api_contract.types": {"Payment": {…}}, "<list key>": […]}
  "change": {"acceptance_criteria": [{"id": "AC-004", …the full new criterion}],
             "api_contract.endpoints": [{"name": "CreateOrder", …}]}
  "remove": {"acceptance_criteria": [{"id": "AC-007", "reason": "…"}], "features": [{"value": "blog", "reason": "…"}],
             "pages": [{"value": "/blog", "reason": "…"}], "api_contract.endpoints": [{"name": "…", "reason": "…"}]}

Exit codes: 0 ok · 1 problem · 2 usage error · 3 not applicable (no spec — not a OneCommand project)
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HOOKS = Path(__file__).resolve().parent
SPEC_FILE = ".onecommand-spec.json"
KINDS = ("feature", "change", "fix", "design", "content", "removal")
AREAS = ("frontend", "backend", "database", "integrations", "content", "design", "infrastructure")
BUMPS = ("major", "minor", "patch")
STATUSES = ("planned", "applied", "verified", "finished", "abandoned", "failed")
OPEN = ("planned", "applied", "failed")
# Keys that only add/change/remove may touch, never "set" — they carry ids, sources and the contract.
GUARDED = {"acceptance_criteria", "api_contract", "retired_criteria", "blueprint", "change_log"}
AC_ID = re.compile(r"^AC-(\d{3,})$")
DESTRUCTIVE_SQL = re.compile(r"\b(DROP\s+(TABLE|COLUMN|INDEX\s+CONCURRENTLY\s+IF\s+EXISTS\s+\S+\s+CASCADE)|"
                             r"ALTER\s+TABLE\s+\S+\s+DROP\b|TRUNCATE\b|DELETE\s+FROM\b|"
                             r"ALTER\s+TABLE\s+\S+\s+ALTER\s+COLUMN\s+\S+\s+(SET\s+DATA\s+)?TYPE\b)", re.I)


def log(msg: str) -> None:
    print(f"[change] {msg}", flush=True)


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ─── files ────────────────────────────────────────────────────────────────────

class Project:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.spec_path = self.root / SPEC_FILE
        self.state = self.root / ".onecommand"
        self.changes = self.state / "changes"
        self.history = self.state / "spec-history"

    def spec(self) -> dict[str, Any]:
        try:
            return json.loads(self.spec_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise SystemExit(3) from None
        except ValueError as exc:
            raise SystemExit(f"[change] {SPEC_FILE} is not valid JSON: {exc}") from None

    def write_spec(self, spec: dict[str, Any]) -> None:
        tmp = self.spec_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.spec_path)

    def records(self) -> list[dict[str, Any]]:
        if not self.changes.exists():
            return []
        out = []
        for p in sorted(self.changes.glob("CHG-*.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except ValueError:
                continue
        return out

    def record_path(self, cid: str) -> Path:
        return self.changes / f"{cid}.json"

    def load(self, cid: str | None) -> dict[str, Any]:
        records = self.records()
        if cid:
            path = self.record_path(cid)
            if not path.exists():
                raise SystemExit(f"[change] {cid} not found in {self.changes}")
            return json.loads(path.read_text(encoding="utf-8"))
        open_ = [r for r in records if r.get("status") in OPEN]
        if open_:
            return open_[-1]
        if records:
            return records[-1]
        raise SystemExit("[change] no change yet — start one with: change.py plan --request \"…\"")

    def save(self, record: dict[str, Any]) -> None:
        self.changes.mkdir(parents=True, exist_ok=True)
        record["updated_at"] = now()
        path = self.record_path(record["id"])
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(path)

    def git(self, *args: str) -> str | None:
        try:
            out = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return out.stdout.strip() if out.returncode == 0 else None

    def gate_result(self) -> dict[str, Any] | None:
        try:
            return json.loads((self.state / "gate" / "result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def acceptance(self) -> dict[str, str]:
        """criterion id → status from the last e2e run."""
        try:
            data = json.loads((self.state / "gate" / "acceptance.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {c["id"]: c.get("status") for c in data.get("criteria") or [] if isinstance(c, dict) and c.get("id")}


def spec_hash(spec: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(spec, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def max_ac(spec: dict[str, Any]) -> int:
    ids = [c.get("id") for c in (spec.get("acceptance_criteria") or []) + (spec.get("retired_criteria") or [])
           if isinstance(c, dict)]
    nums = [int(m.group(1)) for i in ids if isinstance(i, str) and (m := AC_ID.match(i))]
    return max(nums, default=0)


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss"))
    return s.strip("-")[:40] or "change"


# ─── plan ─────────────────────────────────────────────────────────────────────

def cmd_plan(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project_dir))
    if not proj.spec_path.exists():
        log(f"no {SPEC_FILE} in {proj.root} — not a OneCommand project (build it with /onecommand first)")
        return 3
    spec = proj.spec()
    request = args.request.strip()
    if not request:
        log("--request is empty — describe the change in the customer's words")
        return 2
    records = proj.records()
    open_ = [r for r in records if r.get("status") in OPEN]
    if open_:
        log(f"{open_[-1]['id']} is still {open_[-1]['status']} ({open_[-1]['request'][:60]}) — finish or abandon it first")
        return 1
    if args.kind not in KINDS:
        log(f"--kind must be one of {', '.join(KINDS)}")
        return 2
    number = max([int(r["id"].split("-")[1]) for r in records if re.match(r"^CHG-\d+$", r.get("id", ""))], default=0) + 1
    cid = f"CHG-{number:03d}"
    gate = proj.gate_result()
    acceptance = proj.acceptance()
    dirty = proj.git("status", "--porcelain")
    warnings = []
    if gate is None:
        warnings.append("no gate result — the project was never verified; the baseline has no passing criteria to protect")
    elif not gate.get("passed"):
        warnings.append(f"the last gate run failed ({', '.join(gate.get('failed_steps') or []) or '?'}) — criteria that "
                        "failed at the baseline are not protected; fix them in this change or a separate one")
    if dirty:
        warnings.append("uncommitted changes in the working tree — commit them first, so the change can be reviewed "
                        "and reverted as one diff")
    record = {
        "id": cid, "request": request, "kind": args.kind, "status": "planned",
        "created_at": now(), "updated_at": now(),
        "base": {
            "git": proj.git("rev-parse", "HEAD"), "git_dirty": bool(dirty),
            "spec_sha": spec_hash(spec), "next_ac": f"AC-{max_ac(spec) + 1:03d}",
            "gate_passed": bool(gate and gate.get("passed")), "gate_finished_at": (gate or {}).get("finished_at"),
            "acceptance": acceptance, "version": package_version(proj.root),
        },
        "areas": [], "affected_pages": [], "version_bump": default_bump(args.kind),
        "migration": {"needed": False, "destructive": False, "data_plan": ""},
        "spec_patch": {"set": {}, "add": {}, "change": {}, "remove": {}},
        "summary": "", "warnings": warnings,
    }
    proj.save(record)
    log(f"{cid} planned — {proj.record_path(cid)}")
    print(f"  next criterion id: {record['base']['next_ac']}")
    print(f"  baseline: {sum(1 for s in acceptance.values() if s == 'passed')} passing criteria protected"
          + (f", git {record['base']['git'][:8]}" if record["base"]["git"] else ", no git"))
    for w in warnings:
        print(f"  ⚠ {w}")
    print("  now fill spec_patch, areas, affected_pages, migration, version_bump and summary, then: change.py apply")
    return 0


def default_bump(kind: str) -> str:
    return {"feature": "minor", "removal": "major", "change": "minor"}.get(kind, "patch")


def package_version(root: Path) -> str | None:
    try:
        return json.loads((root / "package.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        return None


# ─── apply ────────────────────────────────────────────────────────────────────

def get_path(spec: dict[str, Any], dotted: str) -> tuple[dict[str, Any], str]:
    """'api_contract.endpoints' → (spec['api_contract'], 'endpoints'), creating the parent object."""
    parts = dotted.split(".")
    node = spec
    for p in parts[:-1]:
        if not isinstance(node.get(p), dict):
            node[p] = {}
        node = node[p]
    return node, parts[-1]


def key_of(item: Any) -> str | None:
    """Identity of a list item: criteria by id, endpoints by name, entities by name, strings by value."""
    if isinstance(item, dict):
        for k in ("id", "name", "path", "value"):
            if item.get(k):
                return str(item[k])
        return None
    if isinstance(item, str):
        m = re.match(r"\s*(/[^\s,;()]*)", item)   # "/dashboard (Übersicht)" is the page /dashboard
        return m.group(1) if m else item
    return None


def validate_patch(record: dict[str, Any], spec: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    patch = record.get("spec_patch")
    if not isinstance(patch, dict) or set(patch) - {"set", "add", "change", "remove"}:
        return ["spec_patch must be an object with set, add, change and/or remove"]
    if not any(patch.get(k) for k in ("set", "add", "change", "remove")):
        errors.append("spec_patch is empty — every change touches the spec (a fix gets a criterion that proves it)")
    if record.get("kind") not in KINDS:
        errors.append(f"kind must be one of {', '.join(KINDS)}")
    bad_areas = [a for a in record.get("areas") or [] if a not in AREAS]
    if not record.get("areas"):
        errors.append(f"areas is empty — name what the change touches ({', '.join(AREAS)})")
    elif bad_areas:
        errors.append(f"unknown area(s) {', '.join(bad_areas)} — allowed: {', '.join(AREAS)}")
    if record.get("version_bump") not in BUMPS:
        errors.append(f"version_bump must be one of {', '.join(BUMPS)}")
    if not str(record.get("summary") or "").strip():
        errors.append("summary is empty — one or two sentences for the customer (goes into CHANGELOG.md)")
    mig = record.get("migration") or {}
    if mig.get("destructive") and not str(mig.get("data_plan") or "").strip():
        errors.append("migration.destructive needs a data_plan: what happens to existing rows (copy, backfill, backup first)")

    for key, value in (patch.get("set") or {}).items():
        if key.split(".")[0] in GUARDED:
            errors.append(f"set.{key}: {key.split('.')[0]} is changed with add/change/remove, never replaced")
    existing = {c.get("id"): c for c in spec.get("acceptance_criteria") or [] if isinstance(c, dict)}
    retired = {c.get("id") for c in spec.get("retired_criteria") or [] if isinstance(c, dict)}
    next_num = max_ac(spec) + 1
    criteria_touched = False
    for key, items in (patch.get("add") or {}).items():
        if key == "api_contract.types":
            if not isinstance(items, dict):
                errors.append("add.api_contract.types must map type name → fields")
            continue
        if not isinstance(items, list) or not items:
            errors.append(f"add.{key} must be a non-empty list")
            continue
        if key == "acceptance_criteria":
            criteria_touched = True
            for c in items:
                cid = c.get("id") if isinstance(c, dict) else None
                m = AC_ID.match(str(cid or ""))
                if not m:
                    errors.append(f"add.acceptance_criteria: id {cid!r} is not AC-### — continue at AC-{next_num:03d}")
                elif cid in existing or cid in retired:
                    errors.append(f"add.acceptance_criteria: {cid} already exists — new criteria start at AC-{next_num:03d}")
                elif int(m.group(1)) < next_num:
                    errors.append(f"add.acceptance_criteria: {cid} is below the next free id AC-{next_num:03d}")
        else:
            node, leaf = get_path(copy.deepcopy(spec), key)
            if leaf in node and not isinstance(node[leaf], list):
                errors.append(f"add.{key}: the spec's {key} is not a list — use set")
    for key, items in (patch.get("change") or {}).items():
        if not isinstance(items, list) or not items:
            errors.append(f"change.{key} must be a non-empty list")
            continue
        if key == "acceptance_criteria":
            criteria_touched = True
            for c in items:
                cid = c.get("id") if isinstance(c, dict) else None
                if cid not in existing:
                    errors.append(f"change.acceptance_criteria: {cid} is not an active criterion — "
                                  "new behaviour is added with a new id")
                elif existing[cid].get("source") and c.get("source") != existing[cid].get("source"):
                    errors.append(f"change.acceptance_criteria: {cid} must keep its source tag {existing[cid]['source']}")
        else:
            node, leaf = get_path(copy.deepcopy(spec), key)
            have = {key_of(i) for i in node.get(leaf) or []} if isinstance(node.get(leaf), list) else set()
            for item in items:
                if key_of(item) not in have:
                    errors.append(f"change.{key}: {key_of(item)!r} does not exist — use add")
    for key, items in (patch.get("remove") or {}).items():
        if not isinstance(items, list) or not items:
            errors.append(f"remove.{key} must be a non-empty list")
            continue
        for item in items:
            if not isinstance(item, dict) or not str(item.get("reason") or "").strip():
                errors.append(f"remove.{key}: every removal needs a reason ({item!r})")
                continue
            ident = item.get("id") or item.get("name") or item.get("value")
            if key == "acceptance_criteria":
                criteria_touched = True
                if ident not in existing:
                    errors.append(f"remove.acceptance_criteria: {ident} is not an active criterion")
            else:
                node, leaf = get_path(copy.deepcopy(spec), key)
                have = {key_of(i) for i in node.get(leaf) or []} if isinstance(node.get(leaf), list) else set()
                if key_of(ident) not in have:
                    errors.append(f"remove.{key}: {ident!r} is not in the spec")
    if record.get("kind") in ("feature", "change", "fix") and not criteria_touched:
        errors.append(f"a {record['kind']} must add or change at least one acceptance criterion — "
                      "it is the proof that the change works")
    return errors


def apply_patch(record: dict[str, Any], spec: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """→ (new spec, lines describing what changed). The input spec is not modified."""
    cid = record["id"]
    new = copy.deepcopy(spec)
    patch = record["spec_patch"]
    done: list[str] = []
    for key, value in (patch.get("set") or {}).items():
        node, leaf = get_path(new, key)
        node[leaf] = value
        done.append(f"set {key}")
    for key, items in (patch.get("add") or {}).items():
        node, leaf = get_path(new, key)
        if key == "api_contract.types":
            node.setdefault(leaf, {}).update(items)
            done.append(f"add {key}: {', '.join(items)}")
            continue
        target = node.setdefault(leaf, [])
        have = {key_of(i) for i in target}
        added = []
        for item in items:
            if key == "acceptance_criteria":
                item = {**item, "change": cid}
            if key_of(item) in have:
                continue
            target.append(item)
            added.append(key_of(item) or "?")
        done.append(f"add {key}: {', '.join(added)}")
    for key, items in (patch.get("change") or {}).items():
        node, leaf = get_path(new, key)
        target = node.get(leaf) or []
        by_key = {key_of(i): n for n, i in enumerate(target)}
        for item in items:
            n = by_key[key_of(item)]
            if key == "acceptance_criteria":
                old = target[n]
                item = {**item, "revision": int(old.get("revision", 1)) + 1, "change": cid}
            target[n] = item
        done.append(f"change {key}: {', '.join(key_of(i) or '?' for i in items)}")
    for key, items in (patch.get("remove") or {}).items():
        node, leaf = get_path(new, key)
        removed = []
        for item in items:
            ident = item.get("id") or item.get("name") or item.get("value")
            keep = []
            for existing in node.get(leaf) or []:
                if key_of(existing) == key_of(ident):
                    removed.append(key_of(ident))
                    if key == "acceptance_criteria":
                        new.setdefault("retired_criteria", []).append({**existing, "reason": item["reason"], "change": cid})
                else:
                    keep.append(existing)
            node[leaf] = keep
            if key == "features" and isinstance(new.get("blueprint"), dict):
                # A blueprint module that the customer no longer wants is excluded with the reason, not dropped.
                new["blueprint"].setdefault("excluded_modules", {})[str(ident)] = f"{item['reason']} ({cid})"
        done.append(f"remove {key}: {', '.join(r or '?' for r in removed)}")
    new.setdefault("change_log", []).append({"id": cid, "request": record["request"], "kind": record["kind"],
                                             "applied_at": now()})
    return new, done


def run_validators(proj: Project, spec: dict[str, Any]) -> list[str]:
    """Phase 1's validators on the patched spec — a change must not leave an untestable spec behind."""
    problems = []
    checks = [("acceptance-report.py", ["validate", "--spec", str(proj.spec_path)])]
    if spec.get("api_contract"):
        checks.append(("api-contract.py", ["validate", "--spec", str(proj.spec_path)]))
    if spec.get("blueprint") or spec.get("domain_brief"):
        checks.append(("blueprint.py", ["check", "--spec", str(proj.spec_path)]))
    if spec.get("demo"):
        checks.append(("ui-tour.py", ["validate", "--spec", str(proj.spec_path)]))
    for script, extra in (("perf-gate.py", "performance_budget"), ("monitoring-check.py", "monitoring")):
        if spec.get(extra) is not None and (HOOKS / script).exists():
            checks.append((script, ["validate", "--spec", str(proj.spec_path)]))
    for script, cmd in checks:
        out = subprocess.run([sys.executable, str(HOOKS / script), *cmd], cwd=proj.root, capture_output=True, text=True,
                             timeout=120)
        if out.returncode == 1:
            lines = [ln.strip() for ln in out.stdout.splitlines() if "✗" in ln][:10]
            problems.append(f"{script}: " + ("; ".join(lines) or out.stdout.strip()[-300:]))
    return problems


def cmd_apply(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project_dir))
    if not proj.spec_path.exists():
        return 3
    record = proj.load(args.change)
    if record["status"] != "planned":
        log(f"{record['id']} is {record['status']} — apply runs once, on a planned change")
        return 1
    spec = proj.spec()
    if spec_hash(spec) != record["base"]["spec_sha"]:
        log(f"{SPEC_FILE} changed since {record['id']} was planned — edits to the spec go into spec_patch, "
            "not into the file (abandon and plan again if the spec was changed on purpose)")
        return 1
    errors = validate_patch(record, spec)
    for e in errors:
        print(f"  ✗ {e}")
    if errors:
        log(f"spec_patch of {record['id']} is not valid — fix it in {proj.record_path(record['id'])}")
        return 1
    new, done = apply_patch(record, spec)
    proj.history.mkdir(parents=True, exist_ok=True)
    (proj.history / f"{record['id']}.json").write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    proj.write_spec(new)
    problems = run_validators(proj, new)
    if problems:
        proj.write_spec(spec)   # back to the baseline: a change never leaves an invalid spec
        for p in problems:
            print(f"  ✗ {p}")
        log("the patched spec does not validate — restored the previous spec; fix spec_patch and apply again")
        return 1
    record.update({"status": "applied", "applied_at": now(), "applied": done,
                   "criteria": criteria_of(record)})
    proj.save(record)
    for line in done:
        print(f"  ✓ {line}")
    c = record["criteria"]
    log(f"{record['id']} applied — new {', '.join(c['added']) or '—'} · changed {', '.join(c['changed']) or '—'} · "
        f"retired {', '.join(c['removed']) or '—'}; now build it and run the gate")
    return 0


def criteria_of(record: dict[str, Any]) -> dict[str, list[str]]:
    patch = record.get("spec_patch") or {}
    return {
        "added": [c["id"] for c in (patch.get("add") or {}).get("acceptance_criteria") or []],
        "changed": [c["id"] for c in (patch.get("change") or {}).get("acceptance_criteria") or []],
        "removed": [c["id"] for c in (patch.get("remove") or {}).get("acceptance_criteria") or []],
    }


# ─── check ────────────────────────────────────────────────────────────────────

def new_migrations(proj: Project, base_git: str | None) -> list[Path]:
    """Migration files added since the baseline commit (Prisma, Drizzle, Knex, plain SQL)."""
    roots = [proj.root / d for d in ("prisma/migrations", "drizzle", "migrations", "db/migrations", "supabase/migrations")]
    files = [p for r in roots if r.exists() for p in r.rglob("*") if p.suffix in (".sql", ".ts", ".js") and p.is_file()]
    if not files:
        return []
    if base_git:
        listed = proj.git("ls-tree", "-r", "--name-only", base_git)
        if listed is not None:
            known = set(listed.splitlines())
            return [p for p in files if str(p.relative_to(proj.root)) not in known]
    return files


def cmd_check(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project_dir))
    if not proj.spec_path.exists():
        return 3
    record = proj.load(args.change)
    if record["status"] not in ("applied", "failed", "verified"):
        log(f"{record['id']} is {record['status']} — check runs after apply")
        return 1
    problems: list[str] = []
    notes: list[str] = []
    gate = proj.gate_result()
    if gate is None:
        problems.append("no gate result — run quality-gate.sh --stage all")
    else:
        if (gate.get("finished_at") or "") < record.get("applied_at", ""):
            problems.append(f"the gate result is older than the change ({gate.get('finished_at')} < {record['applied_at']}) "
                            "— run quality-gate.sh --stage all after building it")
        if not gate.get("passed"):
            problems.append(f"the gate failed: {', '.join(gate.get('failed_steps') or []) or 'see errors.txt'}")
        if gate.get("stage") not in ("all", None):
            notes.append(f"the last gate run was stage {gate.get('stage')} — the verdict needs stage all")
            problems.append("run the full gate (--stage all) — a change is verified against every stage")
    now_acc = proj.acceptance()
    base_acc = record["base"].get("acceptance") or {}
    crit = record.get("criteria") or criteria_of(record)
    touched = set(crit["added"]) | set(crit["changed"]) | set(crit["removed"])
    spec = proj.spec()
    active = {c.get("id"): c for c in spec.get("acceptance_criteria") or [] if isinstance(c, dict)}
    blocking = {cid for cid, c in active.items() if c.get("priority", "must") == "must" and c.get("verification") != "manual"}
    regressions = sorted(cid for cid, st in base_acc.items()
                         if st == "passed" and cid not in touched and cid in active and now_acc.get(cid) != "passed")
    if regressions:
        problems.append("regression — passed before the change, not now: "
                        + ", ".join(f"{c} ({now_acc.get(c, 'missing')}) {active[c].get('title', '')[:50]}" for c in regressions))
    vanished = sorted(cid for cid in base_acc if cid not in active and cid not in crit["removed"])
    if vanished:
        problems.append(f"criteria left the spec without a removal in the change: {', '.join(vanished)}")
    for cid in crit["added"] + crit["changed"]:
        if cid not in active:
            problems.append(f"{cid} of this change is not in the spec any more")
        elif cid in blocking and now_acc.get(cid) != "passed":
            problems.append(f"{cid} ({active[cid].get('title', '')[:60]}) is {now_acc.get(cid, 'missing')} — "
                            "its test must exist (title starts with the id) and pass")
        elif cid not in blocking:
            notes.append(f"{cid} is {active[cid].get('verification') or active[cid].get('priority')} — verify it by hand")
    newly_passing = sorted(cid for cid, st in now_acc.items() if st == "passed" and base_acc.get(cid) not in (None, "passed")
                           and cid not in touched)
    if newly_passing:
        notes.append(f"fixed along the way (failed at the baseline, pass now): {', '.join(newly_passing)}")
    mig = record.get("migration") or {}
    for path in new_migrations(proj, record["base"].get("git")):
        text = path.read_text(encoding="utf-8", errors="replace")
        hit = DESTRUCTIVE_SQL.search(text)
        if hit and not mig.get("destructive"):
            problems.append(f"{path.relative_to(proj.root)}: \"{hit.group(0)}\" can destroy existing data, and the change "
                            "does not declare it — set migration.destructive with a data_plan (backup, copy, backfill), "
                            "or write the migration without dropping data")
        elif hit:
            notes.append(f"{path.relative_to(proj.root)}: destructive step declared — data plan: {mig.get('data_plan')}")
    if gate and any(w.startswith("test-changes") for w in gate.get("warnings") or []):
        problems.append("acceptance tests changed without an entry in .onecommand/test-changes.md — a test of an "
                        "unchanged criterion stays as it is; log every edit with the criterion it belongs to")

    report = proj.changes / f"{record['id']}-report.md"
    status = "verified" if not problems else "failed"
    lines = [f"# {record['id']} — {record['request']}", "",
             f"Kind: {record['kind']} · areas: {', '.join(record.get('areas') or [])} · version bump: {record.get('version_bump')}",
             f"Status: **{status}** · checked {now()}", "", record.get("summary") or "", "",
             "## Criteria", "",
             f"- new: {', '.join(crit['added']) or '—'}",
             f"- changed: {', '.join(crit['changed']) or '—'}",
             f"- retired: {', '.join(crit['removed']) or '—'}",
             f"- protected (passed at the baseline, untouched): "
             f"{sum(1 for c, st in base_acc.items() if st == 'passed' and c not in touched)}",
             ""]
    if record.get("applied"):
        lines += ["## Spec patch", ""] + [f"- {a}" for a in record["applied"]] + [""]
    if problems:
        lines += ["## Problems", ""] + [f"- ✗ {p}" for p in problems] + [""]
    if notes:
        lines += ["## Notes", ""] + [f"- ○ {n}" for n in notes] + [""]
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    record.update({"status": status, "checked_at": now(), "problems": problems, "notes": notes})
    proj.save(record)
    for n in notes:
        print(f"  ○ {n}")
    for p in problems:
        print(f"  ✗ {p}")
    if problems:
        log(f"{record['id']} not verified — {report}")
        return 1
    log(f"{record['id']} verified — every criterion that passed before still passes; {report}")
    return 0


# ─── finish / abandon / show / list ───────────────────────────────────────────

def bump(version: str | None, kind: str) -> str:
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", version or "")
    major, minor, patch = (int(x) for x in m.groups()) if m else (1, 0, 0)
    if kind == "major":
        return f"{major + 1}.0.0"
    if kind == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def cmd_finish(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project_dir))
    if not proj.spec_path.exists():
        return 3
    record = proj.load(args.change)
    if record["status"] != "verified":
        log(f"{record['id']} is {record['status']} — finish needs a passed check (change.py check)")
        return 1
    pkg_path = proj.root / "package.json"
    old = package_version(proj.root)
    new_version = bump(old, record.get("version_bump") or "patch")
    if pkg_path.exists():
        pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
        pkg["version"] = new_version
        pkg_path.write_text(json.dumps(pkg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    crit = record.get("criteria") or criteria_of(record)
    heading = {"feature": "Added", "change": "Changed", "design": "Changed", "content": "Changed",
               "fix": "Fixed", "removal": "Removed"}[record["kind"]]
    entry = [f"## [{new_version}] — {datetime.now(timezone.utc):%Y-%m-%d}", "", f"### {heading}",
             f"- {record['summary'].strip()} ({record['id']})"]
    if crit["added"] or crit["changed"]:
        entry.append(f"- Verified by acceptance criteria {', '.join(crit['added'] + crit['changed'])}.")
    changelog = proj.root / "CHANGELOG.md"
    text = changelog.read_text(encoding="utf-8") if changelog.exists() else "# Changelog\n"
    m = re.search(r"^## ", text, re.M)
    block = "\n".join(entry) + "\n\n"
    text = text[:m.start()] + block + text[m.start():] if m else text.rstrip() + "\n\n" + block
    changelog.write_text(text, encoding="utf-8")
    record.update({"status": "finished", "finished_at": now(), "version": {"from": old, "to": new_version}})
    proj.save(record)
    log(f"{record['id']} finished — version {old or '—'} → {new_version}, CHANGELOG.md updated")
    return 0


def cmd_abandon(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project_dir))
    if not proj.spec_path.exists():
        return 3
    record = proj.load(args.change)
    if record["status"] not in OPEN:
        log(f"{record['id']} is {record['status']} — only open changes can be abandoned")
        return 1
    if not args.reason.strip():
        log("--reason is required")
        return 2
    restored = False
    if record["status"] in ("applied", "failed"):
        before = proj.history / f"{record['id']}.json"
        if before.exists() and args.restore_spec:
            proj.spec_path.write_text(before.read_text(encoding="utf-8"), encoding="utf-8")
            restored = True
    record.update({"status": "abandoned", "abandoned_at": now(), "abandon_reason": args.reason.strip()})
    proj.save(record)
    log(f"{record['id']} abandoned" + (" — spec restored to the baseline (code changes: git checkout "
                                        f"{(record['base'].get('git') or '')[:8]} -- .)" if restored else ""))
    return 0


def describe(record: dict[str, Any]) -> list[str]:
    patch = record.get("spec_patch") or {}
    lines = []
    for key, value in (patch.get("set") or {}).items():
        lines.append(f"set {key} = {json.dumps(value, ensure_ascii=False)[:100]}")
    for key, items in (patch.get("add") or {}).items():
        if isinstance(items, dict):
            lines.append(f"add {key}: {', '.join(items)}")
            continue
        for i in items:
            label = i.get("title") if isinstance(i, dict) and i.get("title") else ""
            lines.append(f"add {key}: {key_of(i)}" + (f" — {label}" if label else ""))
    for key, items in (patch.get("change") or {}).items():
        for i in items:
            lines.append(f"change {key}: {key_of(i)}" + (f" — {i.get('title')}" if isinstance(i, dict) and i.get("title") else ""))
    for key, items in (patch.get("remove") or {}).items():
        for i in items:
            ident = i.get("id") or i.get("name") or i.get("value") if isinstance(i, dict) else i
            lines.append(f"remove {key}: {ident} — {i.get('reason') if isinstance(i, dict) else ''}")
    return lines


def cmd_show(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project_dir))
    if not proj.spec_path.exists():
        return 3
    record = proj.load(args.change)
    if args.json:
        print(json.dumps(record, indent=2, ensure_ascii=False))
        return 0
    print(f"{record['id']} [{record['status']}] {record['kind']}: {record['request']}")
    if record.get("summary"):
        print(f"  {record['summary']}")
    print(f"  areas: {', '.join(record.get('areas') or []) or '—'} · pages: {', '.join(record.get('affected_pages') or []) or '—'}"
          f" · bump: {record.get('version_bump')}")
    mig = record.get("migration") or {}
    if mig.get("needed"):
        print(f"  migration: {'DESTRUCTIVE — ' + mig.get('data_plan', '') if mig.get('destructive') else 'additive'}")
    for line in describe(record):
        print(f"  · {line}")
    for p in record.get("problems") or []:
        print(f"  ✗ {p}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project_dir))
    if not proj.spec_path.exists():
        return 3
    records = proj.records()
    if not records:
        log("no changes yet")
        return 0
    for r in records:
        version = r.get("version") or {}
        print(f"{r['id']}  {r['status']:<10} {r['kind']:<8} {r['request'][:60]}"
              + (f"  ({version.get('from')} → {version.get('to')})" if version else ""))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project-dir", default=".")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("plan", help="start a change request")
    p.add_argument("--request", required=True)
    p.add_argument("--kind", default="feature", help=f"one of {', '.join(KINDS)}")
    p.set_defaults(func=cmd_plan)
    for name, func, help_ in (("show", cmd_show, "show a change"), ("apply", cmd_apply, "apply the spec patch"),
                              ("check", cmd_check, "verify after build and gate"), ("finish", cmd_finish, "bump version, changelog")):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--change", help="CHG-### (default: the open change, else the last one)")
        if name == "show":
            p.add_argument("--json", action="store_true")
        p.set_defaults(func=func)
    p = sub.add_parser("abandon", help="close an open change")
    p.add_argument("--change")
    p.add_argument("--reason", required=True)
    p.add_argument("--restore-spec", action="store_true", help="put the spec back to its state before apply")
    p.set_defaults(func=cmd_abandon)
    p = sub.add_parser("list", help="every change with its status")
    p.set_defaults(func=cmd_list)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SystemExit as exc:
        if exc.code == 3:
            log(f"no {SPEC_FILE} — not a OneCommand project")
            return 3
        if isinstance(exc.code, str):
            print(exc.code, file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
