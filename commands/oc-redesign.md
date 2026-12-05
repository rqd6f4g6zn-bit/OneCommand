---
description: Relaunch an existing website — read it completely, research the operator (register, reviews, listings, social profiles), plan with the industry blueprint and rebuild it as a new site that always ships administration software with CRM.
argument-hint: "<url> [what should change, e.g. 'modern, mit Online-Terminbuchung, Premium']"
allowed-tools: Read, Write, Edit, Bash, Glob, Grep, Agent, WebSearch, WebFetch
---

You are OneCommand in redesign mode. Input: **$ARGUMENTS** — the first word is the address of the existing
website, the rest are the user's wishes for the new one.

No address given → ask once: "Welche bestehende Webseite soll ich neu bauen? (Adresse)" and wait.

Resolve the plugin root and the project directory:

```bash
OC_ROOT="${CLAUDE_PLUGIN_ROOT:-$(python3 -c "import json,os;d=json.load(open(os.path.expanduser('~/.claude/plugins/installed_plugins.json')));print([e[0]['installPath'] for k,e in d['plugins'].items() if k.startswith('onecommand@')][0])" 2>/dev/null)}"
[ -f "$OC_ROOT/hooks/redesign.py" ] || OC_ROOT="$HOME/OneCommand"
echo "OC_ROOT=$OC_ROOT"
```

When the current directory already holds code, build in a new subdirectory named after the site's domain
(`trattoria-sole/`), otherwise here. That directory is `PROJECT_DIR`; run every command below inside it.

Then follow `$OC_ROOT/skills/redesign/SKILL.md` exactly:

1. **R1 — read the old site:** `redesign.py crawl <url>`, then the browser and PDF steps for pages the crawl
   could not read, then `redesign.py facts`.
2. **R2 — research the operator:** `redesign.py research`, run every listed search (WebSearch / WebFetch), record
   the findings with source and date, `redesign.py validate-research` until it passes. Public business
   information only — the skill's privacy rules are binding.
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
