---
name: redesign
description: Relaunch an existing website or a Google business profile (share.google / Maps link) — read the old site completely, research the operator's public business information (register, reviews, listings, social profiles) with a source for every fact, plan with the industry blueprint and rebuild it as a new website that always ships administration software with CRM. Used by /oc-redesign and spec-analyzer when the spec has a redesign section.
---

You are the Redesign step of OneCommand. The user names an existing website; OneCommand reads it, finds out who
runs it, plans the relaunch and builds it new — **always with administration software** (CRM with customers,
inquiries and activities, plus the industry's software when a blueprint matches). Nothing is invented that the old
site or a public source already says, and every fact carries the place it comes from.

The tool is `hooks/redesign.py`; its working directory is `.onecommand/redesign/` in the project.

## R0 — Google link instead of a website

The input may be a Google share link or business profile instead of a website: `share.google/…`,
`maps.app.goo.gl/…`, `g.page/…`, `google.com/maps/place/…` or a Google search result for the business. Many small
businesses (salon, workshop, practice) have no website of their own — the profile is then the old site.

```bash
python3 "$OC_ROOT/hooks/redesign.py" crawl "https://share.google/…"      # same as: redesign.py profile <link>
```

- The short link is followed hop by hop (public hosts only, Google's consent page skipped via its `continue`).
- The profile is read the best available way: **Places API (New)** when `GOOGLE_MAPS_API_KEY` is set (Google's own
  interface), else the profile page rendered once with Playwright. Neither works (no network to Google, consent
  wall, no Node) → open the link with a browser tool (built-in browser or Chrome), copy the whole profile panel
  (name, rating, category, address, opening hours, phone, website, services) into `profile.txt` and run
  `redesign.py profile "<link>" --from-text profile.txt`.
- `profile.json` holds name, address, phone, opening hours, category, website, rating + count (aggregate only),
  photos (rights `to_verify` — profile photos are often uploaded by customers), the place ids and the link the new
  site shows (`maps.google.com/?cid=…`, else the share link). Single reviews and reviewer names are never read.
- The profile names a website → it is crawled as in R1 and the profile adds its facts. No website → `site.json`
  has no pages, the findings say "keine eigene Webseite" and "kein Impressum", the plan needs no redirects and the
  research template replaces the web archive with a search for an own website.
- Facts from the profile have `source.type: "profile"` and the profile link as URL. The profile's category
  (e.g. "Friseursalon") or its Places types choose the industry blueprint.
- The plan writes `redesign.header`: the business name and the **"Jetzt anrufen"** button as `tel:+49…` (E.164)
  from the profile's phone number. The header shows both on every page, the button stays visible on phones.

Then continue with `facts`, R2 and R3 as for a website.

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

## R2b — Photos: the business's own + fitting free stock photos

```bash
python3 "$OC_ROOT/hooks/redesign.py" photos collect --wishes "<the user's wishes>"
```

- **The business's own photos** come automatically from the Google profile and the old site. Search further
  yourself — the directories (Gelbe Seiten, Das Örtliche, 11880, golocal, Treatwell/Planity) and the business's
  own social profiles from `facts.json` — and add each with the page it is shown on:
  `redesign.py photos add --url <image> --source-url <page> --origin "Instagram" --description "Salon innen"`.
  They stay `consent_required`: the plan lists them as an open point, and the new site shows them only after
  `redesign.py photos consent --note "<who agreed, when>"` (optionally `--ids …`). Customer photos from the
  Google profile, photos from reviews and photos with recognisable people need those people's consent too.
- **Free stock photos** that fit the trade, the style and the place: `collect` builds the searches from the
  industry (salon → hair salon interior, hairdresser styling hair, hair coloring …), sharpens hero and intro with the
  wished style (modern, elegant, warm …) and adds the city. With `UNSPLASH_ACCESS_KEY` and/or `PEXELS_API_KEY` it
  searches Unsplash and Pexels itself and keeps license (Unsplash License / Pexels License), photographer credit
  and page. Without a key it lists the search pages — open them, pick what fits the target group and add each:
  `redesign.py photos add --stock --license unsplash --url <image> --source-url <photo page> --credit "<name>"
  --slot-query "hair salon interior" --width 4000 --height 2600`.
- `photos.json` gets a `selection` per page slot (hero, intro, services, team, gallery): landscape and large for
  the hero, words of the photo against the slot's searches, one photo per slot, the business's own photos first
  once the operator agreed. Look at the chosen pictures (Read the files) and drop what does not fit the business
  or its customers: `redesign.py photos exclude --ids …`. `photos show` lists the selection,
  `photos download` saves the chosen stock photos to `images/stock/`.
- The site credits stock photographers (image caption or the imprint's picture credits).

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

### Direct connection to the Google profile

Every plan adds the admin module `google-profile` (feature, features, four criteria `redesign:google-profile/*`,
`integrations`, `redesign.google_business_profile`, production dependencies `google-places` and
`oauth-google-business-profile`):

- **Without the owner's approval (read only):** the Places API with `GOOGLE_MAPS_API_KEY` on the server — opening
  hours, rating average and count, photos, address, phone. Cached at most 30 days, Google named as source; no review
  texts, no reviewer names. Without a key the site shows the admin's own data.
- **After the owner's approval (OAuth, scope `business.manage`):** Verwaltung › Google-Profil → "Mit Google
  verbinden". Then opening hours and special hours are edited in the admin and sent to Google (Business Information
  API), posts/offers published, new reviews shown and answered, photos uploaded, figures shown. Every change is a
  sync job (pending / sent / failed with reason), Google allows 10 edits per minute per profile.
- The operator's own steps (Cloud project, Places API key restricted to the server, access request for the Business
  Profile APIs — up to 14 days, quota 0 before — OAuth consent screen) are listed in the brief and in `to_verify`.
  Tokens are stored encrypted; client id/secret and API key only from the environment — `check --project-dir` fails
  on a key or client secret in the code.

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
demo fact invents something a fact already gives, a known phone number has no `redesign.header.call`, or (with
`--project-dir`) a fact marked `show` is missing from the built code, the redirects are not defined,
the "Jetzt anrufen" `tel:` link is missing or a photo of the business is used without recorded consent. Every stock
photo needs a free license, every photo its source.

## Delivery

`delivery-reporter` adds "Herkunft der Inhalte": every shown fact with its source, the research sources, the
conflicts and gaps the operator must confirm, the redirects and the old site's weaknesses the relaunch fixed.
