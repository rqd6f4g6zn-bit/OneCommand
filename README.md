# OneCommand

**by [Urban Holding UG](https://usc-software-ug.de)**

Build complete, production-ready software systems from a single prompt.

One command. Eight phases. Working software.

**Neu hier? → [Schnellstart auf Deutsch](docs/SCHNELLSTART.md)** — Installation, erster Build, Dauer und Kosten,
Fehlerbehebung. · New here? Install below, then `/onecommand "<what you want>"`: a build takes about 50 minutes
and roughly 7–10 USD of model usage, asks at most one question and ends with a verdict you can trust —
"Build Complete · verified" or "NOT VERIFIED" with the reason.

<p align="center">
  <img src="docs/showcase/crm/02-dashboard.png" alt="NovaCRM — built from the prompt “CRM auf höchstem Niveau”" width="860">
</p>
<p align="center"><sub>NovaCRM — built from the four-word prompt <code>"CRM auf höchstem Niveau"</code> in 50 minutes.
<a href="docs/showcase/crm/README.md">All screenshots →</a></sub></p>

---

## Install

```bash
git clone https://github.com/rqd6f4g6zn-bit/OneCommand.git ~/OneCommand
cd ~/OneCommand
./install.sh            # add --dry-run to preview, --verbose for per-file output
```

The installer is idempotent and syncs by content: after `git pull`, re-run it and every changed
file reaches Claude Code and Codex — unchanged files are skipped. It needs `python3` and `rsync`.

Then restart Claude Code and run `/oc-doctor` to confirm the installation is healthy.

### Updates

OneCommand updates itself — nobody has to remember it:
- **at every Claude Code session start**, and
- **in the background at login and every hour** (macOS launchd, Linux systemd user timer or cron, set up
  by `install.sh`). This also keeps Codex current, which has no session hooks.

Each run checks the tracked branch of your checkout. When a newer release exists, it fast-forwards,
re-runs `install.sh` and rolls back automatically if that install fails. The next session says once that
an update arrived. It never updates while a build is in progress, when the checkout has local changes, or
when you are on another branch.

- `/oc-update` — update now · `/oc-update check` — only look · `/oc-update off|on` — toggle
- `/oc-update background off|on` — the hourly job (`./install.sh --no-background-update` skips it)
- Settings in `~/.onecommand/config.json`: `auto_update`, `update_branch`, `update_interval_hours`
  (0 = every start), `background_update`

## Usage

```bash
/onecommand "fitness app with login, workout tracking, and leaderboard"
/onecommand "SaaS dashboard with Stripe payments, team management, and analytics"
/onecommand "e-commerce store with product catalog, cart, checkout, and admin panel"
/onecommand "security monitoring system with alerting, logs, and user management"
/onecommand "real estate platform with listings, search, favorites, and agent portal"
```

## What Gets Built

OneCommand runs 8 phases automatically:

| Phase | What happens |
|-------|-------------|
| 1. Spec | Analyzes your prompt → structured project spec |
| 2. Frontend + Backend | Parallel generation: full UI + API + DB + auth |
| 3. Integration + Marketing | Connect systems, generate README + landing page |
| 4. Quality Gate + Acceptance | Build, lint, types, unit tests — then every acceptance criterion from the spec as a Playwright test against the running app; self-healing until green |
| 5. Automations | Git hooks, GitHub Actions CI/CD, Makefile |
| 6. Exceed Expectations | Dark mode, PWA, accessibility, security audit — then a final regression gate |
| 7. Self-Improvement | Learn from this run for better future builds |
| 8. Delivery | Complete report + deploy instructions |

The whole run needs no manual steps: every phase runs in its own subagent, so the build never
pauses for `/clear`. State is checkpointed to disk after each phase — if anything interrupts the
build, `/oc-resume` continues where it stopped.

## Definition of Done

Phase 1 writes **acceptance criteria** into `.onecommand-spec.json` — concrete, observable results per
feature ("after login, /dashboard shows heading 'Dashboard'", "GET /api/workouts without a session
returns 401"). Phase 4 turns each one into a Playwright test and runs it against the production
build with a real database. A build is only reported as complete when every `must` criterion
passes; otherwise the delivery report says **NOT VERIFIED** and lists what is open.

The verdict comes from `hooks/quality-gate.sh`, not from an agent's judgement:

```bash
bash hooks/quality-gate.sh --stage all --project-dir ~/Desktop/MyApp   # static → e2e → tour
# → .onecommand/gate/result.json, errors.txt, acceptance.md · .onecommand/tour/*.png, review.md
```

## Looks at What It Built

Green tests are not enough. A real CRM build passed all 43 acceptance tests and still showed
"Abschlussquote 100 %" above "5 gewonnen, 2 verloren" — the screenshots revealed it, no test did.
So every build now ends with what a reviewer does:

- **API contract** — the spec defines every endpoint's request and response; `hooks/api-contract.py`
  generates one TypeScript file that frontend (Claude) and backend (Codex) both import. The gate fails
  on edited types, missing routes and untyped handlers, and warns where code guesses field names.
- **Metrics with one definition** — every KPI has a definition, a period and a label in the spec; one
  server function computes it, every page shows the same label.
- **UI tour** — `quality-gate.sh --stage tour` loads the full demo data, starts the production build
  with fresh secrets, logs in with one demo account per role and screenshots every page on desktop and
  mobile. Server errors, lost sessions, "undefined"/"NaN" on screen, missing metric labels and mobile
  overflow are found automatically; the test agent then reviews every screenshot from a checklist
  until nothing is open. The screenshots go into the delivery report.

See [the CRM showcase](docs/showcase/crm/README.md) for the screenshots and what they revealed.

## Trains AI Models

"Trainiere eine KI, die unsere Support-Tickets nach Kategorie sortiert" builds a complete ML project
(`ml-agent`, `ml-builder` skill): data pipeline with a licensed sample, baseline, training with smoke
and full configs, evaluation, model card and a FastAPI inference service — for tabular data, text,
images, LLM fine-tuning (LoRA) and time series. `hooks/ml-gate.py` is its verdict: the smoke training
must actually learn (metric above `smoke_min`) and `POST /predict` must answer. The full training run
and the hardware it needs are listed in the delivery report.

### Your own model, from zero

Ask for an own model ("eigene KI von null mit unseren Daten") and OneCommand trains one without any
pretrained weights: `hooks/dataset.py` turns your files into a clean, documented dataset (personal data
replaced, duplicates removed, manifest with hashes, datasheet), the `scratch-lm` template trains an own GPT
with an own tokenizer, and the ML gate proves it: no pretrained weights in the code, the loss falls, the
model beats its baseline, the weights exist and the API answers.

```bash
python3 hooks/dataset.py build --input data/raw --out data/processed --task text
uv run python -m scratch_lm.train --config configs/cpu.yaml        # ~10 min on a laptop CPU
```

### Own image and video generators

"Eigener Bildgenerator mit unseren Produktfotos" trains a diffusion model from zero on your images (or clips):
`dataset.py --task images|videos` builds the dataset, the `scratch-diffusion` template trains a U-Net with
a DDIM sampler, and the gate checks that no pretrained weights are used, the loss falls, samples beat noise
and the API returns images or MP4 clips.

## AI Phone Assistant for Support

"KI-Telefonassistent für unseren Support" builds the whole line: phone number and webhooks, speech in and out
(cloud or self-hosted), a dialogue engine that answers from your own knowledge base, actions like order status,
tickets and callbacks, warm handover to your team, call log and analytics — and an own intent model trained on
your call transcripts. `hooks/call-sim.py` plays scripted test calls in the gate: the assistant must say it is
an AI, understand every intent, answer briefly and correctly, hand over when asked and stay within the latency
budget.

**A real voice, not a robot.** Every sentence is spoken by one neural voice (ElevenLabs or Azure Neural HD).
That includes the handover and DTMF replies, so callers never hear Twilio's built-in voice. Small talk such as
"Hallo?" is answered instead of "nicht verstanden". The assistant remembers the conversation, so "Wann kommt es
denn?" after an order number works. Complaints are recognised and become a ticket or a handover. Callers are recognised by their number. Address, payment or
cancellation changes still need a second factor (postcode, customer number or code), because a number can be faked. Before go-live, the gate saves every reply as an audio
sample for listening. Owners connect their number themselves in the setup wizard. They can keep the existing number with call
forwarding, take a new number or connect a SIP line. The wizard has a connection test, sets the webhook
automatically and offers a test call. A pronunciation test lets the speech recogniser write back what the voice
said. Company names, numbers and umlauts must be recognised, or the build fails.

For an **own brand voice**, the build delivers a recording script and guide. `dataset.py --task speech` checks
the recordings: sample rate, clipping, silence, and whether each transcript fits its clip. Every source needs a
recorded licence, and own recordings need the speaker's consent. YouTube and other platform content is rejected;
for a base model, use licensed corpora such as Common Voice or Multilingual LibriSpeech instead. It then reports
the hours of audio and which voice paths they support:

| Voice path | Hours of recordings |
|---|---|
| Voice clone at the provider | from 0.5 h |
| Own fine-tuned model on your server | from 1 h, 3 h for production quality |
| Training from scratch | from 24 h; with less audio the voice sounds robotic |

## Premium Websites, Videos Included

"Webseite im 100k-Preissegment" selects the enterprise tier of the `website` blueprint: design system,
motion, hero video, case studies, CMS with preview, page builder, image film, careers, i18n, SEO,
GDPR consent and WCAG 2.2 AA. The UI tour enforces a **performance budget** on every page (LCP, CLS,
transferred KB on first visit at 10 Mbit/s).

Videos are cut by OneCommand itself (`video-producer` skill, `hooks/video.py`): it finds scene cuts in
your raw footage, assembles the edit, turns photos into Ken-Burns shots or renders motion graphics when
there is no footage, and encodes MP4 + WebM + poster within a size budget.

```bash
python3 hooks/video.py scenes assets/raw/drone.mp4          # where to cut
python3 hooks/video.py render --plan video/plan.json --out-dir public/videos
python3 hooks/video.py check public/videos                   # formats, faststart, silent loops, budget
```

## 3D on Websites

"Webseite mit drehbarem 3D-Produkt", "Konfigurator", "3D-Hero" or "mit AR" adds scenes to `media.scenes`, and
the `web-3d` skill builds them: a 3D hero, a product viewer with AR (model-viewer), a configurator whose options
are real buttons and whose choice lands in the URL and the cart, a scroll-driven scene, 3D data or an animated
background. Three.js with React Three Fiber on Next.js, a bundled module on WordPress. Models are your own
files (CAD and FBX converted to glTF), built in code, or CC0 with a credits entry, and always optimised with
gltf-transform.

Every scene starts as a poster image, loads three.js only when it scrolls into view, keeps still for visitors
who switched motion off, falls back to the poster without WebGL and loads nothing from third-party servers.
`hooks/scene3d.py` checks that before Phase 2 ends:

```bash
python3 hooks/scene3d.py inspect public/models/sneaker.glb   # KB, triangles, textures, compression
python3 hooks/scene3d.py check --project-dir .               # every scene in media.scenes
```

Games are a different build type (`game-engine-selector`, `threejs-builder`). The `web-3d` skill and
`hooks/scene3d.py` are by Urban Holding UG.

## Changing a Built Project

A delivered project keeps changing: "Online-Zahlung dazu", "Farben wie im neuen Logo", "der Export rechnet
falsch". `/oc-change "<change>"` in the project folder does not rebuild and does not patch by hand:

1. **Plan** — the change becomes a patch to the spec: new behaviour gets new acceptance criteria, changed
   behaviour changes its criterion (same id, new revision), removed behaviour needs a reason.
2. **Build** — only the affected parts (frontend, backend, database migration, integrations), in the
   project's own components and design; tests only for the new and changed criteria.
3. **Prove** — the full gate runs, and `hooks/change.py check` fails when any criterion that passed before
   the change fails now, when a new criterion has no passing test, or when a migration would drop data that
   the change did not plan for.
4. **Finish** — version bump, CHANGELOG entry, a section in the delivery report, its own git branch.

```bash
python3 hooks/change.py plan --request "Online-Zahlung mit Stripe" --kind feature
python3 hooks/change.py apply      # after the spec patch is written
python3 hooks/change.py check      # after the build and quality-gate.sh --stage all
python3 hooks/change.py list       # every change with its status and version
```

## Fast on Phones

Every web build gets a performance budget, and the gate measures it the way Google does: every page loaded
on a phone (412×823, CPU four times slower, 150 ms, 1.6 Mbit/s, no cache). LCP, FCP, CLS, blocking time,
JavaScript, CSS, fonts, images, total weight and requests must stay within `performance_budget.mobile`;
Lighthouse scores within `performance_budget.lighthouse` (websites from tier pro). The report names the
largest element, the biggest files and the fix for each problem: an image four times too large, a lazy hero
image, a script that blocks the first paint, files without compression or cache headers, fonts from a
third-party server.

```bash
python3 hooks/perf-gate.py defaults --tier pro --kind website   # the budget spec-analyzer writes
python3 hooks/perf-gate.py run --project-dir .                  # phone visit → .onecommand/perf/report.md
```

## Error Monitoring

Errors after go-live reach the team, not only the visitor. Every web build with a backend reports to a
self-hosted [GlitchTip](https://glitchtip.com) (errors, uptime checks and e-mail alerts in one service, data on
the customer's server) through the official Sentry SDK: the DSN only from the environment, no IP addresses,
cookies or form data in the reports, a health route, and `deploy/monitoring/` with the compose file and a
step-by-step setup. The gate proves it: it starts the production build against a local stand-in for
GlitchTip, sends a test error through a token-protected probe and checks that it arrives without the
visitor's cookie or login header.

```bash
python3 hooks/monitoring-check.py static --project-dir .   # wiring
python3 hooks/monitoring-check.py probe --project-dir .    # test error through the production build
```

## WordPress Websites

Websites are built the way the customer wants. When the prompt does not say, OneCommand asks once: **custom
code** (Next.js — full design freedom, best performance, built-in CMS) or **WordPress**.
"WordPress Webseite für unser Restaurant" builds a WordPress site, not a Next.js app. You get:

- a block theme generated from the design brief, with tokens in `theme.json` and self-hosted fonts;
- a site plugin for post types, custom blocks and settings;
- curated, locked patterns, so editors cannot break the design;
- privacy without third-party requests (no emoji CDN, no Gravatar, no Google Fonts);
- hardening (no user enumeration, no XML-RPC, escaped output, nonces);
- WooCommerce for the German market;
- demo content, deployment and handover.

`hooks/wp-gate.py` runs the real site on PHP + SQLite with no Docker, then the acceptance tests and the UI tour.
`python3 hooks/wp-gate.py serve` starts it locally. A website for an industry ("Webseite für unsere Kanzlei")
gets that industry's own pages: menu with allergens for a restaurant, practice areas and fee information for
a law firm, listings with energy data for an estate agent. See
[the WordPress showcase](docs/showcase/wordpress-restaurant/README.md), built from one sentence.

## Goes Live, Tested

`/oc-ship` deploys the finished build to **Vercel**, **Fly.io**, **Hetzner** (any server with Docker
Compose) or **Coolify** — and only calls it live when the public URL passes:

- **SSL**: trusted certificate, TLS 1.2+, enough days left; `http://` redirects to `https://`
- **Security headers**: HSTS, Content-Security-Policy, nosniff, frame protection, Referrer-Policy
- **Impressum and Datenschutz**: linked from the home page, reachable, no placeholders, the operator's name
- **No mixed content**, every public page and the health endpoint answer
- **Acceptance tests tagged `@live`** (read-only) run against production

A failing check rolls the platform back to the release that was live before and checks that one again.
`/oc-ship plan` lists what is still missing (token, server, domain), `/oc-ship check <url>` tests any site,
`/oc-ship rollback` restores by hand. Tokens stay in your environment; on Hetzner the `.env` never
leaves the server.

## Knows the Domain

Short prompts are enough. OneCommand ships 23 domain blueprints — **products** (CRM, online shop, appointment
booking, helpdesk, project management, invoicing, AI phone assistant, corporate/premium website, recruiting,
warehouse) and **industries** (notary, law firm, tax advisor, medical practice, property management, real-estate
agency, trades, restaurant, hair & beauty salon, fitness studio, hotel & holiday flat, club, craft shop). Each holds what a professional in that field expects: modules with acceptance criteria,
legal duties with their source, honest integrations (what an app cannot connect to) and a design direction for the
industry. "Software für unser Notariat" or "Webseite für unser Restaurant" is a complete brief. For any other
industry the spec must carry a researched domain brief before the build starts.

| Prompt says | Tier | Example: CRM |
|---|---|---|
| "MVP", "erste Version", "einfaches CRM" | mvp | 7 modules · 21 criteria · 4 metrics |
| nothing about scope | pro | 16 modules · 39 criteria · 5 metrics (roles, leads, import, reports, e-mail, GDPR …) |
| "höchstes Niveau", "Enterprise", "wie Salesforce" | enterprise | 22 modules · 47 criteria · 6 metrics (+ automations, API, SSO, multi-tenancy …) |

```bash
/onecommand "CRM auf höchstem Niveau"
```

Anything you add to the prompt is built on top; modules you explicitly don't want are left out and
noted in the delivery report.

## Uses Every Skill You Have

Phase 1 builds a skill plan from **all** available skills — OneCommand's bundled ones and every
skill you installed yourself (`~/.claude/skills`, project `.claude/skills`, other enabled plugins
such as superpowers or marketing-skills). Each external skill gets an explicit decision: which phase
uses it and for what, or why it does not fit this project. Every phase's agents receive the skills
assigned to them. The plan is saved to `.onecommand/skill-plan.md` in the project.

## Benchmark

`bench/run.py` measures OneCommand itself: it builds fixed prompts headless and scores each build
from the gate verdict, the acceptance ratio and the completed phases (0–100), plus time and cost.

```bash
python3 bench/run.py run --set core --skip-permissions   # 3 web apps, ~2-3 h, sandbox/VM only
python3 bench/run.py compare bench/baselines/v1.5.0.json bench/results/<run-id>/results.json
```

Run it before and after changing a skill or agent — a lower score is a regression.

One green build proves little. `--repeat 3` builds every prompt three times and reports mean, spread and pass
rate per prompt; a prompt counts as repeatable when every run is verified and the quality score moves by at
most 10 points. The **quality score** separates green builds from each other: it starts at 100 and loses
points for design findings of the UI tour, open review items, tests that only half prove their criterion,
flaky tests and healing rounds.

```bash
python3 bench/run.py run --set core --repeat 3 --skip-permissions   # 9 builds, ~8 h
```

Headless builds (`claude -p '/onecommand:onecommand "…"'`) should set
`CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`: Claude Code can run parallel phase agents in the background,
and without it the CLI stops waiting after 600 s. `bench/run.py` sets it.

| Benchmark build | Prompt | Score | Acceptance | Time |
|---|---|---|---|---|
| Notes app (v1.5.0) | 2 sentences | 100 | 18/18 | 50 min |
| CRM enterprise (v1.6.0) | "CRM auf höchstem Niveau" | 100 | 43/43 | 50 min |

## Troubleshooting

| Symptom | Meaning | What to do |
|---|---|---|
| Build interrupted (terminal closed, limit reached) | State is saved in the project after every phase | `/oc-resume` inside the project folder — also when another build ran in between |
| "NOT VERIFIED" at the end | Gate, screenshot review or design review did not pass | `/oc-resume`; `.onecommand/gate/errors.txt` starts with what happened and the next step |
| `OC_ROOT=NOT_FOUND` | Claude Code cannot find the plugin | re-run `./install.sh`, restart Claude Code, `/oc-doctor` |
| "node_modules is missing" | A gate stage ran without the install | run the gate with `--stage all` |
| Browser revision mismatch | `@playwright/test` and the installed browser differ | the gate pins the matching version itself; otherwise `npx playwright install chromium` |
| "tests do not prove their criterion" | Green tests that checked nothing | none — the build rewrites them; the gate no longer accepts them |

## Output

- **Full frontend** (Next.js + Tailwind + shadcn/ui) — all pages, components, mobile responsive
- **Complete backend** (API routes, auth, DB schema, migrations, seed data)
- **Acceptance suite** (`e2e/acceptance/`, one Playwright test per criterion, runnable with `npx playwright test`)
- **Automation** (Git hooks, GitHub Actions, Makefile)
- **Documentation** (README, CHANGELOG, landing page)
- **Security** (OWASP audit, rate limiting, input validation)
- **Extras** (dark mode, PWA, error boundaries, loading skeletons, accessibility)

## Commands

| Command | Description |
|---------|-------------|
| `/onecommand "<prompt>"` | Build a complete software system |
| `/oc-change "<change>"` | Evolve a built project: own criteria for the change, only affected parts rebuilt, full gate, no regression |
| `/onecommand-status` | Show current build phase progress |
| `/oc-save` | Save build state so `/clear` is safe at any moment |
| `/oc-resume` | Continue an interrupted build from the last phase |
| `/oc-doctor` | Diagnose the installation and print exact fixes |
| `/oc-skills [topic]` | Skill library: every bundled and installed skill, searchable by topic |
| `/emil <task>` | Emil Kowalski's design-engineering skills in one command: polish, animations (build, review, audit, performance), native feel on phones, worst-case data, prototypes |
| `/unslop <screen, file or URL>` | Damir Sokolovsky's unslop: turns vibecoded, AI-looking UI into a designed interface — slop audit, direction, nine passes, story video on request |
| `/oc-redesign <url> [wishes]` | Relaunch an existing website: read it, research the operator (public business info, every fact with source), rebuild it with admin software and CRM |
| `/oc-update` | Install the latest OneCommand now (also happens automatically) |
| `/oc-ship` | Deploy to Vercel, Fly.io, Hetzner or Coolify, test the live URL, roll back on failure |

Builds are written to `~/Desktop/<ProjectName>` — never into the plugin folder. If the current
directory already contains a OneCommand spec, that directory is used instead (resume case).

## Requirements

- **Claude Code** with this plugin installed
- **Node.js 22+** (24 recommended; generated projects target the versions in `hooks/stack-versions.json`)
- **python3** and **rsync** (for `install.sh`)
- **Codex CLI** for backend generation: `/codex:setup` (recommended, not required)
- **Required plugins**: `superpowers`, `marketing-skills`
- **Optional**: PostgreSQL (for local DB-backed apps), Docker

## Self-Improvement

Every run stores learned patterns in `~/.onecommand/memory/`. Over time, OneCommand makes better stack decisions and produces fewer errors on the first attempt.

## License

OneCommand is **proprietary software** — Copyright © 2026 Urban Holding UG, all rights reserved
([LICENSE](LICENSE), German version governs). Public visibility of the code is not a license: copying, forking,
redistribution, modification and competing products need written permission.

**No AI use of this code.** Training, fine-tuning or evaluating AI models, datasets, embeddings or retrieval
indexes, scraping / text and data mining and AI-assisted rebuilds are prohibited. Text and data mining is reserved
under § 44b(3) UrhG and Art. 4(3) Directive (EU) 2019/790, machine-readable in [`ai.txt`](ai.txt),
[`.well-known/tdmrep.json`](.well-known/tdmrep.json) and the license header of every script. Running OneCommand
as intended with Claude Code or Codex is allowed; turn off model-training data sharing with your provider.

Versions up to 1.21.0 were released under the MIT License, which still applies to copies of those versions.
Bundled third-party skills keep their own licenses: `skills/emil` (MIT, Emil Kowalski) and `skills/unslop`
(CC BY 4.0, Damir Sokolovsky). Licensing requests: [usc-software-ug.de](https://usc-software-ug.de).

Websites that OneCommand builds reserve AI training the same way by default (`robots.txt` for training crawlers,
`ai.txt`, TDMRep) while staying visible to AI search; `"ai_training": "allow"` in the spec turns it off.

---

<p align="center">
  <b>OneCommand</b> — built by <a href="https://usc-software-ug.de"><b>Urban Holding UG</b></a><br>
  <sub>Copyright © 2026 Urban Holding UG · Alle Rechte vorbehalten · All rights reserved</sub>
</p>
