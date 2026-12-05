---
name: error-monitoring
description: Wires production error reporting into every web build with a backend — Sentry-compatible SDK pointed at a self-hosted GlitchTip (errors, uptime checks, e-mail alerts, data on the customer's server), DSN only from the environment, PII scrubbing, a health route with a token-protected probe, deploy/monitoring/ with the GlitchTip compose file and setup guide. Verified by hooks/monitoring-check.py (static in the gate's static stage, probe in the tour stage).
---

# Error monitoring

A delivered app that throws in production tells nobody. The visitor sees an error page, the log rotates away,
and the customer hears about it weeks later from their own customers. This skill makes every error reach the
team within a minute, and makes "is the site up?" a checked fact instead of a hope.

**Provider:** GlitchTip, self-hosted. It speaks the Sentry protocol, so the official Sentry SDKs send to it
unchanged. One service holds errors, uptime checks and e-mail alerts, and the data stays on the customer's server
(GDPR: no processor agreement with a US cloud, no transfer). `spec.monitoring.provider: "sentry"` switches the
guide to Sentry cloud — same code, different DSN; the privacy policy then names Sentry.

Runs in Phase 3 (inside the live-integrations phase runner) when the spec has a `monitoring` section. Done when:

```bash
python3 "$OC_ROOT/hooks/monitoring-check.py" static --project-dir "$PROJECT_DIR"   # exit 0
```

The gate's `tour` stage then runs `monitoring-check.py probe`: production build, DSN pointed at a local fake
GlitchTip, health route without header → 200, wrong probe token → no event, right token → the test error
arrives, and the event carries neither the request's cookie nor its Authorization header.

## Step 1 — Read the spec

```bash
python3 - << 'EOF'
import json
s = json.load(open(".onecommand-spec.json"))
m = s.get("monitoring") or {}
print("PROVIDER:", m.get("provider", "glitchtip"))
print("HEALTH:", m.get("health_path", "/api/health"))
print("UPTIME:", m.get("uptime") or ["/", m.get("health_path", "/api/health")])
print("DSN_ENV:", m.get("dsn_env", "SENTRY_DSN"))
print("ALERT:", m.get("alert_email"))
print("STACK:", s.get("tech_stack") or s.get("stack"))
EOF
```

## Step 2 — SDK by framework

Install the official SDK into `dependencies` (not devDependencies — the production server needs it):

| Stack | Package | Server init | Browser init |
|---|---|---|---|
| Next.js (App Router) | `@sentry/nextjs` | `sentry.server.config.ts` + `sentry.edge.config.ts`, loaded by `instrumentation.ts` | `instrumentation-client.ts` |
| Express / Fastify / Hono / NestJS | `@sentry/node` (NestJS: `@sentry/nestjs`) | first import of the server entry (`instrument.ts`) | — or `@sentry/react` / `@sentry/browser` in the SPA |
| SvelteKit | `@sentry/sveltekit` | `hooks.server.ts` | `hooks.client.ts` |
| Remix / React Router 7 | `@sentry/remix` / `@sentry/react-router` | `instrument.server.mjs` | `entry.client.tsx` |
| Nuxt | `@sentry/nuxt` | `sentry.server.config.ts` | `sentry.client.config.ts` |
| Astro | `@sentry/astro` | integration in `astro.config.mjs` | same integration |

### Next.js — the complete wiring

`sentry.server.config.ts` (and the same in `sentry.edge.config.ts`):

```ts
import * as Sentry from "@sentry/nextjs";
import { scrubEvent } from "@/lib/monitoring";

Sentry.init({
  dsn: process.env.SENTRY_DSN,                 // unset → the SDK sends nothing (dev, CI, tests)
  environment: process.env.SENTRY_ENVIRONMENT ?? process.env.NODE_ENV,
  release: process.env.SENTRY_RELEASE,         // set by deploy.sh to the git SHA
  tracesSampleRate: 0,                         // errors only; performance has its own gate
  sendDefaultPii: false,
  beforeSend: scrubEvent,
});
```

`instrumentation.ts`:

```ts
import * as Sentry from "@sentry/nextjs";

export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") await import("./sentry.server.config");
  if (process.env.NEXT_RUNTIME === "edge") await import("./sentry.edge.config");
}

// Errors in Server Components, route handlers and middleware.
export const onRequestError = Sentry.captureRequestError;
```

`instrumentation-client.ts` (browser — only when the app has interactive client code worth watching):

```ts
import * as Sentry from "@sentry/nextjs";
import { scrubEvent } from "@/lib/monitoring";

Sentry.init({
  dsn: process.env.NEXT_PUBLIC_SENTRY_DSN,
  environment: process.env.NEXT_PUBLIC_SENTRY_ENVIRONMENT,
  release: process.env.NEXT_PUBLIC_SENTRY_RELEASE,
  tracesSampleRate: 0,
  sendDefaultPii: false,
  tunnel: "/monitoring",                       // events go through the app's own domain
  beforeSend: scrubEvent,
});
```

`next.config.ts` — wrap the config; no source-map upload and no build telemetry unless the customer configures it:

```ts
import { withSentryConfig } from "@sentry/nextjs";

export default withSentryConfig(nextConfig, {
  tunnelRoute: "/monitoring",
  silent: true,
  telemetry: false,                            // the build plugin would report to sentry.io otherwise
  sourcemaps: { disable: !process.env.SENTRY_AUTH_TOKEN },
});
```

`app/global-error.tsx` reports React render errors in the browser:

```tsx
"use client";
import * as Sentry from "@sentry/nextjs";
import { useEffect } from "react";

export default function GlobalError({ error }: { error: Error & { digest?: string } }) {
  useEffect(() => { Sentry.captureException(error); }, [error]);
  return (<html lang="de"><body><h1>Etwas ist schiefgelaufen.</h1><p>Wir sind informiert und kümmern uns darum.</p></body></html>);
}
```

The text follows `ui_language`; the page uses the app's design tokens like every other page.

## Step 3 — Scrubbing (`lib/monitoring.ts`)

An error event must never carry what identifies a visitor or opens an account. The probe checks cookie and
Authorization header; the function removes more:

```ts
import type { ErrorEvent } from "@sentry/core";

const EMAIL = /[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi;
const IBAN = /\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}\b/g;
const SECRET_KEYS = /pass(word)?|token|secret|authorization|cookie|api[-_]?key|iban|session/i;

function clean(value: unknown): unknown {
  if (typeof value === "string") return value.replace(EMAIL, "[email]").replace(IBAN, "[iban]");
  if (Array.isArray(value)) return value.map(clean);
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, SECRET_KEYS.test(k) ? "[filtered]" : clean(v)]));
  }
  return value;
}

export function scrubEvent(event: ErrorEvent): ErrorEvent | null {
  if (event.request) {
    delete event.request.cookies;
    delete event.request.data;                 // form bodies: names, addresses, health data
    if (event.request.headers) {
      for (const h of Object.keys(event.request.headers)) {
        if (/^(cookie|authorization|x-monitoring-probe|x-forwarded-for|x-real-ip)$/i.test(h)) delete event.request.headers[h];
      }
    }
    if (event.request.query_string) event.request.query_string = "[filtered]";
  }
  if (event.user) event.user = event.user.id ? { id: String(event.user.id) } : undefined;   // internal id only
  event.extra = clean(event.extra) as typeof event.extra;
  event.contexts = clean(event.contexts) as typeof event.contexts;
  if (event.exception?.values) {
    for (const ex of event.exception.values) if (ex.value) ex.value = clean(ex.value) as string;
  }
  return event;
}
```

Set `Sentry.setUser({ id })` after login with the internal user id only — never e-mail or name.

## Step 4 — Health route with probe

`app/api/health/route.ts` (or `monitoring.health_path` in the project's framework):

```ts
import * as Sentry from "@sentry/nextjs";
import { timingSafeEqual } from "node:crypto";
import { NextResponse } from "next/server";
import { prisma } from "@/lib/db";

export const dynamic = "force-dynamic";

function isProbe(header: string | null): boolean {
  const token = process.env.MONITORING_PROBE_TOKEN;
  if (!token || !header) return false;                      // unset token = probe off
  const a = Buffer.from(header), b = Buffer.from(token);
  return a.length === b.length && timingSafeEqual(a, b);
}

export async function GET(req: Request) {
  if (isProbe(req.headers.get("x-monitoring-probe"))) {
    Sentry.captureException(new Error("OneCommand monitoring probe"));
    await Sentry.flush(2000);                               // serverless: send before the function ends
    return NextResponse.json({ status: "probe sent" }, { status: 500 });
  }
  try {
    await prisma.$queryRaw`SELECT 1`;
    return NextResponse.json({ status: "ok", db: "ok", release: process.env.SENTRY_RELEASE ?? null });
  } catch {
    return NextResponse.json({ status: "degraded", db: "unreachable" }, { status: 503 });
  }
}
```

- The health route is public, answers fast, reveals nothing internal (no versions of libraries, no stack traces).
- The middleware/auth guard lets `monitoring.health_path` and the tunnel route (`/monitoring`) through.
- No database: answer `{ "status": "ok" }`.
- The automation-installer's watchdog and Docker healthcheck use the same route.

## Step 5 — Environment

`.env.example` (values empty — the deployment fills them):

```bash
# Error monitoring (GlitchTip) — empty DSN = nothing is sent
SENTRY_DSN=
NEXT_PUBLIC_SENTRY_DSN=
SENTRY_ENVIRONMENT=production
SENTRY_RELEASE=
# Random string; GET /api/health with header "x-monitoring-probe: <token>" sends a test error
MONITORING_PROBE_TOKEN=
```

`deploy.sh` (automation-installer) exports `SENTRY_RELEASE=$(git rev-parse --short HEAD)` and passes it to
`docker compose build` as build args. Shell exports alone reach neither the image build nor the container, so:

- `Dockerfile` (builder stage, before `npm run build`):
  ```dockerfile
  ARG SENTRY_RELEASE
  ARG NEXT_PUBLIC_SENTRY_RELEASE
  ENV SENTRY_RELEASE=$SENTRY_RELEASE NEXT_PUBLIC_SENTRY_RELEASE=$NEXT_PUBLIC_SENTRY_RELEASE
  ```
  and `ENV SENTRY_RELEASE=$SENTRY_RELEASE` again in the runner stage (`ARG SENTRY_RELEASE` first).
- `docker-compose.yml`, app service: `build.args: [SENTRY_RELEASE, NEXT_PUBLIC_SENTRY_RELEASE]` and
  `environment: SENTRY_RELEASE: ${SENTRY_RELEASE:-unknown}` plus `SENTRY_DSN: ${SENTRY_DSN:-}`.
- Vercel/Netlify: set `SENTRY_RELEASE` from the platform's commit variable (`VERCEL_GIT_COMMIT_SHA`).

## Step 6 — `deploy/monitoring/` for the customer's server

`deploy/monitoring/docker-compose.yml` — based on GlitchTip's official sample, every secret from `.env`:

```yaml
x-environment: &default-environment
  DATABASE_URL: postgres://glitchtip:${POSTGRES_PASSWORD}@postgres:5432/glitchtip
  SECRET_KEY: ${SECRET_KEY}                 # openssl rand -hex 32
  PORT: 8000
  EMAIL_URL: ${EMAIL_URL}                   # smtp://user:password@smtp.example.de:587
  GLITCHTIP_DOMAIN: ${GLITCHTIP_DOMAIN}     # https://fehler.example.de
  DEFAULT_FROM_EMAIL: ${DEFAULT_FROM_EMAIL}
  ENABLE_USER_REGISTRATION: "false"         # the admin invites the team
  CELERY_WORKER_AUTOSCALE: "1,3"
  CELERY_WORKER_MAX_TASKS_PER_CHILD: "10000"

x-depends_on: &default-depends_on
  - postgres
  - redis

services:
  postgres:
    image: postgres:16
    environment:
      POSTGRES_USER: glitchtip
      POSTGRES_DB: glitchtip
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    restart: unless-stopped
    volumes:
      - pg-data:/var/lib/postgresql/data
  redis:
    image: valkey/valkey:8
    restart: unless-stopped
  web:
    image: glitchtip/glitchtip
    depends_on: *default-depends_on
    ports:
      - "127.0.0.1:8000:8000"               # behind the reverse proxy (HTTPS), never open to the internet
    environment: *default-environment
    restart: unless-stopped
    volumes:
      - uploads:/code/uploads
  worker:
    image: glitchtip/glitchtip
    command: ./bin/run-celery-with-beat.sh
    depends_on: *default-depends_on
    environment: *default-environment
    restart: unless-stopped
    volumes:
      - uploads:/code/uploads
  migrate:
    image: glitchtip/glitchtip
    depends_on: *default-depends_on
    command: ./bin/run-migrate.sh
    environment: *default-environment

volumes:
  pg-data:
  uploads:
```

`deploy/monitoring/.env.example` lists `POSTGRES_PASSWORD`, `SECRET_KEY`, `EMAIL_URL`, `GLITCHTIP_DOMAIN`,
`DEFAULT_FROM_EMAIL`. The real `.env` is in `.gitignore`.

`deploy/monitoring/README.md` — the customer's admin follows it once, in the language of `ui_language`:

1. **Start:** copy `.env.example` to `.env`, fill it, `docker compose up -d`; reverse proxy (Caddy/nginx) from
   `GLITCHTIP_DOMAIN` to `127.0.0.1:8000` with HTTPS.
2. **Admin account:** `docker compose exec web ./manage.py createsuperuser`, log in, create the organisation.
3. **Project:** New project → platform of the stack → copy the DSN into the app's `SENTRY_DSN` (and
   `NEXT_PUBLIC_SENTRY_DSN` for browser reporting), redeploy.
4. **Test error:** `curl -H "x-monitoring-probe: $MONITORING_PROBE_TOKEN" https://<app>/api/health` — the issue
   "OneCommand monitoring probe" appears within a minute. Resolve it.
5. **Uptime checks:** Uptime Monitors → one GET monitor per path in `monitoring.uptime`, written out with the
   production domain (every path listed — `https://<app>/`, `https://<app>/api/health`, …), interval 60 s,
   expected status 200.
6. **Alerts:** Project settings → Alerts → e-mail to `monitoring.alert_email` for new issues and for uptime
   failures; invite the team.
7. **Retention:** Organisation settings → event retention 90 days (GDPR: no longer than needed).
8. **Privacy policy:** a sentence that technical error reports (without names, e-mail or IP) are processed on
   the operator's own server to keep the service running (Art. 6 (1) f GDPR). Sentry cloud instead: name the
   processor and the transfer.

## Rules

- No DSN in the source, no `sendDefaultPii: true`, no `tracesSampleRate` above 0.1 (cost and data).
- The SDK must not change behaviour without a DSN: tests, dev and the UI tour run without one and see no
  third-party request.
- Never swallow an error to "report" it: report and rethrow, or report and show the error state.
- Expected outcomes are not errors: validation failures (400/422), "not found" (404) and failed logins are not
  sent — they would bury the real ones.
- The probe is the only artificial error. No "test" routes besides it.

## Delivery

The delivery report gets a "Monitoring" section: provider, what is reported (server, browser), the health
route, the uptime paths, the alert address, the probe result from the gate, and the steps of
`deploy/monitoring/README.md` as a go-live checklist.
