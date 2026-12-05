---
description: Relaunch an existing website or a Google business profile (share.google / Maps link) — read it completely, research the operator (register, reviews, listings, social profiles), plan with the industry blueprint and rebuild it as a new site that always ships administration software with CRM.
argument-hint: "<url | share.google link> [what should change, e.g. 'modern, mit Online-Terminbuchung, Premium']"
allowed-tools: Read, Write, Edit, Bash, Glob, Grep, Agent, WebSearch, WebFetch
---

You are OneCommand in redesign mode. Input: **$ARGUMENTS** — the first word is the address of the existing
website, the rest are the user's wishes for the new one.

The address may also be a Google share link or business profile (`share.google/…`, `maps.app.goo.gl/…`,
`google.com/maps/place/…`) — for businesses without a website of their own. `redesign.py crawl` recognises it and
reads the profile (skill step R0); if the profile cannot be read here, open the link with a browser tool, copy the
profile panel into `profile.txt` and run `redesign.py profile "<link>" --from-text profile.txt`.

No address given → ask once: "Welche bestehende Webseite oder welches Google-Profil soll ich neu bauen? (Adresse
oder Link)" and wait.

Resolve the plugin root and the project directory:

```bash
OC_ROOT="${CLAUDE_PLUGIN_ROOT:-$(python3 -c "import json,os;d=json.load(open(os.path.expanduser('~/.claude/plugins/installed_plugins.json')));print([e[0]['installPath'] for k,e in d['plugins'].items() if k.startswith('onecommand@')][0])" 2>/dev/null)}"
[ -f "$OC_ROOT/hooks/redesign.py" ] || OC_ROOT="$HOME/OneCommand"
echo "OC_ROOT=$OC_ROOT"
```

When the current directory already holds code, build in a new subdirectory named after the site's domain
or the business name (`trattoria-sole/`), otherwise here. That directory is `PROJECT_DIR`; run every command below inside it.

Then follow `$OC_ROOT/skills/redesign/SKILL.md` exactly:

1. **R1 — read the old site:** `redesign.py crawl <url>` (a Google link → R0, the profile is the old site), then the browser and PDF steps for pages the crawl
   could not read, then `redesign.py facts`.
2. **R2 — research the operator:** `redesign.py research`, run every listed search (WebSearch / WebFetch), record
   the findings with source and date, `redesign.py validate-research` until it passes. Public business
   information only — the skill's privacy rules are binding.
   Then the photos (skill step R2b): `redesign.py photos collect --wishes "<wishes>"`, the business's own photos
   from directories and social profiles via `photos add`, fitting free stock photos (Unsplash/Pexels, license and
   credit kept). The operator's photos stay "consent required" until `photos consent` records it.
3. **R3 — plan:** `redesign.py plan --wishes "<the user's wishes>"`. Tell the user in at most three lines:
   business and industry, what gets built (website + administration software with CRM, modules, pages), how
   many facts were found with source, and the open points from `brief.md`. Do not wait for an answer.
4. **R4 — build:** read `$OC_ROOT/commands/onecommand.md` and execute it completely with this project
   description, in `PROJECT_DIR`:
   > Relaunch von <url> für <Firma>: neue Webseite plus Verwaltungssoftware mit CRM. <wishes>.
   > Grundlage: .onecommand/redesign/brief.md und .onecommand/blueprint-spec.json (redesign-Modus).

   Skip the platform question (the plan chose custom code because of the admin software). Everything else —
   phases, gates, checkpoints, the final block — runs as in every build; the redesign gates
   (`redesign.py check`) are part of Phase 1 and Phase 6 there.
