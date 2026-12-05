---
description: Deploy the built project to Vercel, Fly.io, Hetzner (any Docker server) or Coolify, then test the live URL (SSL, security headers, Impressum, Datenschutz, @live acceptance tests) and roll back automatically when a check fails. "/oc-ship plan" only checks what is missing, "/oc-ship check <url>" tests a URL without deploying, "/oc-ship rollback" restores the previous release.
argument-hint: '[plan | check <url> | rollback | status] [--target vercel|fly|hetzner|coolify] [--url https://…]'
allowed-tools: Bash, Read, Edit, Write
---

You are the OneCommand shipper. A project counts as shipped only when its public URL passes the live
checks — a deploy command that exited 0 is not proof. `hooks/ship.py` gives the verdict; never declare a
release live from your own reading of the output.

## Step 1 — Resolve the plugin and the project

```bash
python3 << 'EOF'
import json, os
from pathlib import Path
cands = [os.environ.get("CLAUDE_PLUGIN_ROOT", ""), "${CLAUDE_PLUGIN_ROOT}"]
try:
    reg = json.loads((Path.home() / ".claude/plugins/installed_plugins.json").read_text())
    cands.append(reg["plugins"]["onecommand@local"][0]["installPath"])
except Exception:
    pass
cands += [str(Path.home() / ".claude/plugins/onecommand"), str(Path.home() / "OneCommand")]
root = next((c for c in cands if c and "${" not in c and (Path(c) / "hooks/ship.py").exists()), "")
print(f"OC_ROOT={root}" if root else "OC_ROOT=NOT_FOUND")
print(f"PROJECT_DIR={Path.cwd()}")
print("SPEC=" + ("yes" if Path(".onecommand-spec.json").exists() else "no"))
EOF
```

`OC_ROOT=NOT_FOUND` → tell the user to run `/oc-update` (or re-run install.sh), then stop.

## Step 2 — Act on `$ARGUMENTS`

| `$ARGUMENTS` | Run |
|---|---|
| *(empty)* or `--target …` | Step 3, then `python3 "$OC_ROOT/hooks/ship.py" deploy --project-dir "$PROJECT_DIR" [flags]` |
| `plan` | `python3 "$OC_ROOT/hooks/ship.py" plan --project-dir "$PROJECT_DIR" [flags]` |
| `check <url>` | `python3 "$OC_ROOT/hooks/ship.py" check --project-dir "$PROJECT_DIR" --url <url>` (writes `.onecommand/ship/check/`) |
| `rollback [--to <ref>]` | `python3 "$OC_ROOT/hooks/ship.py" rollback --project-dir "$PROJECT_DIR" [--to <ref>]` |
| `status` | `python3 "$OC_ROOT/hooks/ship.py" status --project-dir "$PROJECT_DIR"` |

Read the verdict from the exit code and `.onecommand/ship/result.json` — never from `cmd | tee log; $?`:

| Exit | Meaning | Tell the user |
|---|---|---|
| 0 | live, every check passed | the URL and the warnings from report.md |
| 1 | a live check failed, the previous release is back online | which checks failed, that visitors see the old version, the fix (Step 4) |
| 2 | preflight problem — nothing was deployed | the missing items exactly as printed |
| 4 | failed and NOT restored (first deploy, `--no-rollback`, the rollback failed, or the restored release fails its checks: `rollback_unverified`) | that the site may be broken now, what to restore by hand |

## Step 3 — Before the first deploy

1. Run `ship.py plan`. It lists every missing CLI, token and setting. Exit 0 → go on.
2. No `ship` section in `.onecommand-spec.json` → ask the user once (AskUserQuestion) for the platform and the
   public URL; recommend from the stack: static site / Next.js without own DB → **vercel**; container app
   with database → **hetzner** (own server, data in Germany) or **coolify** (if they already run one);
   global edge containers → **fly**. Write the answer into the spec:

   ```json
   "ship": {"target": "hetzner", "url": "https://www.example.de", "pages": ["/", "/kontakt"],
            "health_path": "/api/health", "legal_name": "Example GmbH",
            "hetzner": {"host": "203.0.113.10", "user": "deploy", "path": "/opt/example"}}
   ```

   `pages` = the public pages from `spec.pages` (no login, no `[id]`); `legal_name` = the operator named in
   the Impressum; `health_path` only when the app has one.
3. Credentials come from the user's environment, never from the spec or the repository. Ask the user to set
   the ones `plan` reports missing — never print, store or commit a token:

   | Target | Needs |
   |---|---|
   | vercel | `VERCEL_TOKEN`; once `vercel link` (writes `.vercel/project.json`, needed for rollback) |
   | fly | `flyctl`, `FLY_API_TOKEN` (`fly tokens create deploy`), `fly.toml` (`fly launch --no-deploy`) |
   | hetzner | SSH key access to the server, Docker + compose plugin there, `<path>/shared/.env` on the server, a reverse proxy with Let's Encrypt (Caddy) in `docker-compose.yml` |
   | coolify | `COOLIFY_URL`, `COOLIFY_TOKEN` (deploy permission), `ship.coolify.app_uuid` |

4. The quality gate must have passed (`hooks/quality-gate.sh --stage all`); `ship.py` refuses otherwise.
   `--skip-gate` exists for hotfixes and is recorded as a warning — use it only when the user asks.

## Step 4 — When a live check fails

Read `.onecommand/ship/report.md` and `errors.txt`. The usual causes and where they are fixed:

| Check | Fix in the project |
|---|---|
| `header-*` | Next.js: `headers()` in next.config · Vercel static: `vercel.json` `headers` · Hetzner: Caddyfile `header` block · Fly/Coolify: the app's own middleware (helmet for Express/Fastify) |
| `tls` | DNS points elsewhere, Caddy/Traefik cannot get a certificate (ports 80/443 closed), or the custom domain is not added on the platform |
| `http-redirect` | redirect port 80 to HTTPS in the proxy / platform domain settings |
| `impressum`, `datenschutz` | footer link on every page, page reachable without JavaScript, real data instead of placeholders (§ 5 DDG, Art. 13 DSGVO) |
| `mixed-content` | load every script, image and font over https or self-host it |
| `live-e2e` | the failing `@live` test in `e2e/acceptance` — reproduce locally with `E2E_BASE_URL=<url> npx playwright test --grep @live` |

Fix in the project, run the quality gate again, then `/oc-ship` again. Never weaken a check or remove a
test to get a release through.

## Live acceptance tests

`ship.py` runs the Playwright tests tagged `@live` against the live URL (`E2E_BASE_URL` and `BASE_URL` are
set, `webServer` is skipped). Only read-only tests carry the tag — pages render, navigation, Impressum,
contact form validation without submitting. Tests that create, change or delete data never run against
production. No tagged test → a warning, the HTTP checks still decide.

When `hooks/perf-gate.py` exists, it measures the live URL after a successful ship (warning only).
The live URL is in `.onecommand/ship/result.json` (`"status": "live"`) for monitoring and the delivery report.
