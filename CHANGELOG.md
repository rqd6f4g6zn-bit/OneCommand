# Changelog

All notable changes to OneCommand. Versions follow `.claude-plugin/plugin.json`.

## [1.22.0] — 2026-12-15

### Changed
- **License: proprietary instead of MIT.** `LICENSE` (German, governing, with English translation): all rights
  reserved by Urban Holding UG; use only with a written license; no copying, forks, redistribution, derivative
  works or competing products. Versions up to 1.21.0 stay under MIT. `skills/emil` (MIT) and `skills/unslop`
  (CC BY 4.0) keep their own licenses.
- **AI ban:** no training, fine-tuning, datasets, embeddings/RAG indexes, scraping/TDM or AI-assisted rebuilds.
  TDM reservation under § 44b(3) UrhG, machine-readable in `ai.txt`, `.well-known/tdmrep.json`, `robots.txt` and an
  SPDX license header in every script under `hooks/`.
- Manifests declare `LicenseRef-UrbanHolding-Proprietary`; the installer now ships `LICENSE` and `NOTICE` with
  every installed copy.

### Added
- Built websites reserve AI training by default (exceed-expectations step 8): training crawlers blocked in
  `robots.txt`, `ai.txt`, `.well-known/tdmrep.json`, `tdm-reservation` meta tag; AI search bots stay allowed.
  `"ai_training": "allow"` in the spec turns it off.

## [1.21.0] — 2026-12-05

Release of everything since 1.16.0: PRs 7–15 in one update. 1.17.0 to 1.20.0 below were numbered in their pull
requests and never released on their own; this entry holds the six pull requests that carried no number of their
own. Built projects can now go live with one tested command, relaunch an existing website, speak several languages
and come with a handover package; builds load a third less instruction text and say honestly whether they are
verified.

### Added
- **`/oc-ship`** (`hooks/ship.py`): deploys to Vercel, Fly.io, Hetzner (SSH + Docker Compose, releases with a
  `current` symlink, `.env` stays on the server) or Coolify (API v1). Afterwards it checks the live URL: TLS
  certificate and expiry, http→https redirect, security headers (HSTS, CSP, nosniff, frame protection,
  Referrer-Policy), Impressum and Datenschutz linked from the home page and filled (§ 5 DDG), mixed content,
  `ship.pages`, `ship.health_path`, and the Playwright tests tagged `@live`. A failing check rolls back to the
  release that was live before and checks it again. `plan`, `check <url>`, `rollback`, `status`.
- Spec section `ship` (spec-analyzer), `@live` tag for read-only acceptance tests (acceptance-tester),
  `make ship` (automation-installer), ship status in the delivery report, `/oc-doctor` checks the command.
- **`/oc-redesign <url> [wishes]`** (`hooks/redesign.py`, skill `redesign`): reads an existing website completely
  (sitemap, internal links, robots.txt, images, PDFs, brand colours, fonts, platform, weaknesses), researches the
  operator from public business sources only (the validator rejects private data, reviewer names and facts without
  a source), plans `website --context <industry> --with <industry> --with crm` with `spec.redesign` (facts with
  their URL, 301 redirects for every old URL, findings) and rebuilds it — always with admin software and CRM.
  `redesign.py check` runs in Phase 1 and Phase 6. The delivery report gets "Herkunft der Inhalte".
- **Several languages** (`spec.locales`, `hooks/i18n-check.py`): gate step `i18n` (catalogues complete per
  language, no empty, copied or placeholder-mismatched values, no hard-coded JSX text) and `i18n-live` in the tour
  (`<html lang>`, hreflang + x-default, a language switch to the same page, translated slugs, screenshots per
  language, `review-status`). WordPress through gettext and `.po`/`.mo`.
- **Handover package for the end customer** (`hooks/handover.py`, Phase 8): manual PDF from the tour screenshots,
  walkthrough video with WebVTT chapters, go-live checklist.
- **Five industry blueprints:** `beauty-salon`, `fitness-studio`, `hotel`, `club` (Verein), `craft-shop` — each
  with modules over mvp/pro/enterprise, compliance with sources and a `website` block.
- **Hollow tests no longer pass.** `hooks/test-quality.py` (gate steps `test-quality` and `mutation`): every
  acceptance test must perform its criterion's steps and assert the texts and status codes the criterion quotes;
  then the gate changes a few of those texts in the app's source and the matching tests must turn red. Found by an
  experiment: a suite that only opened pages passed the gate 3/3 with a broken feature.
- **Working method for every agent.** New bundled skill `craft` with role guides (`craft/spec`, `craft/design`,
  `craft/tests`, `craft/healing`), each with one bad and one good example.
- **Independent design review.** `hooks/design-review.py`: a fresh reviewer that sees only the brief and the
  screenshots scores a 10-item rubric; the script computes the verdict.
- **Honest ending.** `checkpoint.py verdict` prints "Build Complete · verified" only for a verified build, otherwise
  "NOT VERIFIED" with the reason. Phases 4 and 6 take their status from the gate.
- **Safe resume.** Build state is also kept per project, so a second build no longer wipes the first one's resume
  point; files of an interrupted phase are listed for checking instead of being skipped.
- **Benchmark repeatability.** `bench/run.py run --repeat N`, a quality score that separates green builds.
- **Pinned toolchain.** `hooks/stack-versions.json` replaces `@latest`; Node 24 image; `shadcn` instead of the
  retired `shadcn-ui`; the development database listens on localhost only.
- **German quick start** (`docs/SCHNELLSTART.md`) and a troubleshooting table in the README.
- **Spec guides.** Parts that only some specs need moved into guides that load when the spec needs them and
  that `check-read` then requires like the skill itself (`SPEC_GUIDES` in `hooks/skill-catalog.py`):
  `live-integrations/oauth`, `/push`, `/flutter-login`; `acceptance-tester/wordpress`,
  `self-healer/wordpress`, `exceed-expectations/wordpress`. spec-analyzer's game and OS field definitions
  are guides it loads when it detects such a project. `verify-bundled` fails when a guide file is missing.
- **`bench/token-budget.py`** measures the instruction tokens of a build per context (orchestrator, each
  agent and runner) for a scenario (`website`, `wordpress`, `web-app`), for any git ref; `--compare <ref>`
  shows the change, `--api` counts exactly with count_tokens.

### Changed
- **Company name: Urban Holding UG** instead of USC Software UG (LICENSE, NOTICE, README, manifests, installer
  banner, `/oc-doctor`, build banner, footers of built projects, API-contract header). The website address stays
  `usc-software-ug.de` for now.
- **Fewer tokens per build, same instructions.** A website build loads about a third less instruction text
  (≈ 196k → 128k tokens before the later additions, `bench/token-budget.py --compare 1bcd602`), and the orchestrator conversation that is read again on every turn
  shrinks by about two thirds. No rule was shortened or dropped.
- **Every skill is loaded once per agent.** Agent frontmatters no longer preload bundled skills: Claude Code
  injected their full text at startup, and Step 0 loaded the same text again with `skill-catalog.py read`
  (the read `check-read` verifies). Every agent's Step 0 now says to load a skill once and apply it.
- **Phase runners load their skill through the catalog only.** The template read `SKILL.md` directly and the
  pasted `for-phase` list loaded it a second time.
- **Spec work and the delivery report run in subagents.** spec-analyzer, domain-blueprints and stack-detector
  run in an Opus spec runner that also fixes the spec against the spec gates; the orchestrator still
  runs the gates for the verdict. delivery-reporter runs in a phase runner. Their text no longer stays in
  the orchestrator conversation for the rest of the build.
- **The orchestrator keeps what every build needs.** Game, ML, OS, mobile, voice and video dispatch moved to
  `orchestrator/build-targets.md` (read only for those targets, routing table stays inline); the Phase 3b
  integration steps and Docker templates moved to `orchestrator/integration.md`, read by that subagent.
- Gate messages name the real cause: missing install is reported at once (no more "database not ready" retries),
  a browser revision mismatch is fixed automatically, and `errors.txt` starts with "WAS IST PASSIERT".
- The prompt is written to a file and read with `--prompt-file`; apostrophes and quotes no longer break commands.
- Commits keep the signing git identity, so GitHub shows them as verified.
- `blueprint.py`: a website with software in `--with` takes the duties of both.
- The spec runner also runs `perf-gate.py`, `monitoring-check.py`, `i18n-check.py` (and `redesign.py` for
  relaunches) and loads `craft` first; `stack-versions.py` also checks `orchestrator/`.

## [1.20.0] — 2026-12-05

A built project can change without losing its proof.

### Added
- **`/oc-change "<change>"`** (`commands/oc-change.md`): evolves a project OneCommand built. The request becomes a
  change record with a baseline, a spec patch is written (new behaviour → new criteria, changed behaviour → the
  criterion under its id with a new revision, removals with a reason), only the affected parts are rebuilt by the
  Phase 2/3 agents, tests are written for the new and changed criteria only, the full gate runs, and the change
  ends with a version bump, a CHANGELOG entry, a section in the delivery report and its own git branch. It asks
  first only for removals, destructive migrations and changes to roles or prices.
- **`hooks/change.py plan|show|apply|check|finish|abandon|list`**: records in `.onecommand/changes/CHG-###.json`
  (baseline: git commit, spec hash, acceptance verdicts, version), the spec before each change in
  `.onecommand/spec-history/`. `apply` refuses an empty patch, a feature or fix without a criterion, colliding or
  out-of-order ids, a changed `source` tag, removals without a reason and replacing `acceptance_criteria` or
  `api_contract` wholesale, then re-runs the Phase 1 validators and restores the spec when one fails. `check`
  requires a full gate run after the change and fails on a regression (a criterion that passed at the baseline
  fails now), a new or changed criterion without a passing test, a silent test edit, or a migration that drops or
  retypes data without a declared data plan.
- `retired_criteria`: criteria removed by a change keep their text, reason and change id; `blueprint.py check`
  accepts a retired blueprint criterion instead of reporting it as dropped.
- test-agent `MODE=change`; the delivery report points to `/oc-change`; Codex orchestrator change mode; `/oc-doctor`
  checks the command.

## [1.19.0] — 2026-12-05

Fast on phones, and errors after go-live reach the team.

### Added
- **Phone visit in the gate** (`hooks/perf-gate.py`, stage `tour`, step `perf`): every static page of the spec loaded
  like Lighthouse's mobile profile — 412×823, CPU 4× slower, 150 ms, 1.6 Mbit/s, no cache, a fresh browser per page,
  the demo login for pages behind it. Measures FCP, LCP (with the element), CLS, TBT, requests and bytes per type
  and checks them against `performance_budget.mobile`. The UI tour's desktop check measured 10 Mbit/s without
  CPU slowdown, where a 1 MB hero image and 600 KB of JavaScript still passed.
- **Audits with fixes** (warnings): images more than twice the shown size, JPEG/PNG over 100 KB, a lazy-loaded LCP
  image, text files without gzip/brotli, static files without a long cache, blocking scripts in `<head>`,
  third-party hosts. `.onecommand/perf/report.md` lists them per page with the biggest files.
- **Lighthouse scores** when `performance_budget.lighthouse` sets minimums (websites from tier pro, apps on
  enterprise): Lighthouse runs on the first three pages with Playwright's Chromium; acceptance-tester adds
  `lighthouse` as a devDependency. Checked against Lighthouse 13.7.
- **`perf-gate.py defaults --tier --kind app|website`**: the budget spec-analyzer writes into every web spec. The
  `website` blueprint carries it per tier. WordPress sites get the phone visit in `wp-gate.py` too.
- **error-monitoring skill** (Phase 3, spec `monitoring`): the official Sentry SDK reporting to a self-hosted
  GlitchTip (errors, uptime checks, e-mail alerts, data on the customer's server). Covers the Next.js wiring
  (`instrumentation.ts`, `onRequestError`, client through a tunnel, no build telemetry), a `scrubEvent` that
  removes cookies, auth headers, form bodies, e-mail addresses and IBANs, a health route with a token-protected
  probe, `.env.example`, `deploy.sh` setting `SENTRY_RELEASE`, and `deploy/monitoring/` with GlitchTip's compose
  file (secrets from `.env`) and a setup guide with uptime checks, alerts, retention and the privacy-policy sentence.
- **`hooks/monitoring-check.py`**: `static` (gate step `monitoring`) checks the wiring; `probe` (stage `tour`)
  starts the production build against a local stand-in for GlitchTip and requires the probe error, no event
  for a wrong token, and no cookie or Authorization header in the event. Checked against `@sentry/node` 10.78.
- Delivery report: "Performance (Handy)" with the page table and Lighthouse scores, "Monitoring" with the
  go-live checklist.

### Changed
- `performance_budget` also takes `mobile`, `lighthouse`, `pages` and `max_pages`; the UI tour accepts them.
- The gate's `tour` stage runs the phone visit even when the spec has no `demo` section.

## [1.18.0] — 2026-11-21

Websites can show their product in 3D without getting slow.

### Added
- **web-3d skill** (`skills/web-3d`, by Urban Holding UG): 3D for websites and web apps, six kinds of scene: hero, product viewer
  with AR (model-viewer), configurator, scroll scene, 3D data, background. Three.js with React Three Fiber and
  Drei on Next.js, a bundled ES module on WordPress. It covers where models come from (the user's files incl.
  CAD/FBX via Blender, code, CC0 with credits), gltf-transform optimisation (Meshopt, WebP, 2048 px), a
  `Scene3D` wrapper (poster first, lazy import on scroll, reduced motion, error boundary and WebGL check),
  canvas rules (no `Environment preset` or default fonts from a CDN, local Draco/KTX2 decoders, demand frame
  loop, capped pixel ratio) and accessibility (HTML controls, aria-live summary, text twin of 3D data).
- **`hooks/scene3d.py inspect|check`**: reads glTF/GLB with the standard library (size incl. external files,
  triangles incl. GPU instancing, texture pixel size from PNG/JPEG/WebP/KTX2/AVIF headers, compression) and checks
  every scene in `spec.media.scenes` against its budget, plus poster, reduced motion, no-WebGL fallback, lazy
  loading, accessible name, configurator controls and credits. Writes `.onecommand/scene3d.json`.
- **Phase 1:** spec-analyzer plans `media.scenes` when the prompt asks for 3D. **Phase 2:** the skill plan
  assigns `web-3d` for those specs, the frontend agent builds the scenes and Phase 2 ends only when
  `scene3d.py check` passes (Claude Code and Codex orchestrator).

### Changed
- The UI tour starts Chromium with SwiftShader, so WebGL also renders in headless screenshots on machines without a GPU instead of the
  fallback.

### Fixed
- `threejs-builder`: the instanced trees were positioned in a `useMemo` before the ref existed, so all trees
  stood at the origin; the rocks got new random positions on every render. Both are set once now.

## [1.17.0] — 2026-11-21

Built screens stop looking AI-generated.

### Added
- **unslop skill** (`skills/unslop`): [unslop](https://github.com/heydamir/unslop) by Damir Sokolovsky
  ([@heydamir](https://x.com/heydamir)), CC BY 4.0, upstream commit `620163e`, bundled unchanged with its
  references, reference images and scripts. It finds the usual tells (purple gradients, glows, gradient text, emoji
  labels, "New ✨" badges, uppercase tracked labels, pulsing elements, uneven spacing), sets a direction from the
  product and fixes the screen in nine passes: spacing, color, icons, copy, type, layout, details, visuals, motion.
- **Phase 2:** the frontend-agent loads `unslop` on every web build, WordPress included (mandatory,
  `check-read 2`). The five direction lines go into `.onecommand/design.md` next to the brief, and every page is
  built by the passes.
- **Phase 6:** an Unslop pass in `exceed-expectations` audits every page against `signs.md` with the tour
  screenshots and fixes what it finds.
- **Inside a build nobody is asked:** the direction is written down instead of waiting for approval,
  unverifiable claims are removed and listed, and no paid image generation starts. OneCommand's own rules win
  where they differ (self-hosted fonts, mono only for copyable values, motion from `emil`).
- **`/unslop <screen, file or URL>`** runs the skill as written: audit, direction, wait for the user, then the
  passes; a story video on request (Playwright and ffmpeg).

### Fixed
- `install.sh` excluded every file named `LICENSE` or `NOTICE` from the plugin copy, so bundled third-party skills
  (emil, unslop) were installed without their licence. Only the repository root's files are excluded now.
- CI: the end-to-end job runs on `ubuntu-24.04`. `ubuntu-latest` moved to 26.04, where the pinned Playwright
  1.56.1 cannot install Chromium.

## [1.16.0] — 2026-10-12

Updates arrive without anyone remembering them.

### Changed
- **Every session start.** The SessionStart hook checks for a newer release at every start, both startup and
  resume. Before, it checked at most every 6 hours. `update_interval_hours` defaults to 0, and existing
  installs move from the old default of 6 to 0 once.

### Added
- **Background updates.** `install.sh` sets up `update.py schedule install`, which runs the updater at login
  and every hour:
  - macOS: a launchd agent;
  - Linux: a systemd user timer, or a crontab entry when systemd is not available.

  Codex, which has no session hooks, is now current at every start too. The job keeps the installing shell's
  PATH, so git and the codex CLI are found.
- **The next session reports a background update once:** "updated in the background: vX → vY".
- **A lock** keeps the session hook, the background job and `/oc-update` from updating at the same time.
- **Switching it off:** `/oc-update background off|on`, `./install.sh --no-background-update`, or
  `"background_update": false` in `~/.onecommand/config.json`. `update.py status` shows the job.

## [1.15.0] — 2026-10-12

What a real test build taught: "WordPress Webseite für unser Restaurant Trattoria Luna in Hamburg", built end to
end with 1.14.0 (gate passed, 31/31 automated criteria). Every gap it found is fixed in the plugin, not in the site.

### Added
- **Industry websites.** Every industry blueprint has a `website` block. "Webseite für unser Restaurant" now gets
  the guest-facing modules with acceptance criteria:
  - restaurant: menu with allergens and filters, opening hours with structured data, table request, events,
    vouchers;
  - law firm, notary, tax advisor, medical practice, property management, real-estate agency and trades: their
    own modules (practice areas, team, appointment and damage requests, listings with energy data, service
    area, emergency service …).

  The block also renames the generic pages (`/leistungen` → `/speisekarte`), leaves out modules that do not
  fit (no case studies for lawyers or doctors) and gives the public site's look. Before, the site was a
  generic agency website with the duties of the business software.
- **`compliance[].scope`.** `software` rules (cash register, deadline control, working time) are left out of a
  website, and website duties of the profession (advertising rules, Impressum details, consumer arbitration,
  consent for embeds) are added with their sources.
- **WordPress criteria fit WordPress.** `platforms.wordpress.criteria_overrides`: the contact form posts to
  admin-post.php, the feed is `/feed/`, and consent covers external media instead of analytics. The demo
  administrator comes first, and `/wp-admin/` is no longer a page of the site.
- **`demo_facts`.** Every invented business fact (address, owner, VAT ID, hours, prices, menu) is listed in the
  spec, and the delivery report turns it into a "Vor dem Livegang ersetzen" checklist. Invented reviews,
  ratings and awards are not allowed (UWG § 5).
- **emil guides are loaded and checked.** `skill-catalog.py read emil/<guide>`. `check-read` fails while
  phase 2 lacks `emil-design-eng`, `animate`, `mobile-native` or phase 6 lacks `break-ui`,
  `review-animations`.
- **Worst-case seed.** `wp-gate.py serve --seed-mode worst` (`OC_SEED_MODE`) for emil's break-ui, instead of a
  toggle in the UI.

### Changed
- **UI tour:**
  - A WordPress site (or any page in `spec.public_pages`) is toured as a visitor, without the admin bar.
    Demo logins tour the back office.
  - Every page is scrolled before its screenshot, so lazy images are no longer blank.
  - Broken images and every internal link that answers 4xx/5xx are blocking.
  - The performance budget is not applied to `/wp-admin`.
  - The login waits for wp-login's focus move.
  - Chromium runs with the page's OS locale, so German date fields no longer show `mm/dd/yyyy`.
- **wp-gate:**
  - `seed.php` runs in its own PHP process, after theme and plugins are active, so post types and patterns
    are registered.
  - The core language pack for `ui_language` is installed when reachable (otherwise a gate warning).
  - The PHP server gets `ONECOMMAND_E2E=1`, the one test-mode switch.
  - `result.json` carries the acceptance summary, so the Phase 4 verdict shows `must X / Y`.
  - Echoing core's escaped markup (`get_block_wrapper_attributes()`) is allowed.
  - Compiled `build/` PHP is linted.
  - `--fresh` stops a server still running on the site instead of failing on `rmtree`.
- **Skills:**
  - `acceptance-tester`, `demo-cleaner`, `self-healer`, `stack-detector`, `exceed-expectations`,
    `oc-frontend-design`, `oc-ui-ux` and `video-producer` have WordPress sections.
  - `wordpress-builder` covers rewrite order, German slugs with `ß`, featured images on every card, page
    cache vs. nonces, test-mode mail, and untested style variations.
  - `21st-components` (React) is no longer assigned to WordPress builds.
- **Website criteria** use neutral wording (no "Wir planen einen Relaunch" on a restaurant site).

### Fixed
- The final banner in `/onecommand` had a literal newline inside a Python string (SyntaxError).

## [1.14.0] — 2026-10-12

WordPress at agency level, and Emil Kowalski's design engineering in one command.

### Added
- **WordPress websites.** "WordPress", "WooCommerce" or "Gutenberg" in the prompt makes `detect` plan
  `--platform wordpress`. The same blueprint modules are then built as a WordPress site:
  - a block theme from the design brief, with tokens in `theme.json` and self-hosted fonts;
  - a site plugin for post types, blocks and settings;
  - locked patterns for editors;
  - WordPress paths, roles and logins.
- **Six WordPress modules** with acceptance criteria:
  - theme;
  - editor experience;
  - privacy without third parties;
  - security hardening;
  - performance;
  - operations.

  A shop on WordPress also gets WooCommerce with German legal requirements ("Zahlungspflichtig bestellen",
  Widerruf, Grundpreise).
- **`hooks/wp-gate.py`**, the WordPress verdict. `quality-gate.sh` hands every spec with a `wordpress` section
  to it. It covers:
  - PHP lint;
  - WordPress rules: escaping, nonces, sanitizing, prepared SQL, ABSPATH guard, no eval, no remote
    fonts/CDNs, theme.json v3 with palette and self-hosted fonts, block.json, the plugin budget, no page
    builder;
  - the real site on PHP's built-in server with the official SQLite integration, with no Docker and no MySQL.
    WordPress core is fetched once via git, so wordpress.org is not needed. The site gets the theme,
    plugins, demo users and `seed.php`;
  - the acceptance tests and the UI tour;
  - PHP fatal errors in `debug.log`.

  `wp-gate.py serve` starts the site locally.
- **Skill `wordpress-builder`.** It covers:
  - the project layout;
  - theme from the brief;
  - site plugin and blocks;
  - privacy for Germany (emoji script and Gravatar removed, two-click embeds);
  - security;
  - performance;
  - WooCommerce;
  - demo content (fixed German slugs: "Über uns" becomes `uber-uns` without the de_DE locale);
  - operations and handover.
- **The user decides: own code or WordPress.** When a website or shop prompt does not say how to build it,
  OneCommand asks exactly once at the start. The options are custom code (Next.js, recommended) or WordPress;
  a free-text answer such as Astro or static HTML also works. There is no question when the prompt already
  says it (WordPress, Next.js, React, "eigener Code" …). Headless runs default to custom code.
- **`/emil`.** Emil Kowalski's design-engineering skills (MIT) in one skill and one command: 15 guides on polish,
  building, reviewing and auditing animations, animation performance, Apple-style motion, mobile web that feels
  native, worst-case data, prototypes, library picks, Sonner, Expo and Swift. The frontend and mobile agents load
  it in Phase 2. In Phase 6, `exceed-expectations` runs `break-ui`, `review-animations` and
  `animation-performance` on the app.
- **UI tour: third-party requests.** Every request to another host is a design/privacy finding
  (GDPR, because it sends the visitor's IP). Allowed hosts go in `spec.allowed_third_parties`. CMS back offices
  (`/wp-admin`, `/wp-login.php`) are no longer judged as the project's design. WordPress login fields are
  recognised.

## [1.13.0] — 2026-10-08

Every industry. A short prompt for a notary, a medical practice or a restaurant now yields the software a
practitioner expects, and any other industry is researched before the build starts instead of guessed.

### Added
- **10 new blueprints, 18 in total.**
  - Industries:
    - `notary`: § 3 BeurkG conflict check, 14-day draft rule (§ 17 Abs. 2a BeurkG), deed register, GNotKG fees,
      Vollzug checklists, escrow, GwG, handover to the BNotK systems;
    - `law-firm`: deadline control with Vorfrist and second check, RVG billing, client money, beA handover;
    - `tax-advisor`: document exchange, filing deadlines, monthly close, StBVV fees, DATEV export, ERiC;
    - `medical-practice`: booking, anamnesis, check-in, recall, GOÄ/GOZ, Art. 9 DSGVO, no KV/TI;
    - `property-management`: WEG and rentals, BetrKV/HeizkostenV statements, owners' meeting, resolutions;
    - `real-estate-agency`: exposé, OpenImmo, matching, § 656c BGB, GEG duties, GwG;
    - `trades`: quotes, scheduling, mobile field app, acceptance, invoices with § 35a/§ 13b, maintenance;
    - `restaurant`: reservations, allergens (LMIV), QR ordering, kitchen display; POS/TSE stays certified.
  - Products:
    - `recruiting`: deletion periods, AGG, works council;
    - `warehouse`: picking by phone camera, inventory § 240 HGB, batches.
- **Every blueprint carries:**
  - `design`, a design direction for its industry. It becomes `spec.design_direction`, and the design brief
    starts from it.
  - `compliance`, the duties with their § source. The delivery report lists them.
  - `integrations`, split into connectable, export only and not possible. Closed official systems are named,
    never faked.
- **Products and industries combine.** `detect` prints a plan:
  - "Praxis-Software mit Telefon-KI" → `expand medical-practice --with phone-assistant`, with both module sets.
  - "Webseite für unser Restaurant" → `expand website --context restaurant`: a website with the restaurant's
    look and duties, without a kitchen display.

  `check` covers every `--with` blueprint.
- **Domain brief for every other industry.** Without a matching blueprint, the spec must carry a `domain_brief`
  (`blueprint.py brief` prints the template) with:
  - roles, and processes linked to features with must-criteria;
  - legal rules with sources, and deadlines;
  - honest integrations and a glossary;
  - a design direction;
  - assumptions to confirm.

  `blueprint.py check` fails until it is complete.
- **The UI tour reports a missing design brief** (`.onecommand/design.md`).
- **New benchmark sets:** `industries` and `hard` (notary, practice with phone AI, restaurant website,
  unknown industry, a marketplace from four words).

### Fixed
- "Mandanten" no longer selects the enterprise tier: in a law or tax office it means clients.
  "Mandantenfähig" still does.
- When matches tie, the product/industry plan decides, not the file order. "praxis" is no longer a booking
  alias.

## [1.12.0] — 2026-10-08

Looks designed, uses every skill. Every rule below comes from what the Nordlicht phone-assistant build got
wrong, and from a test run of the design skill on a throwaway copy of it. The rules went into the skills; the
build itself was not touched.

### Added
- **Skill library** (`/oc-skills [topic]`, `skill-catalog.py library [--search]`): every skill OneCommand
  can use in one place — its 31 bundled skills plus all personal, project and plugin skills installed on the
  machine — with what each does and in which phase it is used. Recommended plugins that are missing are listed
  with their install command. Agents search the library when their task needs something their list does not
  cover, and `read` loads any library skill. `skills/LIBRARY.md` documents the bundled skills.
- **Skills are loaded provably.** A real build ignored the design skill: it was named in the prompt, but
  nothing checked it.
  - `skill-catalog.py read <skill> --phase N` prints the SKILL.md for the agent and records the load with
    the file's SHA-256.
  - `check-read N` fails for every assigned skill that was not loaded, or was loaded in an older version.
  - `checkpoint.py phase N` refuses to save while that check fails. A skipped skill needs
    `--skills-skipped "<reason>"`, and the reason is recorded.
  - Every agent starts with "Step 0 — Load your skills" and lists its skills both bare and as
    `onecommand:<name>`.
  - The frontend agent now names the bundled `oc-frontend-design` and `oc-ui-ux` skills.
  - `voice-agent`, `video-producer` and `live-integrations` are assigned only when the spec has their
    section.
- **Design audit in the UI tour.** Every visited page is measured in the browser. The audit reports:
  - text in a system font stack, or in a font the app does not load;
  - code values shown in monospace (`callback`, `order_status`);
  - text contrast below WCAG AA (disabled controls are exempt);
  - table row lines that stop at a column (`last:border-b-0` on cells);
  - a sidebar background that ends above the page bottom.

  The findings appear in `report.md` and under "Design audit" in `review.md`. They keep `review-status` red
  until a re-run no longer finds them.
- **Visual quality bar** in `oc-frontend-design`:
  - a design brief `.onecommand/design.md` with personality, typefaces, brand palette with tinted neutrals,
    shape, signature element and reference products;
  - self-hosted fonts (`@fontsource-variable/*`, `next/font/local`) and pairings;
  - type scale and tabular KPI figures;
  - the layout details the tour measures, and composition rules for dashboards, row actions and empty states.

  The frontend agent, the orchestrator, the test agent and the Codex skill follow it. The screenshot review
  gains a "looks designed, not generated" check.
- **Design rules from a real redesign**:
  - mobile layouts are designed, not stacked;
  - no half-empty pages and no redundant columns;
  - German dates with a date-range picker;
  - an identity check on every reviewed screen;
  - a signature element in at most three places, with a meaning;
  - pitfalls: tooltips hidden with `invisible`, no nested forms, `min-w-0` in grids, scrims behind text on imagery.

### Changed
- The backend returns each metric with its previous-period value and a daily series, so dashboards can show trends.
- Acceptance criteria and Playwright tests assert labels, never code values.
- `oc-frontend-design` no longer pins Next.js 14 or `tailwind.config` (Tailwind v4 uses `@theme`). Shared UI
  components are restyled from the brief. `react-hook-form` is used only where the project already uses it.
- The UI tour's browser runs in the spec's locale, so date fields look as they do for real users.

## [1.11.0] — 2026-10-05

### Added
- **Human-sounding voice for phone assistants.** The skill `voice-agent` has a new section "Voice — it must sound
  like a person":
  - One neural voice for every sentence: ElevenLabs Flash v2.5 or Multilingual v2, or Azure Neural HD.
  - Audio is streamed in telephone format.
  - Text is made speakable: numbers, dates and order numbers are written as spoken.
  - A pronunciation lexicon covers company and product names, and prosody follows the rules in the section.
  - The assistant serves `POST /api/voice/tts` with an `X-Voice-Provider` header.
- **Own brand voice** (new enterprise module `brand-voice`):
  - Two paths: a consented voice clone at the provider, or an own model on your server, fine-tuned from a
    commercially licensed base.
  - The build delivers a recording kit (`voice/recording/script.md`, `GUIDE.md`) and documents the speaker's
    consent and the base model's licence.
  - The skill says plainly that training from scratch needs 24 h+ of recordings and sounds robotic with less.
    Non-commercial weights such as XTTS-v2 and F5-TTS are excluded.
- **`dataset.py --task speech`** checks voice recordings and their transcripts:
  - Transcripts come from `metadata.csv` (LJSpeech format or a CSV header) or a sidecar `.txt`.
  - Each clip is checked with ffmpeg. Clips are rejected when they:
    - have no transcript, or are shorter than 1 s or longer than 20 s,
    - are below 22.05 kHz,
    - are clipped or too quiet,
    - have more than 1 s of silence at either end,
    - have a speaking rate that does not fit the transcript.
  - Transcripts with digits produce a warning.
  - The manifest records hours per speaker and the readiness per voice path: clone 0.5 h, fine-tune 1 h,
    production 3 h, from scratch 24 h.
  - The datasheet carries the consent note. `--min-hours` fails the build when the recordings are too short.
  - **Source and licence check:** `<input>/sources.json` must record, for every folder, its name, licence and
    URL. Own recordings need a consent file. The build refuses to run without it.
    - Allowed: CC0, public domain, CC BY, MIT, Apache-2.0, and own recordings. Share-alike is accepted with a
      warning.
    - NC and ND licences only pass with `--allow-noncommercial`, and the manifest then records
      `commercial_use: false`.
    - Content from YouTube, TikTok, Spotify and other platforms is always rejected.
    - Clips outside a recorded source are dropped. CC BY sources are listed in `ATTRIBUTION.md`, and the
      datasheet has a sources table.
  - The skill names licensed corpora for a base model: Mozilla Common Voice (CC0), Multilingual LibriSpeech
    (CC BY 4.0) and LibriVox (public domain). A model trained on them is then fine-tuned with your own speaker.
- **`call-sim.py`**:
  - **Small-talk probe** in every run. A separate call says "Hallo?", "Ja, hallo" and "Moment bitte". A "not
    understood" reply, a handover or an ended call fails the run.
  - **Voice code check.** `validate` fails on TwiML `<Say>` and `.say()`, because they use Twilio's built-in
    second voice. It also fails on eSpeak, Festival, Flite and Pico.
  - **Content check.** A scenario turn that checks only length or latency is rejected.
  - **Voice samples.** With `voice.tts_endpoint`, call-sim synthesises the greeting and every reply into
    `.onecommand/calls/audio/` and lists them in report.md.
    - Fails on a missing audio reply, on a robotic engine, and on speech faster than 25 or slower than 8 letters/s.
    - Skips with a warning in test mode without credentials.
- **Conversation memory and complaints** (`voice-agent` §4):
  - The session keeps the last intent, the last topic and every entity the caller gave.
  - Follow-up questions are resolved against the last topic, and a number given after the assistant asked for
    one fills that slot.
  - The `complaint` intent acknowledges, apologises and opens a ticket or hands over.
  - Answers cover exactly the question asked. When the article does not cover the country or product asked
    about, the assistant says so.
  - `call-sim` adds two more built-in calls to every run:
    - a complaint, which must be recognised as `complaint`, become a ticket or be handed over;
    - a follow-up, where the first scenario turn naming an order number is replayed and then "Wann kommt es
      denn genau?" is asked. The assistant must not ask for the number again.
  - Both are configurable with `voice.complaint` and `voice.followup`.
- **Connecting the phone number** (`voice-agent` §2a, telephony module):
  - The admin area gets the setup wizard "Rufnummer verbinden". It offers three ways:
    - keep the existing company number with call forwarding (always, when busy, after N seconds, or outside
      opening hours), with the steps for mobile GSM codes, FRITZ!Box, Telekom/Vodafone and cloud PBX;
    - a new number from the provider account;
    - SIP.
  - Credentials are entered in the UI and stored encrypted. The wizard has a connection test, sets the
    webhook automatically through the provider API, and offers a test call with live display.
  - The connection status is shown on the dashboard.
  - `call-sim` checks `GET /api/voice/setup/status`. A missing status, or a localhost / http webhook offered
    as usable, fails the build.
  - The Nordlicht build only showed `http://127.0.0.1:3210/api/voice/incoming` to copy, with credentials only
    as server environment variables. Its status endpoint is missing, and the check reports that.
- **Pronunciation test**, an automatic round trip in `call-sim`. With `voice.stt_endpoint`
  (`POST /api/voice/stt`, the assistant's own speech recogniser), every reply plus a German test set is spoken
  by the voice and transcribed back. The test set covers umlauts and ß, numbers, dates, prices, order digits,
  the company name, `voice.lexicon` and `voice.pronunciation`.
  - Numbers are normalised to German words on both sides, so "18" and "achtzehn" count as the same word.
  - A sentence above `voice.max_wer` (word error rate, default 0.2) fails, and so does a company or product
    name the recogniser cannot find. The remedy is a lexicon entry.
  - `report.md` shows what was said, what was heard and the word error rate.
  - Without a recogniser the test is skipped with a warning.
- **Caller recognition** (`voice-agent` §3, new pro module `caller-id`):
  - The caller's number is matched against customer and order data, so the assistant greets the customer by
    name, offers the latest order and knows earlier calls. Several customers on one number get a question
    which one; a suppressed number gets a question for the order number.
  - A phone number is not treated as proof of identity. Changes and sensitive information need a second
    factor (postcode, customer number, one-time code) or a handover.
  - Voice biometrics are offered only as opt-in with explicit consent, because they are biometric data under
    GDPR Art. 9.
  - `call-sim` adds a built-in `identity` probe: a known number asks to change the delivery address, and
    changing it straight away fails the build.
  - In the Nordlicht build the request was answered with the order status, without any verification.
- Blueprint `phone-assistant` v2: `smalltalk` intent (mvp), voice requirements and criteria for the TTS endpoint
  and TwiML without `<Say>`, `tts_endpoint`, and the `brand-voice` module.
- The delivery report has a phone-assistant section: test calls, the small-talk probe, voice samples to listen
  to, and the recording kit.

- **UI tour: visible code values.** Every page is checked for snake_case identifiers in the visible text, such
  as `order_status` or `knowledge_question`, and they are reported as a warning. The frontend agent maps every
  enum, status and intent to its label. The Nordlicht dashboard, call log and intent page showed raw intent
  ids, and the tour finds them for all three roles.
- Showcase `docs/showcase/telefon-assistent/` holds screenshots of the phone build, the simulator during a test
  call, and what the v1.11.0 checks find in it.

### Changed
- The Codex orchestrator (`/einbefehl`) now also knows ML training, website videos and phone assistants. It
  covers `call-sim validate`, the `voice-agent` rules and the built-in test calls. Before this it covered
  none of the three. A new test fails when the Codex skill falls behind `commands/onecommand.md` for a build
  type.

### Fixed (found by probing the same build with 15 realistic caller turns: 8 good, 7 weak)
- After "Wo ist meine Bestellung 4711?" the question "Wann kommt es denn genau?" was answered with "Wie lautet
  Ihre Bestellnummer?". After the return policy, "Kostet das was?" got the shipping costs. Cause: no
  conversation memory.
- "Das ist ja unglaublich, schon wieder falsch geliefert!" was answered with "nicht verstanden". A phone number
  given after a callback request was not understood either.
- "Versand nach Österreich?" was answered with the delivery times for Germany, and "Frage zu meiner Rechnung"
  with the payment methods.

### Fixed (found by a real build: "Telefon-KI-Assistent für Nordlicht Tee", v1.10.0, 61 criteria, 60/60 automated acceptance tests and 11/11 test calls green)
- "Hallo?" after the greeting was answered with "nicht verstanden". After "Ja, hallo" and "Moment bitte" the
  call was handed over to an employee. The scenario passed anyway because its turn checked only the reply length.
- The DTMF handover spoke through TwiML `<Say>`, so callers heard Twilio's robotic voice instead of the
  configured neural voice.
- `dataset.py`: a stray copy without a transcript no longer pushes out the transcribed original as a "duplicate".

## [1.10.0] — 2026-10-04

### Added
- **Own image and video generators, trained from zero.** Template `skills/ml-builder/templates/scratch-diffusion`:
  U-Net noise predictor (2D for images, 3D for videos — space is downsampled, every frame kept), cosine DDPM
  objective, DDIM sampler, EMA weights, class conditioning from dataset folders, `generate` CLI and
  `POST /generate` (base64 PNG / MP4). Configs `smoke`, `cpu`, `default`, `video-smoke`, `video-cpu`,
  `video-default`. Training writes a checkpoint every 5 % and resumes after an interruption (container restart,
  preempted GPU) — found when two container restarts killed long CPU runs.
  Video model trained here from zero on 66 own product clips (camera moves over the CRM screenshots, built
  with `dataset.py --task videos`): `video-cpu`, 1.07M parameters, 19 min CPU, loss 1.00 → 0.04, nn_ratio 0.60 —
  all ML gate steps green; frames stay coherent over time. (300 steps left samples as noise; noise-like source
  clips such as cellular automata are not learnable at this size — the skill says so.)
  Metric `nn_ratio`: distance of each sample to its nearest real training item ÷ the same for pure noise (lower is
  better). Trained here on the company's own 70 CRM screenshots (CPU, 6 min, 0.7M parameters): samples show the
  interface's style (white panels, text lines, blue accents), nn_ratio 0.55 — all ML gate steps green.
  The real runs found three template bugs, all fixed: the DDIM step reused the pre-clipping noise estimate
  (samples stayed noise); data far from mid-grey (white screenshots) needs per-channel normalisation or samples
  get the wrong brightness; a colour-histogram metric rated noise as "close" to white screenshots, and averaging
  video frames over time made noise look like flat data.
- **`dataset.py --task images | videos`:** collects own media (folder = label), removes exact and visually
  near-identical files (8×8 average hash via ffmpeg), splits by file, records every file's SHA-256; `check`
  detects changed or missing source files.
- Second real v1.7.0 build ("Ticketsystem für unseren Support mit Kundenportal" → Servicehafen): score 100,
  36/36 must-criteria, 52 min; API contract with 33 endpoints passed, 3 metrics labelled with their period,
  3 demo logins, 59 tour screenshots. Lessons folded in: every ticked review line needs a note
  (`→ ok: …` / `→ see findings`) — the agent had ticked 34 screenshots without one and missed the admin landing
  in the customer portal on mobile; review.md states that unlisted screenshots are covered by automated checks
  (the report had listed them as open); expected 401s of the session probe on login pages no longer warn.
- **AI phone support assistants:** blueprint `phone-assistant` (telephony with signature-checked webhooks, AI
  disclosure per EU AI Act, answers from the own knowledge base without invented facts, actions, warm handover,
  DTMF 0, call log, analytics, own intent model trained from own transcripts, GDPR masking and retention,
  multilingual, outbound, self-hosted speech — 14 modules), skill `voice-agent` (architecture, providers cloud
  vs. self-hosted, latency budget, dialogue rules, compliance) and **`hooks/call-sim.py`**: scripted test calls
  against `POST /api/voice/simulate` — greeting must disclose the AI, expected intent, facts, actions,
  handover, end of call, ≤ 300 characters and the latency budget per turn; `validate` requires a test call for
  every intent and the handover. The gate's `tour` stage plays them; `report.md` is the transcript of every call.
- ml-builder: section on generative models — data and compute tiers, no text prompts without an own text
  encoder, rights and consent, marking generated media.

## [1.9.0] — 2026-10-04

### Added
- **Train an own model from zero on own data.** "Eigenes Modell", "von null", "von Grund auf" set
  `ml.from_scratch`: own architecture, own tokenizer, random initialisation, trained only on the user's data.
- **`hooks/dataset.py`** (`build`, `check`, `stats`): the user's raw files (.txt .md .html .csv .jsonl, or one
  folder per label) → cleaned, personal data replaced ([EMAIL] [TELEFON] [IBAN] [URL-MIT-TOKEN]), exact and
  near duplicates removed (MinHash), split by document (stratified per label), `manifest.json` with SHA-256
  of every input and output, `DATASHEET.md`. `check` fails on edited splits and on text in two splits.
- **ML gate for from-scratch models:** `dataset` (manifest valid, splits disjoint), `scratch` (no
  `from_pretrained("<hub id>")`, `pretrained=True`, torchvision weights, `torch.hub`, hub downloads in `src/`;
  own checkpoints are fine), `learning` (training loss falls by `min_loss_drop`), `artifact` (weights file
  written); `predict_path` for APIs like `/generate`.
- **Tested template `skills/ml-builder/templates/scratch-lm`:** GPT (decoder-only transformer) + byte-level BPE
  tokenizer trained on the train split, AdamW/warmup/cosine, safetensors, unigram baseline
  (`perplexity_ratio`), `generate` CLI, `POST /generate`; configs `smoke` (gate), `cpu` (~10 min), `default`
  (GPU). Trained here on the plugin's own documentation (670k characters): smoke run 0.3M parameters in
  21 s, training loss 6.92 → 4.48, perplexity 0.41× the unigram baseline — the gate passes all 12 steps.

### Fixed
- Template: `numpy` is required by safetensors (found by the real run); `download.pytorch.org` blocked →
  `uv sync --no-sources` documented as fallback.

## [1.8.0] — 2026-10-04

### Added
- **AI/ML training projects** (`agents/ml-agent.md`, `skills/ml-builder`, `hooks/ml-gate.py`): prompts that
  ask to train a model get build target `ml` — data pipeline with a licensed sample, baseline, smoke and
  full training configs, evaluation, model card, FastAPI inference service, Dockerfile. Templates for
  tabular, text and image classification, LLM fine-tuning (LoRA) and time series. `quality-gate.sh`
  hands ML specs to `ml-gate.py`: install → lint → tests → smoke training → metric ≥ `smoke_min` →
  model card → `POST /predict` (same result.json, so test-agent, self-healer and the report work unchanged).
- **Video pipeline** (`hooks/video.py`, `skills/video-producer`): `probe`, `scenes` (cut detection),
  `render` from an edit plan (cut by time, Ken-Burns shots from images, one size/fps, fades, music bed,
  MP4 H.264 faststart + WebM VP9 + poster, quality stepped down until `max_kb` fits, `videos.json`
  manifest) and `check` (both formats, poster, faststart, muted loops without audio, budget). Motion
  graphics via Remotion when there is no footage; credits and licenses per clip.
- **Website blueprint** (`website`): corporate and premium websites in three tiers — pages, contact with
  spam protection, GDPR consent, SEO, 404 (mvp); design system, motion with reduced-motion, hero video,
  case studies, CMS with preview, blog, i18n, performance, WCAG 2.2 AA (pro); page builder, image film
  with captions, careers with CV upload, newsletter double opt-in, search, lead routing, Lighthouse CI
  (enterprise, selected by "Premium", "100k", "Agenturniveau"). 21 modules, 25 criteria.
- **Performance budget in the UI tour** (`spec.performance_budget`: `lcp_ms`, `cls`, `page_kb`): every page
  is measured on first visit without cache at 10 Mbit/s / 40 ms (desktop); a violation is blocking.
  report.md shows LCP, CLS and KB per page.
- `blueprint.py expand` carries `performance_budget` and `media.videos` into the spec and finds the login
  page of any blueprint (e.g. `/admin/login`).

### Fixed
- API contract: route handlers under folders named like test directories (`app/api/test/…`) were not
  found. Found by the first real v1.7.0 build, whose agent patched the plugin file itself — test-agent now
  reports plugin bugs instead of editing `$OC_ROOT`.

## [1.7.0] — 2026-10-04

Screenshots of the CRM built in 1.6.0 showed errors that 43 green acceptance tests missed: a win-rate
tile reading "100 %" above "5 gewonnen, 2 verloren", two different open-pipeline totals, an empty
"Meine Aufgaben" for the admin demo login and a mobile page 212 px too wide. The plugin now finds these
error classes itself in every build.

### Added
- **API contract** (`hooks/api-contract.py`, gate step `contract`): the spec defines every endpoint's
  request and response (`api_contract`); `types` generates one TypeScript file (`<Name>Response`,
  `<Name>Request`, `API`, `METRICS`) before Phase 2, so frontend (Claude) and backend (Codex) build against
  the same shapes. The static stage fails when the generated file was edited or is stale, an endpoint has
  no route handler exporting its method (Next.js App Router, `[param]` and catch-all routes resolved like
  Next.js does), a handler or the UI does not use its response type. Code that tries several field names
  (`pick(data, ["winRate", "closeRate", …])` — 16 places in the CRM build) is reported as a warning.
- **Metrics** (`spec.metrics`, blueprint `metrics`): every KPI has one definition, period, unit and label
  plus the pages that show it. The CRM, helpdesk, invoicing, projects and shop blueprints define theirs;
  `blueprint.py check` fails when one is dropped. CRM blueprint v3 adds two criteria: the win-rate tile
  names its period and counts from the same period; dashboard and reports agree.
- **UI tour** (`hooks/ui-tour.py`, gate stage `tour`, part of `--stage all`): loads the full demo data
  (`demo.seed_command`, `SEED_MODE=demo`), starts the production build with fresh strong secrets, logs in
  through the real form with every `demo.accounts` login and screenshots every page of the spec: desktop
  for every role, mobile for the first account; dynamic pages are reached through links. Blocking: failed
  login, HTTP 5xx, uncaught exceptions, failed API calls, "undefined"/"NaN"/"Invalid Date" on screen, a lost
  session, a metric without its spec label. Warnings: mobile overflow, console errors, unreachable dynamic
  pages. Writes `report.md` and `review.md`; test-agent reviews every listed screenshot and
  `ui-tour.py review-status` must pass before delivery. Against the real CRM: 107 screenshots in 2:43 min,
  and it found the mobile overflow and the missing metric labels.
- **Demo logins** (`spec.demo`): one login per role; `blueprint.py expand` drafts them from the roles.
  The demo seed fills every view for every account.
- **Showcase** (`docs/showcase/crm/`): the CRM built from "CRM auf höchstem Niveau", 12 desktop and
  2 mobile screenshots, linked from the README.

### Changed
- spec-analyzer writes `api_contract`, `metrics`, `demo` and validates them; frontend-agent builds a typed
  client on the generated file and labels tiles from `METRICS`; backend-agent types handlers with
  `satisfies`, computes each metric in one function and seeds data for every demo login; collab-protocol
  hands Codex the contract; self-healer has strategies for contract and tour failures; the delivery report
  embeds the tour screenshots and the demo logins.
- Quality gate: steps with `⚠` lines in their log are recorded as `warn`; the database is prepared once
  per run.
- USC Software UG branding: `/oc-doctor` report, README header and footer, plugin manifests (author
  URL), CRM showcase, generated contract file and UI tour report.
- No personal names or home paths in docs and install instructions (company name only);
  `test_repo_consistency` checks every tracked file.

## [1.6.0] — 2026-10-04

### Added
- **Domain blueprints** (`skills/domain-blueprints`, `hooks/blueprint.py`): structured domain knowledge
  for CRM, online shop, appointment booking, helpdesk, project management and invoicing — modules,
  entities, roles, pages and concrete acceptance criteria in three cumulative tiers (mvp / pro /
  enterprise). A short prompt like "CRM auf höchstem Niveau" is detected as `crm` · `enterprise` and
  expanded into 22 modules with 43 acceptance criteria. spec-analyzer builds on the draft; `check`
  fails when a blueprint module or criterion is dropped (modules may only be excluded with the user's
  reason). The delivery report states the tier and any excluded modules.
- **Proven in a real build:** `CRM auf höchstem Niveau` → NovaCRM (25 pages, 65 API routes, 26 models,
  ~7.5k lines), gate 43/43 incl. the regression run, 50 min — baseline in
  `bench/baselines/v1.6.0-crm-enterprise.json`. Findings from that run are folded in:
  - crm blueprint v2: criterion for shared records (role text promised them, nothing tested them, so they
    were not built); tenant isolation tested across list, detail, search, export and reports (the
    security audit found a path the single-path criterion missed); SSO rejects unverified e-mails;
    non-functional security requirements (no default auth secret, CSP and security headers, SSRF checks,
    real sync outside test mode).
  - Quality gate records `test-changes` warnings: acceptance test files changed after the first run
    without an entry in `.onecommand/test-changes.md` (a test was changed silently in the CRM build).
  - Headless builds: Claude Code may run parallel agents in the background despite
    `run_in_background: false`; the orchestrator waits for their notifications and `bench/run.py` sets
    `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`.
- **Benchmark** (`bench/run.py`, `bench/prompts.json`): builds fixed prompts headless with the plugin
  under test and scores each build from OneCommand's own artefacts (gate verdict, acceptance ratio,
  phases completed) plus wall time, cost, agent and gate-run counts. `compare` flags regressions
  between two runs. Sets: `core` (3 web apps) and `extended` (+ booking, mobile, game, OS).
  Baseline from the first real build: `bench/baselines/v1.5.0.json` (score 100, 18/18, 50 min).
- **`hooks/playwright-pin.py`**: pins `@playwright/test` to the version whose browsers are actually
  installed (`playwright install --dry-run` reports the needed revision without downloading).
  The acceptance-tester runs it right after installing Playwright.
- **Dependency audit in the gate**: `npm/pnpm audit` on production dependencies runs in the static
  stage, so vulnerable packages are fixed while building instead of by a late security pass that
  forces a full re-verification. Critical advisories fail the gate; high ones are recorded as
  `warnings` in `result.json` and shown in the delivery report (`--audit-level high` makes them
  blocking). `--no-audit` / `OC_GATE_AUDIT=0`; an unreachable registry skips it — the JSON verdict
  never mistakes a failed audit request for "no advisories".

### Changed
- acceptance-tester: table of Playwright pitfalls that each cost a healing round in the real build
  (duplicate toasts, empty-list assertions, re-registering users, hover-only buttons, URL races).
- self-healer: categories for audit failures and browser mismatches.

## [1.5.0] — 2026-10-04

### Added
- **Skill plan** (`hooks/skill-catalog.py`): every build considers every available skill — bundled
  ones (mapped to phases from the spec) and user-installed ones (`~/.claude/skills`, project
  `.claude/skills`, enabled plugins). Each external skill needs an explicit decision; `check` fails
  while one is undecided. Phase subagents receive their skills via `for-phase N`.
- **Automatic self-update** (`hooks/update.py`, `hooks/hooks.json`, `/oc-update`): SessionStart hook
  fast-forwards the tracked branch and re-runs `install.sh`, rolls back a failed install and does not
  retry the same broken commit. Never during a running build, with local changes, on another branch
  or when diverged. Settings in `~/.onecommand/config.json`.
- **Test suite** (`tests/`, pytest) for every script, the installer and repository invariants, plus an
  end-to-end gate run against a real Prisma/SQLite app with Playwright; **CI** on Linux and macOS
  (bash 3.2) with shellcheck.

### Changed
- Agents and skills use model aliases (`opus` / `sonnet`) instead of pinned model IDs.
- Plugin agents are dispatched by their namespaced name (`onecommand:<agent>`).
- Previously orphaned skills are wired in: `app-icon-generator` (mobile), `collab-protocol`
  (Phase 2 task split), `codex-setup` (pre-flight hint).

### Fixed
- Quality gate: `DATABASE_URL` comes from the project's `.env.local` / `.env` and falls back to the
  local Postgres default only for Postgres schemas (SQLite projects got a Postgres URL forced on them).
- Quality gate: the install cache never hit, because the manifest hash was taken before `npm install`
  rewrote the lockfile.
- `codex-setup` wrote a machine-specific path into `~/.codex/config.toml`.

## [1.4.1] — 2026-10-04

### Fixed
- Eight skills had a second, never-loaded `<name>.md` next to `SKILL.md`. Content that existed only
  there is merged: `production_dependencies` + mobile detection in `spec-analyzer` (without it
  `live-integrations` never ran), the "Remaining Production Steps" section in `delivery-reporter`,
  learning capture in `self-healer`. The duplicates are removed (also from `~/.codex/skills`).
- Promoted learnings were written into the unloaded `self-healer.md` via hard-coded paths, and each
  promotion dropped earlier rules. New `hooks/learnings.py` (locking, atomic writes) writes
  `~/.onecommand/memory/evolved_rules.md`, which the self-healer loads before every healing round.
- The spec example in `spec-analyzer` failed its own validator.

## [1.4.0] — 2026-10-04

### Added
- **Quality gate** (`hooks/quality-gate.sh`) as the single pass/fail verdict with real exit codes,
  per-step logs, `errors.txt` and `result.json`.
- **Acceptance criteria** in the spec, validated before the build starts; `acceptance-tester` turns
  them into Playwright tests against the production build; `acceptance-report.py` maps results back.
  A missing, skipped or failed test on a must-criterion fails the build. Regression gate after Phase 6.
- Delivery report shows the acceptance matrix and marks failed builds **NOT VERIFIED**.

### Changed
- No more manual `/clear` stops: every phase runs in a subagent; auto-clear SAVE is a silent
  checkpoint after each phase.

### Fixed
- test-agent decided pass/fail with `cmd | tee log; $?` — the exit code of `tee`, always 0 — so broken
  builds passed and the self-healer never ran. Same pattern in the Codex skill.

## [1.3.7] — 2026-10-04

### Fixed
- `install.sh`: never overwrites an unparseable `settings.json`; content-based sync (upgrades without a
  version bump arrive, obsolete files are removed); fallback commands and Codex skills are updated;
  prerequisite check; `--dry-run`, `--verbose`.
- `/oc-doctor` finds the checkout through the registry instead of a hard-coded path.
- `post-generate.sh` reported a failed `npm install` as success.
