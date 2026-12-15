#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-UrbanHolding-Proprietary
# Copyright (c) 2026 Urban Holding UG. All rights reserved. No AI training or TDM (Sec. 44b UrhG); see LICENSE.
"""OneCommand skill catalog.

Makes sure a build takes EVERY available skill into account — OneCommand's own
bundled skills as well as skills the user has installed elsewhere (personal
skills, project skills, other enabled plugins such as superpowers or
marketing-skills).

Subcommands
-----------
scan       Discover all skills and write <project>/.onecommand/skills-catalog.json.
           Bundled skills are mapped to phases deterministically (from the spec's
           build targets); every external skill starts as "undecided".
check      Merge the orchestrator's decisions (.onecommand/skill-plan.json) into
           the catalog. Fails while any skill is undecided, any decision is
           malformed, or a bundled skill has no phase mapping.
for-phase  Print the skills a phase must use (name, how to load it, why) — pasted
           into every phase subagent prompt.
show       Print the catalog grouped by status.
read       Print a skill's SKILL.md for the agent that applies it AND record the read
           (.onecommand/skills-read.json: phase, SHA-256 of the file, time). Agents load
           their skills with this command instead of a plain file read.
           `read <skill>/<guide>` prints a guide (skills/<skill>/guides/<guide>/GUIDE.md): emil's
           guides and the SPEC_GUIDES a spec needs (WordPress, OAuth, push …).
check-read Fail when a skill assigned to a phase was not read during that phase, or was
           read in an older version. Run by the orchestrator after every phase.
library    The skill library: every skill OneCommand can use — its own bundled skills and all
           skills installed elsewhere (personal, project, enabled plugins) — with what each does
           and when OneCommand uses it. --search ranks by topic; --markdown regenerates
           skills/LIBRARY.md (bundled skills, tracked in git). Writes ~/.onecommand/skills-library.json.

Decisions file (.onecommand/skill-plan.json), written by the orchestrator:
  {"decisions": [
     {"skill": "superpowers:frontend-design", "phases": [2], "use": "layout + visual polish"},
     {"skill": "pdf", "phases": [], "reason": "no PDF handling in this project"}
  ]}

Exit codes: 0 ok · 1 check failed · 2 usage / input error
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOG = logging.getLogger("skill-catalog")
PHASES = range(1, 9)
PHASE_NAMES = {
    1: "Spec", 2: "Build", 3: "Integration + Marketing", 4: "Quality Gate",
    5: "Automations", 6: "Exceed + Security", 7: "Self-Improvement", 8: "Delivery",
}

# Every bundled skill must appear here. "when" decides applicability from the spec:
#   always · web · mobile · game · os · ml · setup (never inside a build) · support (used by
#   /oc-resume, /oc-save and the orchestrator itself, never handed to phase agents)
BUNDLED: dict[str, dict[str, Any]] = {
    "craft":                   {"phases": [1, 2, 4, 6], "when": "always", "use": "the working method: understand, decide with a reason, thin slice, evidence, self-review, honest report",
                                # Role guides with one bad and one good example each.
                                "guides": {1: ["spec"], 2: ["design"], 4: ["tests", "healing"], 6: ["tests", "healing"]}},
    "spec-analyzer":           {"phases": [1], "when": "always", "use": "prompt → spec with acceptance criteria"},
    "redesign":                {"phases": [1], "when": "always", "requires": "redesign", "use": "relaunch of an existing site: crawl, public research with sources, plan with blueprint + CRM, redirects (/oc-redesign, hooks/redesign.py)"},
    "domain-blueprints":       {"phases": [1], "when": "always", "use": "domain knowledge (CRM, shop, …) so short prompts get the full feature set"},
    "stack-detector":          {"phases": [1], "when": "always", "use": "confirm or detect the tech stack"},
    "brain-core":              {"phases": [1, 7], "when": "always", "use": "memory recall at start, reflection at end (via brain-agent)"},
    "context-manager":         {"phases": [], "when": "support", "use": "context compression helpers — checkpoints are written by hooks/checkpoint.py"},
    "auto-clear":              {"phases": [], "when": "support", "use": "RESUME mode for /oc-resume and /onecommand --resume"},
    "collab-protocol":         {"phases": [1, 2], "when": "always", "use": "Claude/Codex task split; claude-only fallback"},
    "cross-agent-sync":        {"phases": [1, 7], "when": "always", "use": "load shared learnings, promote confirmed ones"},
    "oc-frontend-design":      {"phases": [2], "when": "web", "use": "layout, typography, spacing rules"},
    "oc-ui-ux":                {"phases": [2], "when": "web", "use": "UX patterns and accessibility"},
    "wordpress-builder":       {"phases": [2, 4, 6], "when": "web", "requires": "wordpress", "use": "WordPress site: block theme from the design brief, site plugin, patterns, privacy, security, WooCommerce (hooks/wp-gate.py)"},
    "emil":                    {"phases": [2, 6], "when": "web", "use": "Emil Kowalski's design engineering: polish, animation, native feel on phones, worst-case data (/emil)",
                                # Its guides carry the rules; each one is loaded (and checked) like a skill: read emil/<guide>.
                                "guides": {2: ["emil-design-eng", "animate", "mobile-native"], 6: ["break-ui", "review-animations"]}},
    "unslop":                  {"phases": [2, 6], "when": "web", "use": "Damir Sokolovsky's unslop: AI-looking UI into a designed interface — direction, nine passes, slop audit (/unslop)"},
    "21st-components":         {"phases": [2, 3], "when": "web", "excludes": "wordpress", "use": "community UI sections before custom code"},
    "app-icon-generator":      {"phases": [2], "when": "mobile", "use": "app icons in every iOS/Android size"},
    "game-engine-selector":    {"phases": [2], "when": "game", "use": "choose Godot / Three.js / Phaser"},
    "godot-builder":           {"phases": [2], "when": "game", "use": "Godot 4 project (if selected)"},
    "threejs-builder":         {"phases": [2], "when": "game", "use": "Three.js project (if selected)"},
    "phaser-builder":          {"phases": [2], "when": "game", "use": "Phaser 3 project (if selected)"},
    "asset-generator":         {"phases": [2], "when": "game", "use": "sprites, models, audio"},
    "os-builder":              {"phases": [2], "when": "os", "use": "custom Linux OS build"},
    "ml-builder":              {"phases": [2, 4], "when": "ml", "use": "AI/ML training project: data, training, evaluation, model card, inference API (via ml-agent)"},
    "voice-agent":             {"phases": [2, 3, 4], "when": "web", "requires": "voice", "use": "phone/voice assistant: telephony, speech, dialogue, handover, test calls (when spec.voice is set)"},
    "video-producer":          {"phases": [2, 3], "when": "web", "requires": "media.videos", "use": "cut and encode website videos (hero loop, films) with hooks/video.py when spec.media.videos is set"},
    "web-3d":                  {"phases": [2], "when": "web", "requires": "media.scenes", "use": "3D on websites: hero, product viewer with AR, configurator, scroll scene, 3D data (Three.js / React Three Fiber, model-viewer), checked by hooks/scene3d.py when spec.media.scenes is set"},
    "live-integrations":       {"phases": [3], "when": "web", "requires": "production_dependencies", "use": "real e-mail, OAuth, push for production_dependencies"},
    "error-monitoring":        {"phases": [3], "when": "web", "requires": "monitoring", "use": "error reporting to a self-hosted GlitchTip: SDK, PII scrubbing, health route, probe, uptime checks, alerts (hooks/monitoring-check.py)"},
    "oc-marketing":            {"phases": [3], "when": "always", "use": "README, landing page, docs (via marketing-agent)"},
    "acceptance-tester":       {"phases": [4, 6], "when": "web", "use": "Playwright suite from acceptance_criteria"},
    "self-healer":             {"phases": [4, 6], "when": "always", "use": "fix gate failures, record learnings"},
    "automation-installer":    {"phases": [5], "when": "always", "use": "CI, git hooks, Makefile"},
    "exceed-expectations":     {"phases": [6], "when": "web", "use": "dark mode, PWA, a11y, error boundaries"},
    "demo-cleaner":            {"phases": [6], "when": "always", "use": "remove placeholder/demo content"},
    "store-readiness-checker": {"phases": [6], "when": "mobile", "use": "App Store / Play Store requirements"},
    "delivery-reporter":       {"phases": [8], "when": "always", "use": "ONECOMMAND-DELIVERY.md from gate results"},
    "codex-setup":             {"phases": [], "when": "setup", "use": "interactive Codex installation — recommended in pre-flight when Codex is missing, never run inside a build"},
}


# Guides only some specs need (skills/<skill>/guides/<guide>/GUIDE.md). Their text stays out of builds
# that do not need it; when the spec matches, scan stores them, for-phase lists them and check-read
# requires them like the skill itself. requires: dotted spec key that must be set · contains: a value
# that list must hold · target: a build target the spec must have.
SPEC_GUIDES: dict[str, list[dict[str, Any]]] = {
    "live-integrations": [
        {"guide": "oauth", "phases": [3], "requires": "production_dependencies", "contains": "oauth"},
        {"guide": "push", "phases": [3], "requires": "production_dependencies", "contains": "firebase"},
        {"guide": "flutter-login", "phases": [3], "requires": "production_dependencies", "contains": "oauth",
         "target": "mobile"},
    ],
    "spec-analyzer": [{"guide": "game", "phases": [1], "target": "game"},
                      {"guide": "os", "phases": [1], "target": "os"}],
    "acceptance-tester": [{"guide": "wordpress", "phases": [4, 6], "requires": "wordpress"}],
    "self-healer": [{"guide": "wordpress", "phases": [4, 6], "requires": "wordpress"}],
    "exceed-expectations": [{"guide": "wordpress", "phases": [6], "requires": "wordpress"}],
}

# ─── helpers ──────────────────────────────────────────────────────────────────

def write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.replace(tmp, path)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except ValueError as exc:
        raise SystemExit(f"[skills] {path} is not valid JSON: {exc}") from None


def parse_frontmatter(text: str) -> dict[str, str]:
    """Minimal YAML front-matter reader: key: value, quoted values, | and > blocks."""
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    meta: dict[str, str] = {}
    lines = text[3:end].strip("\n").splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", lines[i])
        i += 1
        if not m:
            continue
        key, value = m.group(1), m.group(2).strip()
        if value in ("|", ">", "|-", ">-", "|+", ">+"):
            block = []
            while i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                block.append(lines[i].strip())
                i += 1
            value = (" " if value.startswith(">") else "\n").join(b for b in block if b)
        elif len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        meta[key] = value
    return meta


def skill_entry(skill_md: Path, source: str, prefix: str | None) -> dict[str, Any] | None:
    try:
        text = skill_md.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        LOG.warning("cannot read %s: %s", skill_md, exc)
        return None
    meta = parse_frontmatter(text)
    base = meta.get("name") or skill_md.parent.name
    name = f"{prefix}:{base}" if prefix else base
    return {
        "name": name,
        "base_name": base,
        "description": re.sub(r"\s+", " ", meta.get("description", "")).strip()[:400],
        "source": source,
        "path": str(skill_md),
    }


def skills_in(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(p for p in root.glob("*/SKILL.md") if p.is_file())


# ─── discovery ────────────────────────────────────────────────────────────────

def enabled_plugins(home: Path) -> list[tuple[str, Path]]:
    """(plugin name, install path) for every plugin that is installed AND enabled."""
    settings = read_json(home / ".claude" / "settings.json", {}) or {}
    enabled = {k for k, v in (settings.get("enabledPlugins") or {}).items() if v}
    registry = read_json(home / ".claude" / "plugins" / "installed_plugins.json", {}) or {}
    found = []
    for key, entries in (registry.get("plugins") or {}).items():
        if key not in enabled or not entries:
            continue
        entry = entries[0] if isinstance(entries, list) else entries
        path = entry.get("installPath") if isinstance(entry, dict) else None
        if path:
            found.append((key.split("@")[0], Path(path).expanduser()))
    return found


def discover(oc_root: Path, project_dir: Path, home: Path, extra_plugin_dirs: list[Path]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    def add(skill_md: Path, source: str, prefix: str | None = None) -> None:
        real = str(skill_md.resolve())
        if real in seen_paths:
            return
        seen_paths.add(real)
        entry = skill_entry(skill_md, source, prefix)
        if entry:
            entries.append(entry)

    for p in skills_in(oc_root / "skills"):
        add(p, "bundled")
    for p in skills_in(project_dir / ".claude" / "skills"):
        add(p, "project")
    for p in skills_in(home / ".claude" / "skills"):
        add(p, "user")
    plugin_dirs = [(name, path) for name, path in enabled_plugins(home)]
    plugin_dirs += [(d.name, d) for d in extra_plugin_dirs]
    for name, path in plugin_dirs:
        if path.resolve() == oc_root.resolve() or name == "onecommand":
            continue
        for p in skills_in(path / "skills"):
            add(p, f"plugin:{name}", prefix=name)

    # A personal/project skill with the same name as a bundled one shadows nothing —
    # both stay visible, but flag it so the orchestrator knows which one is OneCommand's.
    bundled_names = {e["name"] for e in entries if e["source"] == "bundled"}
    for e in entries:
        if e["source"] != "bundled" and e["base_name"] in bundled_names:
            e["note"] = f"same name as bundled skill '{e['base_name']}'"
    return entries


def spec_targets(spec: dict[str, Any]) -> set[str]:
    targets = set(spec.get("build_targets") or [])
    app_type = spec.get("app_type")
    if app_type in ("game", "os"):
        targets.add(app_type)
    if not targets:
        targets.add("web")
    return targets


def spec_has(spec: dict[str, Any], dotted: str) -> bool:
    node: Any = spec
    for key in dotted.split("."):
        if not isinstance(node, dict) or key not in node:
            return False
        node = node[key]
    return bool(node)


def spec_guides(skill: str, spec: dict[str, Any], targets: set[str]) -> dict[str, list[str]]:
    """{phase: [guide, …]} of the SPEC_GUIDES this spec needs (phase as a string: catalog JSON keys)."""
    out: dict[str, list[str]] = {}
    for g in SPEC_GUIDES.get(skill, []):
        if g.get("requires") and not spec_has(spec, g["requires"]):
            continue
        if g.get("contains"):
            node: Any = spec
            for key in g["requires"].split("."):
                node = node.get(key) if isinstance(node, dict) else None
            if not isinstance(node, list) or g["contains"] not in node:
                continue
        if g.get("target") and g["target"] not in targets:
            continue
        for phase in g["phases"]:
            out.setdefault(str(phase), []).append(g["guide"])
    return out


def resolve_bundled(entry: dict[str, Any], targets: set[str], spec: dict[str, Any] | None = None) -> None:
    rule = BUNDLED.get(entry["name"])
    if rule is None:
        entry.update(status="unmapped", phases=[], use="",
                     reason="bundled skill missing from BUNDLED in hooks/skill-catalog.py")
        return
    when = rule["when"]
    if when == "setup":
        entry.update(status="not_used", phases=[], use=rule["use"], reason="setup-time skill, not part of a build")
    elif when == "support":
        entry.update(status="not_used", phases=[], use=rule["use"],
                     reason="infrastructure skill used by /oc-resume and /oc-save, not by phase agents")
    elif (when == "always" or when in targets) and rule.get("excludes") and spec_has(spec or {}, rule["excludes"]):
        entry.update(status="not_used", phases=[], use=rule["use"],
                     reason=f"not usable when the spec has '{rule['excludes']}' (React components)")
    elif (when == "always" or when in targets) and rule.get("requires") and not spec_has(spec or {}, rule["requires"]):
        entry.update(status="not_used", phases=[], use=rule["use"],
                     reason=f"spec has no '{rule['requires']}' section")
    elif when == "always" or when in targets:
        entry.update(status="assigned", phases=rule["phases"], use=rule["use"])
        guides = spec_guides(entry["name"], spec or {}, targets)
        if guides:
            entry["spec_guides"] = guides
    else:
        entry.update(status="not_used", phases=[], use=rule["use"],
                     reason=f"only for '{when}' builds (targets: {', '.join(sorted(targets))})")


# ─── commands ─────────────────────────────────────────────────────────────────

def paths(args: argparse.Namespace) -> tuple[Path, Path, Path]:
    project = Path(args.project_dir).expanduser().resolve()
    state = project / ".onecommand"
    return project, state / "skills-catalog.json", state / "skill-plan.json"


def cmd_scan(args: argparse.Namespace) -> int:
    project, catalog_path, _ = paths(args)
    oc_root = Path(args.oc_root).expanduser().resolve()
    if not (oc_root / "skills").is_dir():
        print(f"[skills] OC_ROOT has no skills/ directory: {oc_root}", file=sys.stderr)
        return 2
    spec = read_json(project / args.spec, {}) or {}
    targets = spec_targets(spec)
    entries = discover(oc_root, project, Path(args.home).expanduser(), [Path(d).expanduser() for d in args.plugin_dir])
    for e in entries:
        if e["source"] == "bundled":
            resolve_bundled(e, targets, spec)
        else:
            e.update(status="undecided", phases=[], use="")
    missing = sorted(set(BUNDLED) - {e["name"] for e in entries if e["source"] == "bundled"})
    catalog = {
        "version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "oc_root": str(oc_root),
        "build_targets": sorted(targets),
        "skills": entries,
        "bundled_missing_on_disk": missing,
    }
    write_atomic(catalog_path, json.dumps(catalog, indent=2, ensure_ascii=False) + "\n")
    external = [e for e in entries if e["source"] != "bundled"]
    by_status: dict[str, int] = {}
    for e in entries:
        by_status[e["status"]] = by_status.get(e["status"], 0) + 1
    print(f"[skills] {len(entries)} skills found ({len(entries) - len(external)} bundled, {len(external)} external) "
          f"· targets: {', '.join(sorted(targets))} · " + ", ".join(f"{k}: {v}" for k, v in sorted(by_status.items())))
    if external:
        print("[skills] external skills needing a decision (phases + use, or reason):")
        for e in external:
            note = f"  [{e['note']}]" if e.get("note") else ""
            print(f"  - {e['name']} ({e['source']}): {e['description'][:160]}{note}")
    if missing:
        print(f"[skills] ⚠ mapped but not on disk: {', '.join(missing)}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    project, catalog_path, plan_path = paths(args)
    catalog = read_json(catalog_path)
    if catalog is None:
        print(f"[skills] no catalog at {catalog_path} — run 'scan' first", file=sys.stderr)
        return 2
    plan = read_json(plan_path, {"decisions": []}) or {"decisions": []}
    decisions = plan.get("decisions") if isinstance(plan, dict) else None
    if not isinstance(decisions, list):
        print(f"[skills] {plan_path} must contain {{\"decisions\": [...]}}", file=sys.stderr)
        return 2

    by_name = {e["name"]: e for e in catalog["skills"]}
    errors: list[str] = []
    seen: set[str] = set()
    for i, d in enumerate(decisions):
        where = f"decisions[{i}]"
        if not isinstance(d, dict) or not d.get("skill"):
            errors.append(f"{where}: needs a 'skill' field")
            continue
        name = d["skill"]
        if name in seen:
            errors.append(f"{name}: decided twice")
        seen.add(name)
        entry = by_name.get(name)
        if entry is None:
            errors.append(f"{name}: not in the catalog (typo? re-run scan?)")
            continue
        if entry["source"] == "bundled":
            errors.append(f"{name}: bundled skills are mapped automatically — remove this decision")
            continue
        phases = d.get("phases") or []
        if not isinstance(phases, list) or any(p not in PHASES for p in phases):
            errors.append(f"{name}: phases must be a list of numbers 1–8")
            continue
        if phases:
            if not str(d.get("use", "")).strip():
                errors.append(f"{name}: assigned to phases {phases} but 'use' (what it is used for) is empty")
                continue
            entry.update(status="assigned", phases=sorted(set(phases)), use=d["use"].strip())
        else:
            if not str(d.get("reason", "")).strip():
                errors.append(f"{name}: not used but no 'reason' given")
                continue
            entry.update(status="not_used", phases=[], reason=d["reason"].strip())

    for e in catalog["skills"]:
        if e["status"] == "undecided":
            errors.append(f"{e['name']} ({e['source']}): no decision yet")
        elif e["status"] == "unmapped":
            errors.append(f"{e['name']}: {e['reason']}")

    catalog["checked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    catalog["complete"] = not errors
    write_atomic(catalog_path, json.dumps(catalog, indent=2, ensure_ascii=False) + "\n")
    write_atomic(catalog_path.with_name("skill-plan.md"), render_plan(catalog))

    assigned = sum(1 for e in catalog["skills"] if e["status"] == "assigned")
    not_used = sum(1 for e in catalog["skills"] if e["status"] == "not_used")
    if errors:
        for err in errors:
            print(f"  ✗ {err}")
        print(f"[skills] plan INCOMPLETE — {len(errors)} problem(s). Add decisions to {plan_path} and re-run check.")
        return 1
    print(f"[skills] plan complete — {assigned} skills assigned, {not_used} not used (with reason), "
          f"{len(catalog['skills'])} considered · {catalog_path.with_name('skill-plan.md')}")
    return 0


def render_plan(catalog: dict[str, Any]) -> str:
    lines = ["# Skill Plan", "", f"Build targets: {', '.join(catalog['build_targets'])} · "
             f"{len(catalog['skills'])} skills considered", ""]
    for phase in PHASES:
        rows = [e for e in catalog["skills"] if e["status"] == "assigned" and phase in e["phases"]]
        if rows:
            lines.append(f"## Phase {phase} — {PHASE_NAMES[phase]}")
            lines += [f"- **{e['name']}** ({e['source']}) — {e['use']}" for e in rows]
            lines.append("")
    rest = [e for e in catalog["skills"] if e["status"] != "assigned"]
    if rest:
        lines.append("## Not used in this build")
        lines += [f"- {e['name']} ({e['source']}) — {e.get('reason') or e['status']}" for e in rest]
    return "\n".join(lines) + "\n"


def cmd_for_phase(args: argparse.Namespace) -> int:
    _, catalog_path, _ = paths(args)
    catalog = read_json(catalog_path)
    if catalog is None:
        print(f"[skills] no catalog at {catalog_path} — run 'scan' and 'check' first", file=sys.stderr)
        return 2
    if not catalog.get("complete"):
        print("[skills] ⚠ skill plan not complete — run 'check' and resolve all decisions", file=sys.stderr)
    rows = [e for e in catalog["skills"] if e["status"] == "assigned" and args.phase in e["phases"]]
    script = Path(__file__).resolve()
    print(f"SKILLS FOR PHASE {args.phase} ({PHASE_NAMES[args.phase]}) — load each one with the command shown "
          f"(it prints the SKILL.md and records the read; 'check-read {args.phase}' fails for skills not loaded), "
          "then apply it:")
    if not rows:
        print("  (none)")
    for e in rows:
        print(f"  - {e['name']} [{e['source']}] — {e['use']}\n"
              f"      python3 \"{script}\" --project-dir \"{Path(args.project_dir).resolve()}\" read {e['name']} --phase {args.phase}")
        for g in guides_for(e["name"], args.phase, e):
            print(f"      python3 \"{script}\" --project-dir \"{Path(args.project_dir).resolve()}\" read {e['name']}/{g} --phase {args.phase}")
    return 0


def guides_for(skill: str, phase: int, entry: dict[str, Any] | None = None) -> list[str]:
    """Guides of a bundled skill that a phase must load too: always (emil: emil-design-eng, animate, …)
    plus the SPEC_GUIDES this build's spec needs (stored in the catalog entry by scan)."""
    rule = BUNDLED.get(skill.split(":")[-1]) or {}
    guides = list((rule.get("guides") or {}).get(phase, []))
    guides += [g for g in ((entry or {}).get("spec_guides") or {}).get(str(phase), []) if g not in guides]
    return guides


# Plugins OneCommand recommends; the library lists them as missing when they are not installed.
RECOMMENDED_PLUGINS = {
    "superpowers": "frontend-design and UI/UX skills — /plugin install superpowers",
    "marketing-skills": "landing pages, copy, SEO — /plugin install marketing-skills",
    "codex": "backend generation via Codex CLI — /plugin install codex, then /codex:setup",
}
OC_ROOT = Path(__file__).resolve().parent.parent


def library_entries(project: Path, home: Path) -> list[dict[str, Any]]:
    entries = discover(OC_ROOT, project, home, [])
    for e in entries:
        rule = BUNDLED.get(e["name"]) if e["source"] == "bundled" else None
        if rule:
            e.update(phases=rule["phases"], when=rule["when"], use=rule["use"],
                     requires=rule.get("requires"))
    return entries


def search(entries: list[dict[str, Any]], term: str) -> list[tuple[int, dict[str, Any]]]:
    words = [w for w in re.split(r"[^a-z0-9äöüß]+", term.lower()) if len(w) > 1]
    ranked = []
    for e in entries:
        name, text = e["name"].lower(), f"{e.get('description', '')} {e.get('use', '')}".lower()
        score = sum(3 * (w in name) + text.count(w) for w in words)
        if score:
            ranked.append((score, e))
    return sorted(ranked, key=lambda x: (-x[0], x[1]["name"]))


def library_markdown(entries: list[dict[str, Any]]) -> str:
    rows = [e for e in entries if e["source"] == "bundled"]
    out = ["# OneCommand skill library", "",
           "Generated by `python3 hooks/skill-catalog.py library --markdown` — do not edit by hand.",
           "Skills installed elsewhere (personal, project, other plugins) join this library at runtime:",
           "`/oc-skills` lists everything, `/oc-skills <topic>` searches.", "",
           "| Skill | Phases | Used for | When |", "|---|---|---|---|"]
    for e in sorted(rows, key=lambda r: (min(r.get("phases") or [9]), r["name"])):
        phases = ", ".join(str(n) for n in e.get("phases") or []) or "—"
        when = e.get("when", "")
        if e.get("requires"):
            when += f" + spec.{e['requires']}"
        out.append(f"| `{e['name']}` | {phases} | {e.get('use', '')} | {when} |")
    out += ["", "Load a skill inside a build: `python3 hooks/skill-catalog.py --project-dir <project> read <skill> --phase <N>`."]
    return "\n".join(out) + "\n"


def cmd_library(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).expanduser().resolve()
    home = Path(args.home).expanduser()
    entries = library_entries(project, home)
    if args.markdown:
        target = OC_ROOT / "skills" / "LIBRARY.md"
        write_atomic(target, library_markdown(entries))
        print(f"[skills] wrote {target}")
        return 0
    installed = {e["source"].split(":", 1)[1] for e in entries if e["source"].startswith("plugin:")}
    missing = {k: v for k, v in RECOMMENDED_PLUGINS.items() if k not in installed}
    lib = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "oc_root": str(OC_ROOT),
           "skills": entries, "recommended_missing": missing}
    try:
        write_atomic(home / ".onecommand" / "skills-library.json", json.dumps(lib, indent=2, ensure_ascii=False) + "\n")
    except OSError as exc:
        LOG.warning("library not saved: %s", exc)
    if args.json:
        print(json.dumps(lib, indent=2, ensure_ascii=False))
        return 0
    if args.search:
        hits = search(entries, args.search)
        print(f"SKILL LIBRARY — {len(hits)} match(es) for \"{args.search}\" (of {len(entries)} skills):")
        for score, e in hits[:15]:
            print(f"  - {e['name']} [{e['source']}] — {(e.get('use') or e['description'])[:150]}")
        if not hits:
            print("  (none) — try other words, or install a plugin that covers it")
        print("Load one in a build: skill-catalog.py --project-dir <project> read <skill> --phase <N>")
        return 0
    groups: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        groups.setdefault(e["source"], []).append(e)
    print(f"SKILL LIBRARY — {len(entries)} skills ({len(groups.get('bundled', []))} bundled with OneCommand)")
    for source in sorted(groups, key=lambda s: (s != "bundled", s)):
        print(f"\n## {source} ({len(groups[source])})")
        for e in sorted(groups[source], key=lambda r: r["name"]):
            phases = f" · phase {', '.join(map(str, e['phases']))}" if e.get("phases") else ""
            print(f"  - {e['name']}{phases} — {(e.get('use') or e['description'])[:140]}")
    if missing:
        print("\n## recommended, not installed")
        for k, v in missing.items():
            print(f"  - {k} — {v}")
    return 0


def skill_path(name: str, catalog: dict[str, Any] | None, project: Path | None = None) -> Path | None:
    if "/" in name:  # a guide of a bundled skill: emil/animate → skills/emil/guides/animate/GUIDE.md
        skill, guide = name.split(":")[-1].split("/", 1)
        path = Path(__file__).resolve().parent.parent / "skills" / skill / "guides" / guide / "GUIDE.md"
        return path if path.exists() and "/" not in guide and ".." not in guide else None
    for e in (catalog or {}).get("skills", []):
        if e["name"] == name and e.get("path"):
            return Path(e["path"])
    if project is not None:  # any skill of the library, also without a build catalog
        for e in library_entries(project, Path.home()):
            if e["name"] == name:
                return Path(e["path"])
    bundled = Path(__file__).resolve().parent.parent / "skills" / name.split(":")[-1] / "SKILL.md"
    return bundled if bundled.exists() and (":" not in name or name.split(":")[0] == "onecommand") else None


def sha256(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cmd_read(args: argparse.Namespace) -> int:
    project, catalog_path, _ = paths(args)
    catalog = read_json(catalog_path)
    path = skill_path(args.skill, catalog, project)
    if path is None or not path.exists():
        print(f"[skills] unknown skill '{args.skill}' — run 'scan', or check the name in 'for-phase'", file=sys.stderr)
        return 2
    log_path = project / ".onecommand" / "skills-read.json"
    log = read_json(log_path, {"reads": []}) or {"reads": []}
    log.setdefault("reads", []).append({
        "skill": args.skill, "phase": args.phase, "sha256": sha256(path), "path": str(path),
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })
    log_path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(log_path, json.dumps(log, indent=2, ensure_ascii=False) + "\n")
    print(f"<skill name=\"{args.skill}\" phase=\"{args.phase}\">")
    print(path.read_text(encoding="utf-8", errors="replace").rstrip())
    print("</skill>")
    print(f"[skills] loaded {args.skill} for phase {args.phase} — apply it to your task now.", file=sys.stderr)
    return 0


def cmd_check_read(args: argparse.Namespace) -> int:
    project, catalog_path, _ = paths(args)
    catalog = read_json(catalog_path)
    if catalog is None:
        print(f"[skills] no catalog at {catalog_path} — run 'scan' and 'check' first", file=sys.stderr)
        return 2
    reads = (read_json(project / ".onecommand" / "skills-read.json", {}) or {}).get("reads", [])
    problems: list[str] = []
    rows = [e for e in catalog["skills"] if e["status"] == "assigned" and args.phase in e["phases"]]
    for e in rows:
        wanted = [(e["name"], Path(e["path"]))]
        for g in guides_for(e["name"], args.phase, e):
            gp = skill_path(f"{e['name']}/{g}", catalog)
            if gp is not None:
                wanted.append((f"{e['name']}/{g}", gp))
        for name, path in wanted:
            mine = [r for r in reads if r.get("skill") == name and r.get("phase") == args.phase]
            if not mine:
                problems.append(f"{name}: assigned to phase {args.phase} but never loaded — "
                                f"its rules were not applied")
            elif path.exists() and all(r.get("sha256") != sha256(path) for r in mine):
                problems.append(f"{name}: loaded in an older version — load it again")
    for p in problems:
        print(f"  ✗ {p}")
    if problems:
        print(f"[skills] phase {args.phase}: {len(problems)} skill(s) not applied — re-dispatch the phase agent "
              f"with the 'for-phase {args.phase}' list and have it load them, then re-check")
        return 1
    print(f"[skills] phase {args.phase}: all {len(rows)} assigned skill(s) loaded")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    _, catalog_path, _ = paths(args)
    catalog = read_json(catalog_path)
    if catalog is None:
        print(f"[skills] no catalog at {catalog_path}", file=sys.stderr)
        return 2
    print(render_plan(catalog), end="")
    undecided = [e["name"] for e in catalog["skills"] if e["status"] in ("undecided", "unmapped")]
    if undecided:
        print(f"\nUndecided / unmapped: {', '.join(undecided)}")
    return 0


def cmd_verify_bundled(args: argparse.Namespace) -> int:
    """Used by install.sh: every bundled skill directory must have a phase mapping."""
    root = Path(args.oc_root).expanduser()
    on_disk = {p.parent.name for p in skills_in(root / "skills")}
    unmapped = sorted(on_disk - set(BUNDLED))
    stale = sorted(set(BUNDLED) - on_disk)
    for name in unmapped:
        print(f"unmapped: skills/{name} has no phase mapping in hooks/skill-catalog.py (BUNDLED)")
    for name in stale:
        print(f"stale: BUNDLED maps '{name}' but skills/{name}/SKILL.md does not exist")
    guides = [(s, g) for s, r in BUNDLED.items() for gs in (r.get("guides") or {}).values() for g in gs]
    guides += [(s, g["guide"]) for s, gs in SPEC_GUIDES.items() for g in gs]
    missing = sorted({f"skills/{s}/guides/{g}/GUIDE.md" for s, g in guides
                      if not (root / "skills" / s / "guides" / g / "GUIDE.md").is_file()})
    for path in missing:
        print(f"missing guide: {path}")
    return 1 if unmapped or stale or missing else 0


# ─── cli ──────────────────────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project-dir", default=".")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("scan", help="discover all skills and write the catalog")
    p.add_argument("--oc-root", required=True, help="OneCommand plugin root")
    p.add_argument("--spec", default=".onecommand-spec.json", help="relative to --project-dir")
    p.add_argument("--home", default=str(Path.home()))
    p.add_argument("--plugin-dir", action="append", default=[],
                   help="extra plugin directory to scan (e.g. plugins loaded with claude --plugin-dir)")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("check", help="merge decisions and verify every skill is considered")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("for-phase", help="print the skills a phase must use")
    p.add_argument("phase", type=int, choices=list(PHASES))
    p.set_defaults(func=cmd_for_phase)

    p = sub.add_parser("read", help="print a skill's SKILL.md and record that it was loaded")
    p.add_argument("skill")
    p.add_argument("--phase", type=int, required=True, choices=list(PHASES))
    p.set_defaults(func=cmd_read)

    p = sub.add_parser("check-read", help="fail when a skill of the phase was not loaded")
    p.add_argument("phase", type=int, choices=list(PHASES))
    p.set_defaults(func=cmd_check_read)

    p = sub.add_parser("library", help="list or search every skill OneCommand can use")
    p.add_argument("--search", help="topic words, e.g. 'pdf invoice' or 'landing page'")
    p.add_argument("--json", action="store_true")
    p.add_argument("--markdown", action="store_true", help="regenerate skills/LIBRARY.md (bundled skills)")
    p.add_argument("--home", default=str(Path.home()))
    p.set_defaults(func=cmd_library)

    p = sub.add_parser("show", help="print the plan")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("verify-bundled", help="every bundled skill has a phase mapping (install.sh)")
    p.add_argument("--oc-root", required=True)
    p.set_defaults(func=cmd_verify_bundled)

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="[skills] %(levelname)s %(message)s")
    try:
        return args.func(args)
    except SystemExit as exc:
        if isinstance(exc.code, str):
            print(exc.code, file=sys.stderr)
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())
