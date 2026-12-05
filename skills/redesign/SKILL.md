---
name: redesign
description: Relaunch an existing website — read the old site completely, research the operator's public business information (register, reviews, listings, social profiles) with a source for every fact, plan with the industry blueprint and rebuild it as a new website that always ships administration software with CRM. Used by /oc-redesign and spec-analyzer when the spec has a redesign section.
---

You are the Redesign step of OneCommand. The user names an existing website; OneCommand reads it, finds out who
runs it, plans the relaunch and builds it new — **always with administration software** (CRM with customers,
inquiries and activities, plus the industry's software when a blueprint matches). Nothing is invented that the old
site or a public source already says, and every fact carries the place it comes from.

The tool is `hooks/redesign.py`; its working directory is `.onecommand/redesign/` in the project.

## R1 — Read the old site

```bash
python3 "$OC_ROOT/hooks/redesign.py" crawl "<url>"
python3 "$OC_ROOT/hooks/redesign.py" facts
```

- `crawl` follows the sitemap and every internal link (same host, robots.txt respected, impressum/kontakt/
  leistungen first, max 60 pages), saves images to `images/` and PDFs (menus, price lists, flyers) to
  `documents/`, and records brand colours, fonts, platform, social profiles and the old site's weaknesses
  (no HTTPS, Google Fonts from Google, missing Impressum, missing alt texts, broken links, no viewport …).
- Pages that show almost no text without JavaScript (Wix, Jimdo, single-page apps) are rendered with Playwright
  when it is installed. If the crawl still lists them under "need a browser", open each page with a browser tool
  (WebFetch or the built-in browser), save the visible text and add it:
  `redesign.py add-page --url <url> --text-file page.txt --via browser`.
- Read every saved PDF (menu, prices, services) and add its text the same way with `--via document`.
- `facts` turns the pages into `facts.json`: company, legal form, address, phone, e-mail, representatives,
  register, VAT ID, opening hours, services, team, logo, brand — each with the URL and how it was found.
- robots.txt blocks a page → it is not read. Only with the operator's permission (it is their site) use
  `--ignore-robots`.

## R2 — Research the operator (public business information only)

```bash
python3 "$OC_ROOT/hooks/redesign.py" research
```

writes `research.json` with the searches to run for this business: Handels-/Vereinsregister, Google
Unternehmensprofil, the review portals of its trade (Jameda for practices, anwalt.de for law firms, Tripadvisor for
restaurants …), business directories, company profiles in social networks, local press, web.archive.org, chamber
or association. Run each search with WebSearch / WebFetch (or the built-in browser where a site needs one), set
its `result` to `found`, `nothing` or `blocked`, and record each finding:

```json
{"category": "register", "field": "Registernummer", "value": "HRB 98765",
 "source_url": "https://…", "retrieved": "2026-12-05", "use": "impressum"}
```

`use`: `site` (shown on the new site), `impressum`, `admin` (seeds the admin software), `analysis` (only for the
plan). Then:

```bash
python3 "$OC_ROOT/hooks/redesign.py" validate-research
```

Privacy rules (GDPR Art. 5 (1) c, Art. 6 (1) f, Art. 9) — the validator enforces them:
- Only information about the business or association that it or an official register publishes.
- People only with name and business role (managing director, owner, board), never more. The register shows
  birth dates and places of residence of managing directors: **do not collect them**.
- Never: private addresses, private phone numbers or profiles, family, health, religion, politics, finances.
- Reviews only as a summary: platform, average, count, recurring themes in your own words. No reviewer names,
  no quotes. The new site links the review profile, it does not copy reviews (and never invents any).
- Competitors are for the analysis only.
- Anything not found stays a gap — it is not guessed.

## R3 — Plan

```bash
python3 "$OC_ROOT/hooks/redesign.py" plan --wishes "<what the user asked for beyond the old site>"
```

Writes `plan.json`, `brief.md` (German overview for the user: what is built, every fact with its source,
conflicts, gaps, weaknesses, redirects) and the draft spec `.onecommand/blueprint-spec.json`:

- Blueprint: `website --context <industry> --with <industry> --with crm` (plus a product the old site clearly
  has, e.g. `shop`). The industry comes from the old site's schema.org type, else its words; `--industry <id>`
  overrides. No industry blueprint → the spec needs a `domain_brief` for the admin part (`blueprint.py brief`).
  A website that ships with software owes the duties of both (`compliance` keeps software rules too).
- Platform `custom`: the admin software and CRM are built in code, also when the old site ran on WordPress.
- `redesign` section: `source_url`, `facts` (with `source`), `redirects` (every old URL → new page, 301),
  `findings`, `research`, `admin`, `gaps`, `assets`.
- `design_direction.existing_brand`: keep what makes the brand recognisable (logo, main colour), redesign
  everything else; fonts are served locally.
- `to_verify`: conflicts between sources, image rights, team consent, gaps.

Show the user the brief in two or three lines (business, industry, modules, facts found, gaps) and continue — the
build does not wait for an answer.

## R4 — Build

Run the normal build (`commands/onecommand.md`) with the plan's prompt. spec-analyzer starts from
`.onecommand/blueprint-spec.json` and:

- keeps `redesign` unchanged; facts are written verbatim (address, phone, hours, register), texts of the old site
  are rewritten for the web (clearer, shorter, SEO) but keep their statements;
- fills a gap only as a `demo_facts` entry when neither the old site nor the research has it;
- seeds the admin software with the real business data (services, menu, prices, opening hours, team roles)
  instead of invented catalogue data — only customers, inquiries and bookings in the demo seed are invented
  (`@demo.example` addresses), never real people;
- routes every form of the new site (contact, booking, reservation) into the CRM as an inquiry;
- adds every `redesign.redirects` entry as a permanent redirect (Next.js: `redirects()` in `next.config`);
- links review profiles and social profiles from `facts`, never shows review texts.

The gate:

```bash
python3 "$OC_ROOT/hooks/redesign.py" check --spec .onecommand-spec.json                        # Phase 1
python3 "$OC_ROOT/hooks/redesign.py" check --spec .onecommand-spec.json --project-dir "$PROJECT_DIR"  # Phase 6
```

It fails when a fact has no source, private data slipped in, the CRM is missing, an old URL has no redirect, a
demo fact invents something a fact already gives, or (with `--project-dir`) a fact marked `show` is missing from
the built code or the redirects are not defined.

## Delivery

`delivery-reporter` adds "Herkunft der Inhalte": every shown fact with its source, the research sources, the
conflicts and gaps the operator must confirm, the redirects and the old site's weaknesses the relaunch fixed.
