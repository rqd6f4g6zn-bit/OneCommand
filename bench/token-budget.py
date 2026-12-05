#!/usr/bin/env python3
"""OneCommand token budget — how much instruction text one build loads into Claude's contexts.

A build spends tokens in two ways: the code it writes and reads, and the instructions it loads
(orchestrator, agent prompts, skills, guides). The first depends on the project; the second is fixed by
the plugin and is what this script measures, for one build scenario, from the files of a git ref or the
working tree. Nothing is built and no model is called.

For every context of a build (the orchestrator conversation and each subagent) it adds up what that
context loads, following the plugin's own rules:
  * orchestrator  — commands/onecommand.md, plus every skill it invokes itself;
  * named agents  — the agent file, the bundled skills its frontmatter preloads (Claude Code injects the
                    full text at startup), and the skills Step 0 loads with `skill-catalog.py read`;
  * phase runners — the skill, twice when the runner template reads the file AND the pasted
                    `for-phase` list loads it again;
  * guides        — emil's guides and the spec guides (WordPress, OAuth, push …) that the spec needs,
                    taken from that ref's hooks/skill-catalog.py.
A skill listed bare and namespaced in a frontmatter is counted once (the lower bound).

The orchestrator's own text stays in its context for the whole build and is read again on every turn,
so its size is also shown on its own ("resident").

Tokens: characters / 3.6 by default (Claude's tokenizer averages 3.4–3.8 characters per token on this
mix of English, German, Markdown and code). With --api and ANTHROPIC_API_KEY set, every file is counted
exactly with the Messages count_tokens endpoint.

Usage:
  bench/token-budget.py                                   # website build, working tree
  bench/token-budget.py --compare main                    # main → working tree, per context
  bench/token-budget.py --scenario wordpress --compare v1.16.0 --json
Exit codes: 0 ok · 2 usage error (unknown ref, scenario)
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parent.parent
LOG = logging.getLogger("token-budget")
CHARS_PER_TOKEN = 3.6
WORKTREE = "WORKTREE"

# Build scenarios: the spec skill-catalog.py sees and the contexts a build of that kind opens.
SCENARIOS: dict[str, dict[str, Any]] = {
    "website": {
        "title": "Website, own code (Next.js), contact form with e-mail",
        "spec": {"project_name": "Website", "app_type": "website", "build_targets": ["web"],
                 "production_dependencies": ["email"], "blueprint": {"id": "website", "platform": "custom"}},
        "backend": True,
    },
    "wordpress": {
        "title": "Website on WordPress (block theme + site plugin)",
        "spec": {"project_name": "Website", "app_type": "website", "build_targets": ["web"],
                 "production_dependencies": ["email"], "blueprint": {"id": "website", "platform": "wordpress"},
                 "wordpress": {"theme": "site"}},
        "backend": False,
    },
    "web-app": {
        "title": "Web app with login (CRM-like), e-mail + social login",
        "spec": {"project_name": "App", "app_type": "web-app", "build_targets": ["web"],
                 "production_dependencies": ["email", "oauth"]},
        "backend": True,
    },
}

# Who loads which skill (phase, skill) → context. Runner contexts are named "runner:<skill>".
OWNERS: dict[int, dict[str, str]] = {
    1: {"brain-core": "brain-agent (1)", "cross-agent-sync": "brain-agent (1)", "collab-protocol": "brain-agent (1)",
        "spec-analyzer": "SPEC", "domain-blueprints": "SPEC", "stack-detector": "SPEC", "craft": "SPEC",
        "redesign": "SPEC"},
    2: {"oc-frontend-design": "frontend-agent", "oc-ui-ux": "frontend-agent", "emil": "frontend-agent",
        "21st-components": "frontend-agent", "wordpress-builder": "frontend-agent", "collab-protocol": "backend-agent",
        "unslop": "frontend-agent", "craft": "frontend-agent", "web-3d": "frontend-agent"},
    3: {"live-integrations": "runner:live-integrations", "error-monitoring": "runner:live-integrations",
        "oc-marketing": "marketing-agent",
        "21st-components": "marketing-agent"},
    4: {"acceptance-tester": "test-agent (4)", "self-healer": "test-agent (4)", "wordpress-builder": "test-agent (4)",
        "craft": "test-agent (4)"},
    5: {"automation-installer": "runner:automation-installer"},
    6: {"exceed-expectations": "runner:exceed-expectations", "emil": "runner:exceed-expectations",
        "demo-cleaner": "runner:demo-cleaner", "acceptance-tester": "test-agent (6)", "self-healer": "test-agent (6)",
        "wordpress-builder": "test-agent (6)", "unslop": "runner:exceed-expectations", "craft": "test-agent (6)"},
    7: {"cross-agent-sync": "self-improve-agent", "brain-core": "brain-agent (7)"},
    8: {"delivery-reporter": "DELIVERY"},
}
# Skills an agent's Step 0 declares mandatory although no phase assigns them.
MANDATORY_EXTRA = {"brain-agent (1)": [(1, "context-manager")], "brain-agent (7)": [(7, "context-manager")]}
AGENT_FILES = {"brain-agent (1)": "brain-agent", "brain-agent (7)": "brain-agent", "frontend-agent": "frontend-agent",
               "backend-agent": "backend-agent", "marketing-agent": "marketing-agent", "test-agent (4)": "test-agent",
               "test-agent (6)": "test-agent", "security-agent": "security-agent",
               "self-improve-agent": "self-improve-agent"}


# ─── reading a ref ────────────────────────────────────────────────────────────

class Tree:
    """Files of a git ref, or of the working tree."""

    def __init__(self, ref: str):
        self.ref = ref
        if ref != WORKTREE:
            r = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise SystemExit(f"[token-budget] unknown git ref: {ref}")
            self.sha = r.stdout.strip()[:10]
        else:
            self.sha = "working tree"
        self._cache: dict[str, str | None] = {}

    def read(self, rel: str) -> str | None:
        if rel not in self._cache:
            if self.ref == WORKTREE:
                path = REPO / rel
                self._cache[rel] = path.read_text(encoding="utf-8") if path.is_file() else None
            else:
                r = subprocess.run(["git", "-C", str(REPO), "show", f"{self.ref}:{rel}"], capture_output=True)
                self._cache[rel] = r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None
        return self._cache[rel]

    def catalog_module(self) -> Any:
        source = self.read("hooks/skill-catalog.py")
        if source is None:
            raise SystemExit(f"[token-budget] {self.ref} has no hooks/skill-catalog.py")
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
            fh.write(source)
            tmp = fh.name
        try:
            spec = importlib.util.spec_from_file_location(f"skill_catalog_{abs(hash(self.ref))}", tmp)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore[union-attr]
        finally:
            os.unlink(tmp)
        return mod


# ─── counting ─────────────────────────────────────────────────────────────────

def estimate(text: str) -> int:
    return round(len(text) / CHARS_PER_TOKEN)


def api_counter(model: str) -> Callable[[str], int]:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise SystemExit("[token-budget] --api needs ANTHROPIC_API_KEY")
    base = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/")
    cache: dict[str, int] = {}

    def count(text: str) -> int:
        body = json.dumps({"model": model, "messages": [{"role": "user", "content": text or "."}]}).encode()
        req = urllib.request.Request(f"{base}/v1/messages/count_tokens", data=body, method="POST", headers={
            "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            return int(json.load(resp)["input_tokens"])

    def counted(text: str) -> int:
        if text not in cache:
            cache[text] = max(0, count(text) - cache.setdefault("", count("")))
        return cache[text]
    return counted


@dataclass
class Context:
    name: str
    loads: list[tuple[str, int]] = field(default_factory=list)  # (label, tokens)

    @property
    def total(self) -> int:
        return sum(t for _, t in self.loads)


# ─── the build model ──────────────────────────────────────────────────────────

def strip_frontmatter(text: str) -> str:
    return text.split("\n---", 1)[1] if text.startswith("---") and "\n---" in text else text


def preloaded_skills(agent_text: str) -> list[str]:
    front = agent_text.split("\n---", 1)[0]
    if "skills:" not in front:
        return []
    names = re.findall(r"^  - (\S+)$", front.split("skills:", 1)[1], re.M)
    bundled = []
    for n in names:
        bare = n.removeprefix("onecommand:")
        if ":" not in bare and bare not in bundled:
            bundled.append(bare)
    return bundled


def measure(tree: Tree, scenario: str, count: Callable[[str], int]) -> dict[str, Any]:
    sc = SCENARIOS[scenario]
    spec = json.loads(json.dumps(sc["spec"]))
    mod = tree.catalog_module()
    targets = mod.spec_targets(spec)
    orchestrator = tree.read("commands/onecommand.md") or ""
    contexts: dict[str, Context] = {}

    def ctx(name: str) -> Context:
        return contexts.setdefault(name, Context(name))

    def add(name: str, label: str, rel: str, times: int = 1) -> None:
        text = tree.read(rel)
        if text is None:
            LOG.warning("%s: %s missing", tree.ref, rel)
            return
        tokens = count(text)
        ctx(name).loads.append((f"{label}" + (f" ×{times}" if times > 1 else ""), tokens * times))

    # Where the spec work and the delivery report run in this ref.
    spec_in_main = "invoke the `spec-analyzer` skill" in orchestrator
    delivery_in_main = "Invoke the `delivery-reporter` skill" in orchestrator
    runner_reads_file_too = "Read $OC_ROOT/skills/<skill>/SKILL.md" in orchestrator
    where = {"SPEC": "orchestrator" if spec_in_main else "runner:spec",
             "DELIVERY": "orchestrator" if delivery_in_main else "runner:delivery-reporter"}

    add("orchestrator", "commands/onecommand.md", "commands/onecommand.md")
    resident = contexts["orchestrator"].total

    # Skills assigned by that ref's catalog, with their guides.
    assigned: list[tuple[int, str, list[str]]] = []
    for name in sorted(mod.BUNDLED):
        entry: dict[str, Any] = {"name": name}
        mod.resolve_bundled(entry, targets, spec)
        if entry.get("status") != "assigned":
            continue
        for phase in entry["phases"]:
            try:
                guides = mod.guides_for(name, phase, entry)
            except TypeError:  # older catalogs: guides_for(skill, phase)
                guides = mod.guides_for(name, phase)
            assigned.append((phase, name, guides))

    for phase, name, guides in assigned:
        owner = OWNERS.get(phase, {}).get(name)
        if owner is None:
            LOG.warning("no owner for %s in phase %s — counted in 'unassigned'", name, phase)
            owner = "unassigned"
        owner = where.get(owner, owner)
        runner = owner.startswith("runner:") and owner != "runner:spec"
        own_skill = runner and owner == f"runner:{name}"
        times = 2 if (own_skill and runner_reads_file_too) else 1
        add(owner, f"{name} (phase {phase})", f"skills/{name}/SKILL.md", times)
        for g in guides:
            add(owner, f"{name}/{g} (phase {phase})", f"skills/{name}/guides/{g}/GUIDE.md")

    for owner, extra in MANDATORY_EXTRA.items():
        for phase, name in extra:
            add(owner, f"{name} (phase {phase}, mandatory)", f"skills/{name}/SKILL.md")

    # Agent files and their frontmatter preloads.
    agents = dict(AGENT_FILES)
    if not sc["backend"]:
        agents.pop("backend-agent")
        contexts.pop("backend-agent", None)
    for context, agent in agents.items():
        text = tree.read(f"agents/{agent}.md")
        if text is None:
            continue
        ctx(context).loads.insert(0, (f"agents/{agent}.md", count(strip_frontmatter(text))))
        for skill in preloaded_skills(text):
            add(context, f"{skill} (frontmatter preload)", f"skills/{skill}/SKILL.md")

    # Integration subagent (3b): its task text lives in the orchestrator or in orchestrator/integration.md.
    integration = tree.read("orchestrator/integration.md")
    if integration is not None:
        ctx("integration (3b)").loads.append(("orchestrator/integration.md", count(integration)))

    if where["SPEC"] == "orchestrator" or where["DELIVERY"] == "orchestrator":
        resident = contexts["orchestrator"].total  # skills invoked in the main context stay there too
    order = ["orchestrator", "brain-agent (1)", "runner:spec", "frontend-agent", "backend-agent",
             "runner:live-integrations", "integration (3b)", "marketing-agent", "test-agent (4)",
             "runner:automation-installer", "runner:exceed-expectations", "security-agent", "runner:demo-cleaner",
             "test-agent (6)", "self-improve-agent", "brain-agent (7)", "runner:delivery-reporter", "unassigned"]
    rows = [contexts[n] for n in order if n in contexts] + [c for n, c in contexts.items() if n not in order]
    return {
        "ref": tree.ref, "sha": tree.sha, "scenario": scenario, "title": sc["title"],
        "total": sum(c.total for c in rows), "orchestrator_resident": resident,
        "contexts": [{"name": c.name, "total": c.total, "loads": [{"what": w, "tokens": t} for w, t in c.loads]}
                     for c in rows],
    }


# ─── output ───────────────────────────────────────────────────────────────────

def fmt(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def print_one(r: dict[str, Any], verbose: bool) -> None:
    print(f"Token budget · {r['title']} · {r['ref']} ({r['sha']})")
    for c in r["contexts"]:
        print(f"  {c['name']:<30} {fmt(c['total']):>9}")
        if verbose:
            for load in c["loads"]:
                print(f"      {load['what']:<52} {fmt(load['tokens']):>8}")
    print(f"  {'TOTAL loaded per build':<30} {fmt(r['total']):>9}")
    print(f"  {'orchestrator resident':<30} {fmt(r['orchestrator_resident']):>9}  (read again on every turn)")


def print_compare(a: dict[str, Any], b: dict[str, Any]) -> None:
    print(f"Token budget · {a['title']}")
    print(f"  {'context':<30} {a['ref'][:10]:>9} {b['ref'][:12]:>12} {'change':>9}")
    names = [c["name"] for c in a["contexts"]] + [c["name"] for c in b["contexts"]
                                                  if c["name"] not in {x["name"] for x in a["contexts"]}]
    ta = {c["name"]: c["total"] for c in a["contexts"]}
    tb = {c["name"]: c["total"] for c in b["contexts"]}
    for n in names:
        x, y = ta.get(n, 0), tb.get(n, 0)
        print(f"  {n:<30} {fmt(x):>9} {fmt(y):>12} {fmt(y - x):>9}")

    def line(label: str, x: int, y: int) -> None:
        pct = f"{(y - x) / x * 100:+.0f} %" if x else "—"
        print(f"  {label:<30} {fmt(x):>9} {fmt(y):>12} {fmt(y - x):>9}  {pct}")
    line("TOTAL loaded per build", a["total"], b["total"])
    line("orchestrator resident", a["orchestrator_resident"], b["orchestrator_resident"])


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--scenario", default="website", choices=sorted(SCENARIOS))
    p.add_argument("--ref", default=WORKTREE, help=f"git ref to measure (default: {WORKTREE})")
    p.add_argument("--compare", metavar="BASE", help="measure BASE too and show the change BASE → --ref")
    p.add_argument("--api", action="store_true", help="count exactly via count_tokens (ANTHROPIC_API_KEY)")
    p.add_argument("--model", default="claude-sonnet-5-5", help="model for --api")
    p.add_argument("--json", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true", help="list every load per context")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="[token-budget] %(levelname)s %(message)s")
    count = api_counter(args.model) if args.api else estimate
    try:
        after = measure(Tree(args.ref), args.scenario, count)
        before = measure(Tree(args.compare), args.scenario, count) if args.compare else None
    except SystemExit as exc:
        print(exc, file=sys.stderr)
        return 2
    if args.json:
        out = {"method": "count_tokens" if args.api else f"characters / {CHARS_PER_TOKEN}", "after": after}
        if before:
            out["before"] = before
        print(json.dumps(out, indent=2, ensure_ascii=False))
    elif before:
        print_compare(before, after)
        if args.verbose:
            print()
            print_one(before, True)
            print()
            print_one(after, True)
    else:
        print_one(after, args.verbose)
    if not args.json:
        print(f"  tokens: {'count_tokens, ' + args.model if args.api else f'≈ characters / {CHARS_PER_TOKEN}'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
