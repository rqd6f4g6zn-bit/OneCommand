---
description: Resume an interrupted OneCommand build. After /clear, type /oc-resume — the build continues from exactly where it left off. No context needed, everything is on disk.
argument-hint: (no arguments needed)
allowed-tools: Read, Write, Edit, Bash, Glob, Grep
---

You are the OneCommand Resume handler. Restore full build context from disk and continue building from the correct phase — as if `/clear` never happened.

## Step 1: Check for active build

Resolve the plugin root and ask the checkpoint script which build continues here. A build saved in **this
folder** (`.onecommand/build-state/`) wins over the global "last build", so a second project started in between
does not take the resume point away:

```bash
OC_ROOT=$(python3 - << 'EOF'
import json, os
from pathlib import Path
cands = [os.environ.get("CLAUDE_PLUGIN_ROOT", "")]
for wm in (Path.cwd() / ".onecommand/build-state/working_memory.json", Path.home() / ".onecommand/brain/working_memory.json"):
    try:
        cands.append(json.loads(wm.read_text()).get("plugin_root", ""))
    except (OSError, ValueError):
        pass
try:
    reg = json.loads((Path.home() / ".claude/plugins/installed_plugins.json").read_text())
    cands.append(reg["plugins"]["onecommand@local"][0]["installPath"])
except Exception:
    pass
cands += [str(Path.home() / ".claude/plugins/onecommand"), str(Path.home() / "OneCommand")]
print(next((c for c in cands if c and (Path(c) / "hooks/checkpoint.py").exists()), ""))
EOF
)
[ -n "$OC_ROOT" ] && python3 "$OC_ROOT/hooks/checkpoint.py" --project-dir . resume || echo "STATUS: error — plugin root not found, run /oc-doctor"
```

`INTERRUPTED_FILES: N` lists files written after the unfinished phase began. They may be half-written: the
phase agent must open each one and finish or rewrite it (Step 6).

**If STATUS is `no_build` or `no_active_build`:**
> "Kein aktiver Build gefunden. Starte einen neuen Build mit: `/onecommand \"dein Projekt\"`"

Stop here.

**If STATUS is `resume phase=N`:** continue with Step 2. `phase=1` means the build was interrupted before its
first checkpoint: continue Phase 1 of `commands/onecommand.md` (without `--new` on `checkpoint.py start`) and
check the `INTERRUPTED_FILES` first.

## Step 2: Change to project directory

```bash
PROJECT_DIR=$(python3 -c "
import json, os
wm = json.load(open(os.path.expanduser('~/.onecommand/brain/working_memory.json')))
print(wm.get('project_dir', os.getcwd()))
")
echo "Project dir: $PROJECT_DIR"
cd "$PROJECT_DIR" && echo "✓ Changed to project directory: $(pwd)"
```

## Step 3: Print the resume brief

```bash
python3 << 'EOF'
import os, json

brain_dir  = os.path.expanduser("~/.onecommand/brain")
brief_path = os.path.join(brain_dir, "resume_brief.md")

if os.path.exists(brief_path):
    print(open(brief_path).read())
else:
    # Fallback: reconstruct from working memory
    wm   = json.load(open(os.path.join(brain_dir, "working_memory.json")))
    sums = wm.get("phase_summaries", {})
    print(f"Project  : {wm.get('project_name')} ({wm.get('app_type')})")
    print(f"Next     : Phase {wm.get('current_phase')}/8")
    print(f"Done     : {wm.get('phases_completed')}")
    for k in sorted(sums):
        print(f"  Phase {k}: {sums[k]}")
    dec = wm.get("decisions_made", {})
    if dec:
        print("\nStack decisions:")
        for k, v in dec.items():
            print(f"  {k}: {v}")
EOF
```

## Step 4: Verify files on disk

```bash
python3 << 'EOF'
import json, os

brain_dir     = os.path.expanduser("~/.onecommand/brain")
manifest_path = os.path.join(brain_dir, "file_manifest.json")

if not os.path.exists(manifest_path):
    print("○ No file manifest — assuming files intact")
else:
    m           = json.load(open(manifest_path))
    project_dir = m.get("project_dir", os.getcwd())
    expected    = m.get("count", 0)
    skip        = {'.git', 'node_modules', '.next', '__pycache__', 'build', '.dart_tool'}
    current     = 0
    for root, dirs, files in os.walk(project_dir):
        dirs[:] = [d for d in dirs if d not in skip and not d.startswith('.')]
        current += len([f for f in files if not f.startswith('.')])

    pct  = int(current / expected * 100) if expected else 0
    icon = "✓" if pct >= 90 else "⚠"
    print(f"{icon} Files on disk: {current}/{expected} ({pct}%)")
    if pct < 50:
        print(f"⚠  Many files missing. Expected location: {project_dir}")
        print(f"   Run: cd {project_dir}")
EOF
```

## Step 5: Resume banner

```bash
python3 << 'EOF'
import json, os

brain_dir  = os.path.expanduser("~/.onecommand/brain")
wm         = json.load(open(os.path.join(brain_dir, "working_memory.json")))
name       = wm.get("project_name", "?")
next_phase = wm.get("current_phase", "?")
done       = len(wm.get("phases_completed", []))

# pad name to fit box
name_str = name[:44]

print(f"""
+--------------------------------------------------------------+
|  ▶  Resuming OneCommand Build                               |
+--------------------------------------------------------------+
|                                                              |
|  Project    : {name_str:<46}|
|  Next phase : {str(next_phase):<3}/8  — continuing now                    |
|  Done so far: {done:<1}/8 phases complete                         |
|                                                              |
|  Finished phases are kept. The open phase is checked.       |
+--------------------------------------------------------------+
""")
EOF
```

## Step 6: Continue the build

Pick up **exactly** from the phase shown. Execute the remaining phases in order.

| Phase | What it does |
|---|---|
| 3 | Integration (API verify, Docker, .env.example) + Marketing (README, landing page) |
| 4 | Quality gate + acceptance tests (Playwright, from spec) + self-healing — verdict in `.onecommand/gate/result.json` |
| 5 | Automations (GitHub Actions CI, git hooks, Makefile) |
| 6 | Quality pass (security audit OWASP, dark mode, a11y, store readiness) + final regression gate |
| 7 | Self-improvement + Brain reflection (episodic memory, preference update) |
| 8 | Delivery report → ONECOMMAND-DELIVERY.md |

**Rules:**
- Skip every phase already in `phases_completed`
- Files from **completed** phases stay untouched. Files of the **interrupted** phase (`INTERRUPTED_FILES`, also
  listed in the resume brief) are not trusted because they exist: pass the list to the phase agent with "open each
  file, finish or rewrite what is incomplete, then continue the phase" — a crash can leave half a file behind
- Do not ask the user for input — everything is in the resume brief
- After every phase → checkpoint (context-manager CHECKPOINT + auto-clear SAVE, silent) and continue immediately — never stop for /clear
- Run each phase in subagents exactly as `commands/onecommand.md` describes (pass `OC_ROOT` and `PROJECT_DIR`; resolve `OC_ROOT` from `working_memory["plugin_root"]`, or — for builds started before v1.4.0 — exactly like pre-flight step 4 of `commands/onecommand.md`)
