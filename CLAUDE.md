# OneCommand Plugin

OneCommand is a Claude Code plugin that builds complete, production-ready software systems from a single natural language prompt.

## Plugin Structure

```
.claude-plugin/plugin.json   # Plugin manifest
commands/                    # Slash commands (/onecommand, /oc-change, /oc-redesign, /onecommand-status, /oc-save, /oc-resume, /oc-doctor, /oc-update, /oc-ship, /oc-skills, /emil, /unslop)
skills/                      # Reusable skills invoked by agents and commands
agents/                      # Specialized agents for each build phase
orchestrator/                # parts of the orchestrator read only when needed (build targets, 3b steps)
hooks/                       # hooks.json (SessionStart auto-update) + build scripts (see below)
docs/superpowers/            # Design specs and implementation plans
```

## Commands

- `/onecommand "<prompt>"` — Build a complete software system from a description
- `/oc-change "<change>"` — Evolve a built project: spec patch with own criteria, only affected parts rebuilt,
  full gate, every criterion that passed before must still pass (`hooks/change.py`)
- `/onecommand-status` — Show current build phase progress
- `/oc-save` — Save build state so `/clear` is safe
- `/oc-resume` — Resume an interrupted build from the last completed phase
- `/oc-doctor` — Diagnose the installation (registry, commands, brain, Codex)
- `/oc-skills [topic]` — The skill library: every bundled and installed skill, searchable
- `/emil <task>` — Emil Kowalski's design-engineering skills (polish, animation, native feel, worst-case data)
- `/unslop <screen>` — Damir Sokolovsky's unslop: AI-looking UI into a designed interface (audit, direction, nine passes)
- `/oc-redesign <url> [wishes]` — Relaunch an existing website: read it, research the operator, rebuild it with admin software + CRM
- `/oc-update` — Install the latest release now (`check`, `status`, `off`, `on`)
- `/oc-ship` — Deploy (Vercel, Fly, Hetzner, Coolify), test the live URL, roll back on failure (`plan`, `check`, `rollback`, `status`)

## Workflow Overview

```
Phase 1: Spec          → spec-analyzer (incl. acceptance_criteria, validated) + stack-detector
Phase 2: Parallel      → frontend-agent (Claude, 3D scenes via web-3d) + backend-agent (Codex)
Phase 3: Integration   → integration subagent + live-integrations + error-monitoring + marketing-agent
Phase 4: Gate          → test-agent: quality-gate.sh static → acceptance-tester (Playwright) → e2e → tour + screenshot review → phone visit (perf) → monitoring probe; self-healer
Phase 5: Automations   → automation-installer skill
Phase 6: Exceed        → exceed-expectations + security-agent + demo-cleaner, then regression gate
Phase 7: Self-Improve  → self-improve-agent (writes to ~/.onecommand/memory/)
Phase 8: Delivery      → delivery-reporter skill
```

Every phase runs in subagents (`OC_ROOT` + `PROJECT_DIR` passed in each prompt); the orchestrator
never stops for `/clear`. auto-clear SAVE is a silent checkpoint after every phase.

## Quality Gate

- `hooks/quality-gate.sh --stage static|e2e|tour|all` is the only pass/fail verdict. Never decide it with
  `cmd | tee log; $?` — that is `tee`'s exit code. Output: `<project>/.onecommand/gate/result.json`.
- `hooks/acceptance-report.py validate` checks a spec's acceptance criteria; `report` maps Playwright
  results (test titles start with `AC-###`) onto them. A missing test counts as a failure.
- `hooks/test-quality.py lint|mutate` (gate steps `test-quality`, `mutation`): a test must act and assert its
  criterion's quoted texts/status codes; then a few of those texts are changed in the app source and the matching
  tests must fail (source restored, result cached; `OC_GATE_MUTATION=off` skips it).
- `hooks/api-contract.py` (gate step `contract`): `api_contract` in the spec → one generated TypeScript
  file both sides import; fails on hand-edited types, missing route handlers and untyped handlers/fetches.
- `hooks/ui-tour.py` (stage `tour`): demo seed, production start with fresh secrets, every page as every
  `demo.accounts` login, screenshots + `.onecommand/tour/review.md`; `review-status` must pass before delivery.
  Its design audit (`DESIGN_JS`: shipped fonts, code values, WCAG contrast, table lines, sidebar) adds
  measured findings that stay open until a re-run no longer finds them. It also reports every request to a
  third-party host (GDPR; allow-list `spec.allowed_third_parties`) and skips CMS back offices (/wp-admin).
- `hooks/i18n-check.py` (spec `locales`): gate step `i18n` (static) — catalogs complete per language, no empty,
  copied or placeholder-mismatched values, no hard-coded JSX text; step `i18n-live` (tour) — `<html lang>`,
  hreflang + x-default, a language switch to the same page, screenshots per language and
  `.onecommand/i18n/review.md`; `review-status` must pass before delivery. WordPress (spec `wordpress`): gettext
  calls with the right text domain, `.po` per language with an up-to-date `.mo`, no text in template markup;
  wp-gate.py runs both steps.
- `hooks/design-review.py prepare|check|status`: independent design review after the tour (Phase 4b and after 6b).
  `prepare` writes a packet (brief, screenshots, 10-item rubric); a fresh subagent that sees nothing else writes
  scores with evidence; `check` computes the verdict (bar 70/100, no item at 0–1, review bound to the current
  screenshots). `checkpoint.py verdict` requires it once prepared.
- `hooks/wp-gate.py`: quality-gate.sh hands specs with a `wordpress` section to it — PHP lint, WordPress security
  rules (escaping, nonces, prepared SQL, ABSPATH guard, no remote fonts/CDNs, plugin budget), the real site on PHP's
  built-in server + SQLite (core via git, cached in ~/.onecommand/cache/wordpress), acceptance tests, UI tour.
  `serve` starts the site locally. Skill: `wordpress-builder`.
- `hooks/ml-gate.py`: quality-gate.sh hands specs with build target `ml` to it — install, lint, tests,
  smoke training, metric ≥ `ml.metric.smoke_min`, model card, `POST /predict`. Same result.json.
- `hooks/dataset.py build|check|stats`: the user's own raw files → cleaned, PII-scrubbed, deduplicated,
  split dataset with manifest + datasheet. With `ml.from_scratch` the ML gate also checks the dataset,
  rejects pretrained weights in `src/`, requires a falling training loss and the weights file.
- `hooks/call-sim.py validate|run`: scripted test calls for phone assistants (spec `voice`) — AI disclosure,
  intents, facts, actions, handover, reply length, latency, built-in small-talk, complaint, follow-up and caller-identity probes, no TwiML `<Say>` or
  robotic speech engine, voice samples via `voice.tts_endpoint`, a pronunciation round trip via
  `voice.stt_endpoint`; run by the gate's `tour` stage.
  `dataset.py --task speech` checks voice recordings (own brand voice) and reports the hours per voice path.
- `hooks/redesign.py crawl|profile|facts|research|validate-research|photos|plan|check` (`/oc-redesign`, skill
  `redesign`): a Google share link / Maps profile is read as the old site (`profile`: Places API with
  `GOOGLE_MAPS_API_KEY`, else rendered once, else `--from-text`; without a website the profile is the only source,
  `redesign.header.call` = "Jetzt anrufen" tel: link); `photos` = the business's own photos (consent required) +
  free stock photos (Unsplash/Pexels, license + credit) per page slot; every plan adds the admin module
  `google-profile` (read via Places API without approval, write hours/posts/review replies after the owner's
  OAuth consent). An
  existing site → `facts.json` (every fact with its URL) + `research.json` (public business info only; the
  validator rejects private data, reviewer names, facts without source) → plan `website --context <industry>
  --with <industry> --with crm` with `spec.redesign` (facts, 301 redirects, findings). `check` fails without CRM,
  on an uncovered old URL, on a demo fact the facts already give; `--project-dir` also on shown facts missing in code.
- `hooks/handover.py manual|video|checklist|all|check` (Phase 8, delivery-reporter): the end customer's package in
  `.onecommand/handover/` — manual PDF from the tour screenshots (login, roles, every screen with its module
  features; Playwright prints it), walkthrough video via video.py with WebVTT chapters, go-live checklist (domain,
  secrets, demo logins, services, env vars, compliance with sources, integrations, demo facts, languages).
- `hooks/video.py probe|scenes|render|check`: website videos (ffmpeg) — cut, Ken Burns, MP4 + WebM + poster
  within `max_kb`; used by the `video-producer` skill when `spec.media.videos` is set.
- `hooks/scene3d.py inspect|check`: 3D scenes on websites (spec `media.scenes`) — glTF size, triangles, texture
  size and geometry compression per model, poster ≤ 200 KB, and per component reduced-motion handling, a
  no-WebGL fallback, lazy loading, an accessible name, HTML controls for configurators and credits for
  third-party models; used by the `web-3d` skill. Games use `threejs-builder`.
- `hooks/perf-gate.py validate|defaults|run` (stage `tour`, step `perf`, also in wp-gate): the phone visit —
  Lighthouse's mobile profile (412×823, CPU 4×, 150 ms, 1.6 Mbit/s, no cache), every static page against
  `spec.performance_budget.mobile` (LCP, FCP, CLS, TBT, JS/CSS/font/image/total KB, requests), Lighthouse category
  minimums from `performance_budget.lighthouse` (needs `lighthouse` in the project), audits with fixes as warnings.
  The top-level `lcp_ms`/`cls`/`page_kb` stay the UI tour's desktop budget. Report: `.onecommand/perf/report.md`.
- `hooks/monitoring-check.py validate|static|probe` (spec `monitoring`; skill `error-monitoring`, Phase 3):
  `static` (step `monitoring` in stage static) checks SDK, DSN from env, no `sendDefaultPii`, health route, probe,
  `.env.example`, `deploy/monitoring/` (GlitchTip); `probe` (stage tour) runs the production build against a local
  fake ingest and requires the test error without cookie/Authorization.
- `hooks/change.py plan|show|apply|check|finish|abandon|list` (`/oc-change`): change records in
  `.onecommand/changes/CHG-###.json` with a baseline (git, spec hash, acceptance verdicts) and a `spec_patch`
  (set/add/change/remove). `apply` validates (new criteria continue the ids, changed ones keep id and `source`,
  removals need a reason → `retired_criteria`, which `blueprint.py check` accepts) and re-runs the Phase 1
  validators, restoring the spec on failure. `check` after the full gate: no regression of a criterion that passed
  at the baseline, new/changed criteria pass, no undeclared destructive migration. `finish` bumps the version and
  writes CHANGELOG.md.
- Exit codes: 0 passed · 1 failed · 2 usage error · 3 not applicable (no package.json).
- `hooks/stack-versions.json` is the single list of pinned toolchain versions (Node, Docker images, `npx` scaffolders);
  `hooks/stack-versions.py check` (a test runs it) fails on `@latest`, a retired package or a differing version in
  agents/skills/commands/orchestrator; `check --online` tells when the list itself is outdated. Update the list, then the texts.

## Shipping

`hooks/ship.py deploy|plan|check|rollback|status` (command `/oc-ship`, spec section `ship`): refuses a failed
quality gate, remembers the live release, deploys (vercel CLI · flyctl · SSH + Docker Compose with
`releases/<id>` + `current` symlink · Coolify API v1), then checks the live URL — TLS, http→https, security
headers, Impressum/Datenschutz linked and filled, mixed content, `ship.pages`, `ship.health_path`, Playwright
tests tagged `@live` (read-only, never mutate production) — and rolls back + re-checks on failure. Output:
`<project>/.onecommand/ship/result.json` (`status` live · rolled_back · rollback_unverified · failed; `check` writes to `ship/check/`), report.md, history.jsonl.
Exit codes: 0 live · 1 rolled back · 2 preflight (nothing deployed) · 4 failed and not restored (incl. a rollback whose re-check failed). Tokens only
from the environment, redacted in every log. Never deploy unless the user asked for it.

## Domain Blueprints

`skills/domain-blueprints/blueprints/<id>.json` — 10 products (crm, shop, booking, helpdesk, projects, invoicing,
phone-assistant, website, recruiting, warehouse) and 13 industries (notary, law-firm, tax-advisor, medical-practice,
property-management, real-estate-agency, trades, restaurant, beauty-salon, fitness-studio, hotel, club, craft-shop) — hold modules, entities, roles, pages, acceptance
criteria per tier (mvp ⊂ pro ⊂ enterprise), `design`, `compliance` (§ sources) and `integrations`
(connectable / export_only / not_possible). `detect` plans combinations (`--with` product modules, `--context`
industry look and duties). No match → the spec needs a `domain_brief` (`blueprint.py brief`); `check` fails
without it.
`hooks/blueprint.py detect|expand|check`: spec-analyzer expands the matching blueprint and builds the
spec on top; `check` fails when a module or a blueprint criterion (`source` tag) is dropped. A website for an
industry (`expand website --context restaurant`) takes the industry's `website` block (guest-facing modules,
page names, public look) and only `compliance` rules whose `scope` is not `software` — unless a software
blueprint is in `--with` (redesign: website + industry + crm), then both. New
blueprints: add a JSON file — `tests/test_blueprint.py` validates schema and every tier expansion.

## Skill Plan

`hooks/skill-catalog.py` makes every build consider every skill. `scan` discovers bundled skills
(mapped to phases via `BUNDLED` in the script) and external ones (`~/.claude/skills`, project
`.claude/skills`, enabled plugins); the orchestrator decides each external skill in
`.onecommand/skill-plan.json`; `check` fails while one is undecided; `for-phase N` output goes into
every subagent prompt. Agents load skills with `skill-catalog.py read <skill> --phase N` (prints the
SKILL.md, records it in `.onecommand/skills-read.json`); `check-read N` fails for an assigned skill nobody
loaded, and `checkpoint.py phase N` refuses to save until it passes. Every agent has a "Step 0 — Load your
skills" and lists its bundled skills bare and as `onecommand:<name>`.
The library (`skill-catalog.py library [--search]`, `/oc-skills`) lists every bundled and installed skill;
`skills/LIBRARY.md` is generated from `BUNDLED` (`library --markdown`) and a test keeps it in sync. **A new bundled skill must be added to `BUNDLED`** — `install.sh` fails the
verification step otherwise.

## Auto-Update

`hooks/hooks.json` runs `hooks/update.py auto --quiet` at every SessionStart (startup and resume;
`update_interval_hours` 0 = every start), fast-forward only, rollback on failed install, skipped during a
running build, with local changes or on another branch. A commit that failed to install is not retried until
a newer one appears. install.sh also sets up a background job (`update.py schedule install`: launchd on
macOS, systemd user timer or cron on Linux) that runs `auto` at login and hourly, so Codex — which has no
session hooks — stays current too; the next session announces a background update once. A lock keeps the
hook, the job and `/oc-update` from overlapping. Tests set `ONECOMMAND_SCHEDULER=off` — never install a
real job from a test.

## Benchmark

`bench/run.py run --set core --skip-permissions` builds the prompts in `bench/prompts.json`
headless (`claude --plugin-dir . -p '/onecommand:onecommand "…"'`) and scores them; `compare`
against `bench/baselines/` shows regressions. Builds run sequentially (they share
`~/.onecommand/brain`). Use it to verify changes to skills, agents or the orchestrator.

`bench/token-budget.py --compare main` measures the instruction text a build loads per context (no build,
no model call). Keep it from growing: load every skill once (no frontmatter preload of bundled skills —
Step 0 reads them), put text only some specs need into a spec guide (`skills/<skill>/guides/<name>/GUIDE.md`,
`SPEC_GUIDES` in `hooks/skill-catalog.py`), and keep target-specific orchestration in `orchestrator/`.
`--repeat N` builds every prompt N times and reports the spread per prompt; `quality_score` (design findings,
open review items, weak tests, flaky tests, healing runs) separates green builds. `compare` works on per-prompt means.

## Build state and closing verdict

`hooks/checkpoint.py` keeps the build state in `~/.onecommand/brain` (the last build) **and** in
`<project>/.onecommand/build-state/` — `resume` restores a project's own state, so a second build never takes a
resume point away, and lists files an interrupted phase left behind. Phases 4 and 6 take their status from the gate.
`verdict` prints the closing banner: "Build Complete · verified" only when the gate passed, the screenshot review
is complete and a prepared design review passed; otherwise "NOT VERIFIED" with the reason. The user's prompt is
written to `~/.onecommand/prompt.txt` with the Write tool and read via `--prompt-file` — never pasted into a shell.
The company name in the banner is `COMPANY` in `hooks/checkpoint.py`.

`skills/craft` is the working method every phase agent loads (understand, decide with a reason, thin slice,
evidence, self-review, honest report); its guides `craft/spec|design|tests|healing` hold one bad and one good
example per role. German quick start: `docs/SCHNELLSTART.md`.

## Dependencies (required plugins)

These plugins must be installed for full functionality:
- `codex` — for backend code generation via Codex CLI (`/codex:setup`)
- `superpowers` — for `frontend-design`, `ui-ux-pro-max` skills
- `marketing-skills` — for landing page and documentation generation

## Memory

OneCommand stores learned patterns in `~/.onecommand/memory/`:
- `patterns.json` — successful app_type + feature + stack combinations
- `errors.json` — recurring errors and their fixes
- `stacks.json` — proven tech stack combinations with run counts
- `cross_learnings.json` — fixes recorded by Claude Code and Codex (`hooks/learnings.py record`)
- `evolved_rules.md` — learnings confirmed 3+ times (`hooks/learnings.py evolve`); the self-healer
  loads it before every healing round

Learned rules are never written into plugin files — those are replaced on every install and tracked
in git.

## Development

When modifying this plugin, files in `skills/` and `agents/` are the most important. Each skill has
exactly one instruction file, `skills/<name>/SKILL.md` — never add a second copy next to it (the
installer warns about them). Each file contains instructions for a specific phase of the build. The orchestrator is `commands/onecommand.md`.

Releasing: bump `version` in `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json` and
`PLUGIN_VERSION` in `install.sh` together. New skills must also be added to `BUNDLED_SKILLS` in
`install.sh` (the installer warns about unlisted skill directories). Test the installer against a
throwaway home: `HOME=$(mktemp -d) ./install.sh --verbose`.

Attribution: commits keep the signing identity that git is configured with (`user.name`, `user.email`,
`user.signingkey`) — never override the author with `-c user.name=…`/`--author`: an address GitHub cannot
match to the signing key shows every signed commit as "Unverified". The company (Urban Holding UG) is named
in LICENSE, NOTICE and PR descriptions, not as commit author. Commit messages, PR descriptions and comments
carry no AI attribution — no "Generated with …" line, no `Co-Authored-By` trailer, no session link. PR
descriptions end with `*Urban Holding UG · usc-software-ug.de*`.

Findings from a built project are fixed in the plugin (skills, agents, hooks), never in the built project.
To test a skill rule, use a throwaway copy, and never present it as the plugin's output. Showcase images come
unedited from real builds.

Design specs live in `docs/superpowers/specs/`.
Implementation plans live in `docs/superpowers/plans/`.
