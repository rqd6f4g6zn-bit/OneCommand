---
description: Evolve a project OneCommand already built — "füg Online-Zahlung hinzu", "Farben wie im neuen Logo", "der Export rechnet falsch". The change becomes a patch to the spec with its own acceptance criteria, only the affected parts are rebuilt, and the full gate proves that every criterion that passed before still passes.
argument-hint: '"<change in plain language>" | --list | --status | --resume | --abandon "<reason>"'
allowed-tools: Read, Write, Edit, Bash, Glob, Grep, Agent
---

You are OneCommand's change handler. The project in the current directory was built by `/onecommand` and is
verified: every acceptance criterion has a passing test. Your job is to add the change **without losing that**.
A change built by hand, outside this flow, leaves the spec stale, gives new behaviour no criterion and lets an
old criterion break unnoticed — that is exactly what this command prevents.

Talk to the user in the language they wrote in. Keep interim messages to one line per step.

## Input

$ARGUMENTS — the change request, or one of:
- `--list` → `python3 "$OC_ROOT/hooks/change.py" list`, show it, stop.
- `--status` → `python3 "$OC_ROOT/hooks/change.py" show`, show it, stop.
- `--resume` → continue the open change at the step its status names (table in Step 0).
- `--abandon "<reason>"` → `python3 "$OC_ROOT/hooks/change.py" abandon --reason "<reason>" --restore-spec`, tell
  the user how to drop the code changes (`git checkout <base> -- .` or the change branch), stop.

Empty → ask: "Was soll sich an <project_name> ändern? Beschreibe es so, wie es der Kunde sagen würde."

## Step 0 — Locate everything

```bash
OC_ROOT="${CLAUDE_PLUGIN_ROOT:-$(python3 -c "import json,os;d=json.load(open(os.path.expanduser('~/.claude/plugins/installed_plugins.json')));print([e[0]['installPath'] for k,e in d['plugins'].items() if k.startswith('onecommand@')][0])" 2>/dev/null)}"
[ -f "$OC_ROOT/hooks/change.py" ] || OC_ROOT="$HOME/OneCommand"
PROJECT_DIR="$(pwd)"
test -f "$PROJECT_DIR/.onecommand-spec.json" || echo "NO_SPEC"
python3 "$OC_ROOT/hooks/change.py" list
```

`NO_SPEC` → this is not a OneCommand project. Say so and offer `/onecommand "<description>"` (which can
build inside an existing project) — stop.

An open change (status `planned`, `applied` or `failed`) and a new request → ask whether to continue the
open one (`--resume`) or abandon it. Never run two changes at once.

| Status of the open change | Continue at |
|---|---|
| `planned` | Step 2 (fill the patch) |
| `applied` | Step 4 (build) |
| `failed`  | Step 5 (heal, then check again) |

Every step passes `OC_ROOT` and `PROJECT_DIR` to the subagents it dispatches, like `/onecommand` does.

## Step 1 — Plan

Pick the kind: `feature` (new capability), `change` (existing behaviour works differently), `fix` (it does
not do what the spec says), `design` (look only), `content` (texts, images, prices), `removal`.

```bash
cd "$PROJECT_DIR"
git status --porcelain | head -5
python3 "$OC_ROOT/hooks/change.py" plan --request "<request in the user's words>" --kind <kind>
```

- Uncommitted changes → commit them first as their own commit (`git add -A && git commit -m "Stand vor <request>"`),
  so the change is one reviewable diff. No git repository → `git init` and commit the current state.
- Create a branch: `git switch -c change/<CHG-id>-<slug>`.
- The command prints the next free criterion id and how many passing criteria are protected. Warnings (no
  gate result, failed baseline) go to the user in one line — the change still runs.

## Step 2 — Write the spec patch (spec-analyzer, change mode)

Dispatch a subagent with the `spec-analyzer` skill (`skill-catalog.py read spec-analyzer --phase 1`) and this task:

1. Read `.onecommand-spec.json`, the change record (`python3 "$OC_ROOT/hooks/change.py" show --json`) and the code
   the change touches (routes, pages, schema). With a `blueprint`: `python3 "$OC_ROOT/hooks/blueprint.py" detect
   "<request>"` — a requested module that the blueprint knows brings its criteria (keep their `source` tags).
2. Fill the record's `spec_patch`, `areas`, `affected_pages`, `migration`, `version_bump` and `summary` by editing
   `.onecommand/changes/<CHG-id>.json` (format in `hooks/change.py --help`):
   - **New behaviour → new criteria** with ids from the printed next id on, written like Phase 1 criteria
     (observable, `verification` e2e/api, steps and expected). A `fix` gets a criterion that fails today and
     passes after the fix.
   - **Changed behaviour → `change`** the criterion under its id with the full new text; it keeps its `source`.
   - **Removed behaviour → `remove`** with a reason the customer would sign. Blueprint modules removed from
     `features` are excluded with that reason automatically.
   - `api_contract.endpoints` / `api_contract.types`, `pages`, `features`, `production_dependencies`, `entities`,
     `metrics`, `demo` (a new role needs a demo login), `performance_budget`, `monitoring` the same way.
   - `migration`: `needed` when the database schema changes; `destructive` when existing data could be lost
     (dropped/renamed column, type change, NOT NULL without default) — then a `data_plan` (backup, copy,
     backfill). Prefer additive migrations: new column nullable or with default, backfill, drop later.
   - `summary`: one or two sentences for the customer's CHANGELOG, in `ui_language`.
3. Do not edit `.onecommand-spec.json` directly — `change.py apply` refuses a spec that changed since `plan`.

Then show the user the plan in five lines at most:

```bash
python3 "$OC_ROOT/hooks/change.py" show
```

**Ask before continuing only when** the change removes something (`remove`), declares a destructive migration,
or changes the price/tier/roles model. Otherwise continue right away — the user asked for the change.

## Step 3 — Apply

```bash
python3 "$OC_ROOT/hooks/change.py" apply
```

Exit 1 → every `✗` line names the problem (missing criterion, id collision, removal without reason, a
validator of Phase 1 failing on the patched spec — the spec was restored). Fix the record, apply again (max 3).
After apply, regenerate the contract types when `api_contract` changed:
`python3 "$OC_ROOT/hooks/api-contract.py" types --spec .onecommand-spec.json`.

## Step 4 — Build only what changed

Read `areas` and `affected_pages` from the record and dispatch the agents of `/onecommand` Phase 2/3 that
the change needs — in parallel where they are independent:

| Area | Agent / skill |
|---|---|
| `frontend`, `design`, `content` | `frontend-agent` (with its Step 0 skills: oc-frontend-design, emil, unslop …) |
| `backend`, `database` | `backend-agent` (Codex, or Claude fallback per collab-protocol) — migration via the ORM (`prisma migrate dev --name <chg-slug>`), never `db push --accept-data-loss` |
| `integrations` | `live-integrations` / `error-monitoring` / `voice-agent` as the spec requires |
| `infrastructure` | `automation-installer` (only the parts the change touches) |

Every agent prompt contains: the change record (request, summary, spec patch), the list of criteria it must
make pass (new + changed), the affected pages, and this rule: **change only what the change needs; criteria
and tests of untouched behaviour stay as they are.** Reuse the project's components, tokens and patterns —
a change must look like it was always part of the product. With skills planned for the phase,
`skill-catalog.py for-phase 2` goes into the prompt as in a full build.

Then dispatch `acceptance-tester` (via `test-agent`, `MODE=change`): write a test for every new criterion and
update the test of every changed criterion (one line per edit in `.onecommand/test-changes.md` naming the
criterion and the change id). Tests of other criteria are not touched.

## Step 5 — Full gate and check

The gate always runs completely — a change in the checkout can break the login, and only the full run sees it:

```bash
bash "$OC_ROOT/hooks/quality-gate.sh" --stage all; echo "GATE_EXIT=$?"
python3 "$OC_ROOT/hooks/change.py" check
```

`check` exit 1 lists the problems: a regression (a criterion that passed before fails now), a new or changed
criterion without a passing test, a gate older than the change, an undeclared destructive migration, an
acceptance test edited without a log line. Heal with `self-healer` (via test-agent) — fix the application, never
the protected criteria or their tests — re-run gate and check. Max 5 rounds; after that report the open
problems and stop with the change in status `failed` (`/oc-change --resume` continues later).

Screenshot review: the tour regenerates `.onecommand/tour/review.md`. Review the screenshots of the
`affected_pages` as in Phase 4 (open, tick, note); for the others confirm that nothing changed visibly
(`→ ok: unchanged by <CHG-id>, checked`). `ui-tour.py review-status` must pass.

## Step 6 — Finish

```bash
python3 "$OC_ROOT/hooks/change.py" finish
git add -A && git commit -m "<CHG-id>: <summary>"
```

`finish` bumps `package.json` (feature/change → minor, fix/design/content → patch, removal → major unless the
record says otherwise) and adds the CHANGELOG entry. Append a section to `ONECOMMAND-DELIVERY.md`:

```markdown
## Änderung <CHG-id> — <request> (v<old> → v<new>)
<summary>
- Neue Kriterien: … · geändert: … · entfernt: … (Grund)
- Gate: bestanden · geschützte Kriterien: <N> weiterhin grün · Report: .onecommand/changes/<CHG-id>-report.md
- Migration: keine | additiv | destruktiv mit Datenplan: …
- Vor dem Livegang: <new env vars, new demo facts, monitoring/uptime additions>
```

Record what the change taught: fixes confirmed by the gate are already in `learnings.py` (self-healer); a
recurring mismatch between request and spec goes in with `python3 "$OC_ROOT/hooks/learnings.py" record …`.

## Report to the user

Three lines: what changed (summary), the proof ("Gate grün: <X> neue Kriterien, <N> bestehende weiterhin
grün"), and what they must do (merge the branch `change/<CHG-id>-…`, new environment variables, go-live steps).
