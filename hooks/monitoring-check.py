#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-UrbanHolding-Proprietary
# Copyright (c) 2026 Urban Holding UG. All rights reserved. No AI training or TDM (Sec. 44b UrhG); see LICENSE.
"""OneCommand error monitoring — errors after go-live reach the team, not only the visitor.

A delivered app that throws in production tells nobody: the visitor sees an error page, the log rotates
away, and the customer hears about it weeks later. Every web build with a backend therefore ships with a
Sentry-compatible error reporter that points at a self-hosted GlitchTip (errors, uptime checks and e-mail
alerts in one service, data stays on the customer's server — GDPR). The `error-monitoring` skill wires it;
this script proves it.

static   (gate stage "static", step "monitoring") reads the code:
         - a Sentry-compatible SDK in package.json (@sentry/nextjs, @sentry/node, … — GlitchTip speaks their protocol),
         - Sentry.init with the DSN from the environment, never a DSN in the source,
         - no sendDefaultPii: true; a beforeSend that scrubs,
         - browser reporting through a tunnel on the app's own domain (warning when missing),
         - the health route (monitoring.health_path) and the probe (MONITORING_PROBE_TOKEN, header x-monitoring-probe),
         - .env.example lists the DSN variable and MONITORING_PROBE_TOKEN,
         - provider glitchtip: deploy/monitoring/docker-compose.yml with GlitchTip whose secrets come from the
           environment, and deploy/monitoring/README.md naming every uptime URL of monitoring.uptime.
probe    (gate stage "tour", step "monitoring-probe") runs the production build with the DSN pointing at a local
         fake GlitchTip and checks:
         - the health route answers 200 without the probe header,
         - a wrong probe token produces no event,
         - the right token produces the test error "OneCommand monitoring probe" at the ingest endpoint,
         - the event carries neither the request's cookie nor its Authorization header (no PII, no secrets).
validate checks spec.monitoring (Phase 1).

spec.monitoring:
  {"provider": "glitchtip", "health_path": "/api/health", "uptime": ["/", "/api/health"],
   "dsn_env": "SENTRY_DSN", "alert_email": "it@example.de"}

Exit codes: 0 ok · 1 problems · 2 usage error · 3 not applicable (no monitoring section / no package.json)
"""

from __future__ import annotations

import argparse
import gzip
import importlib.util
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HOOKS = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("oc_ui_tour", HOOKS / "ui-tour.py")
tour = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tour)  # type: ignore[union-attr]

SDKS = ("@sentry/nextjs", "@sentry/node", "@sentry/react", "@sentry/browser", "@sentry/sveltekit", "@sentry/remix",
        "@sentry/vue", "@sentry/astro", "@sentry/nuxt", "@sentry/bun", "@sentry/nestjs", "@sentry/angular",
        "@sentry/solidstart", "@sentry/react-router")
DSN_VARS = ("SENTRY_DSN", "NEXT_PUBLIC_SENTRY_DSN", "PUBLIC_SENTRY_DSN", "VITE_SENTRY_DSN", "GLITCHTIP_DSN",
            "NUXT_PUBLIC_SENTRY_DSN")
PROVIDERS = ("glitchtip", "sentry")
KEYS = {"provider", "health_path", "uptime", "dsn_env", "alert_email", "release_env"}
PROBE_MARKER = "OneCommand monitoring probe"
PROBE_HEADER = "x-monitoring-probe"
SOURCE_EXT = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte", ".astro"}
SKIP_DIRS = {"node_modules", ".next", "dist", "build", "out", ".onecommand", "coverage", "test-results",
             "playwright-report", ".git", ".turbo", ".vercel", ".svelte-kit", ".nuxt", ".output", "e2e", "tests",
             "__tests__", "deploy"}
HARDCODED_DSN = re.compile(r"https?://[0-9a-f]{16,}(:[0-9a-f]+)?@[\w.-]+(:\d+)?/\d+", re.I)
COMPOSE = Path("deploy/monitoring/docker-compose.yml")
SETUP = Path("deploy/monitoring/README.md")


def log(msg: str) -> None:
    print(f"[monitoring] {msg}", flush=True)


def load_spec(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"[monitoring] spec not found: {path}") from None
    except ValueError as exc:
        raise SystemExit(f"[monitoring] spec is not valid JSON ({path}): {exc}") from None


def section(spec: dict[str, Any]) -> dict[str, Any] | None:
    mon = spec.get("monitoring")
    return mon if isinstance(mon, dict) else None


def health_path(mon: dict[str, Any]) -> str:
    return str(mon.get("health_path") or "/api/health")


# ─── validate ─────────────────────────────────────────────────────────────────

def validate(spec: dict[str, Any]) -> list[str]:
    mon = spec.get("monitoring")
    if mon is None:
        return []
    if not isinstance(mon, dict):
        return ['monitoring must be an object, e.g. {"provider": "glitchtip", "health_path": "/api/health", '
                '"uptime": ["/", "/api/health"]}']
    errors = []
    unknown = sorted(set(mon) - KEYS)
    if unknown:
        errors.append(f"monitoring: unknown key(s) {', '.join(unknown)} — allowed: {', '.join(sorted(KEYS))}")
    if mon.get("provider", "glitchtip") not in PROVIDERS:
        errors.append(f"monitoring.provider must be one of {', '.join(PROVIDERS)} (glitchtip: self-hosted, GDPR)")
    if not health_path(mon).startswith("/"):
        errors.append("monitoring.health_path must be a path like /api/health")
    uptime = mon.get("uptime")
    if uptime is not None and (not isinstance(uptime, list) or not all(isinstance(u, str) and u.startswith("/") for u in uptime)):
        errors.append("monitoring.uptime must be a list of paths (\"/\", \"/api/health\") — GlitchTip checks them every minute")
    if mon.get("dsn_env") is not None and not re.fullmatch(r"[A-Z][A-Z0-9_]*", str(mon["dsn_env"])):
        errors.append("monitoring.dsn_env must be an environment variable name like SENTRY_DSN")
    email = mon.get("alert_email")
    if email is not None and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", str(email), re.I):
        errors.append("monitoring.alert_email must be an e-mail address (a demo fact until the customer names one)")
    if isinstance(spec.get("wordpress"), dict):
        errors.append("monitoring is for apps with their own backend — a WordPress site is monitored by its host")
    return errors


def cmd_validate(args: argparse.Namespace) -> int:
    spec = load_spec(Path(args.spec))
    if section(spec) is None and spec.get("monitoring") is None:
        log("spec has no monitoring section — not applicable")
        return 3
    errors = validate(spec)
    for e in errors:
        print(f"  ✗ {e}")
    if not errors:
        log("valid")
    return 1 if errors else 0


# ─── static ───────────────────────────────────────────────────────────────────

def source_files(project: Path) -> list[Path]:
    files = []
    for root, dirs, names in os.walk(project):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for name in names:
            if Path(name).suffix in SOURCE_EXT and not re.search(r"\.(test|spec)\.[cm]?[jt]sx?$", name):
                files.append(Path(root) / name)
    return files


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def init_calls(text: str) -> list[str]:
    """The argument text of every Sentry.init({...}) / init({...}) from a Sentry package, by brace matching."""
    calls = []
    for m in re.finditer(r"\b(?:Sentry\.)?init\s*\(\s*\{", text):
        if not m.group(0).startswith("Sentry.") and "@sentry/" not in text:
            continue
        depth, i = 0, m.end() - 1
        while i < len(text):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    calls.append(text[m.end() - 1:i + 1])
                    break
            i += 1
    return calls


def static_check(project: Path, spec: dict[str, Any]) -> tuple[list[str], list[str]]:
    mon = section(spec) or {}
    errors: list[str] = []
    warnings: list[str] = []
    try:
        pkg = json.loads((project / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["package.json missing or not valid JSON"], []
    deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
    sdks = [s for s in SDKS if s in deps]
    if not sdks:
        errors.append("no Sentry-compatible SDK in package.json — add the one for the framework (@sentry/nextjs, "
                      "@sentry/node, …); GlitchTip receives their events")
    elif not any(s in (pkg.get("dependencies") or {}) for s in sdks):
        errors.append(f"{sdks[0]} is a devDependency — the production build needs it in dependencies")

    files = source_files(project)
    texts = {f: read(f) for f in files}
    dsn_vars = set(DSN_VARS) | ({str(mon["dsn_env"])} if mon.get("dsn_env") else set())
    inits: list[tuple[Path, str]] = []
    for f, text in texts.items():
        rel = f.relative_to(project)
        for m in HARDCODED_DSN.finditer(text):
            errors.append(f"{rel}: DSN in the source ({m.group(0)[:40]}…) — read it from process.env, the key belongs to the deployment")
        if re.search(r"sendDefaultPii\s*:\s*true", text):
            errors.append(f"{rel}: sendDefaultPii: true sends IP addresses, cookies and user data — remove it")
        for call in init_calls(text):
            inits.append((rel, call))
    if sdks and not inits:
        errors.append("no Sentry.init({...}) found — initialise the SDK on the server (instrumentation.ts / server entry)")
    browser_side = False
    for rel, call in inits:
        dsn = re.search(r"\bdsn\s*:\s*([^,\n}]+)", call)
        if not dsn:
            errors.append(f"{rel}: Sentry.init without dsn — pass dsn: process.env.SENTRY_DSN (no DSN set = nothing is sent)")
        elif not re.search(r"(process\.env|import\.meta\.env|useRuntimeConfig|\$env|env\.)", dsn.group(1)) \
                and not any(v in dsn.group(1) for v in dsn_vars):
            errors.append(f"{rel}: dsn is not read from the environment ({dsn.group(1).strip()[:50]})")
        if not re.search(r"\bbeforeSend\s*[:(]", call):
            # The probe can only check cookie and Authorization; e-mail addresses, form bodies and tokens in messages
            # are removed by the scrubber alone, so a missing one blocks.
            errors.append(f"{rel}: Sentry.init has no beforeSend — scrub e-mail addresses, tokens and request bodies "
                          "before an event leaves the server (skill error-monitoring, Step 3: beforeSend: scrubEvent)")
        if re.search(r"NEXT_PUBLIC_|PUBLIC_|VITE_|client", str(rel) + call):
            browser_side = True
            if not re.search(r"\btunnel\s*:", call) and not any(re.search(r"tunnelRoute\s*:", t) for t in texts.values()):
                warnings.append(f"{rel}: browser reporting without tunnel — route events through the app's own domain "
                                "(tunnel: \"/monitoring\" or withSentryConfig tunnelRoute), else every visitor's browser "
                                "talks to the monitoring host and ad blockers drop the events")
    if not any(re.search(r"\brelease\s*:", call) for _, call in inits) and inits:
        warnings.append("Sentry.init sets no release — tag events with the deployed version "
                        "(release: process.env.SENTRY_RELEASE) so a fix can be checked per release")

    hp = health_path(mon)
    all_text = "\n".join(texts.values())
    route_dir = hp.strip("/")
    route_files = [project / p for p in (f"app/{route_dir}/route.ts", f"app/{route_dir}/route.js",
                                         f"src/app/{route_dir}/route.ts", f"src/app/{route_dir}/route.js",
                                         f"pages/{route_dir}.ts", f"pages/{route_dir}.js",
                                         f"src/pages/{route_dir}.ts", f"src/pages/{route_dir}.js",
                                         f"src/routes/{route_dir}/+server.ts", f"src/routes/{route_dir}/+server.js")]
    if not any(p.exists() for p in route_files) and hp not in all_text:
        errors.append(f"no health route {hp} — it answers 200 with {{\"status\": \"ok\"}} (and the database check); "
                      "uptime monitoring and the probe use it")
    if "MONITORING_PROBE_TOKEN" not in all_text or PROBE_HEADER not in all_text.lower():
        errors.append(f"no monitoring probe — {hp} throws and reports \"{PROBE_MARKER}\" when the request header "
                      f"{PROBE_HEADER} equals process.env.MONITORING_PROBE_TOKEN (unset token = probe off)")
    env_example = next((project / n for n in (".env.example", ".env.sample", ".env.template") if (project / n).exists()), None)
    if env_example is None:
        errors.append(".env.example is missing — it lists SENTRY_DSN and MONITORING_PROBE_TOKEN for the deployment")
    else:
        env_text = read(env_example)
        if not any(re.search(rf"^\s*{v}\s*=", env_text, re.M) for v in dsn_vars):
            errors.append(f"{env_example.name} does not list the DSN variable ({mon.get('dsn_env') or 'SENTRY_DSN'}=)")
        if not re.search(r"^\s*MONITORING_PROBE_TOKEN\s*=", env_text, re.M):
            errors.append(f"{env_example.name} does not list MONITORING_PROBE_TOKEN=")
        if browser_side and not re.search(r"^\s*(NEXT_PUBLIC_|PUBLIC_|VITE_|NUXT_PUBLIC_)SENTRY_DSN\s*=", env_text, re.M):
            warnings.append(f"{env_example.name}: browser reporting is set up but no public DSN variable is listed")

    if mon.get("provider", "glitchtip") == "glitchtip":
        compose = project / COMPOSE
        if not compose.exists():
            errors.append(f"{COMPOSE} is missing — GlitchTip (web, worker, Postgres, Valkey/Redis) for the customer's server")
        else:
            text = read(compose)
            if "glitchtip/glitchtip" not in text:
                errors.append(f"{COMPOSE} does not run the glitchtip/glitchtip image")
            for var in ("SECRET_KEY", "GLITCHTIP_DOMAIN", "EMAIL_URL"):
                if var not in text:
                    errors.append(f"{COMPOSE} does not set {var} (from the environment: ${{{var}}})")
            for m in re.finditer(r"(SECRET_KEY|POSTGRES_PASSWORD)\s*[:=]\s*['\"]?([^\s'\"$]{6,})", text):
                errors.append(f"{COMPOSE}: {m.group(1)} is hard-coded — use ${{{m.group(1)}}} from deploy/monitoring/.env")
        setup = project / SETUP
        if not setup.exists():
            errors.append(f"{SETUP} is missing — the steps: start GlitchTip, create the project, copy the DSN, "
                          "set MONITORING_PROBE_TOKEN, send the test error, add the uptime checks and the alert e-mail")
        else:
            text = read(setup)
            for path in mon.get("uptime") or [hp]:
                if path not in text:
                    errors.append(f"{SETUP} does not name the uptime check for {path}")
    return errors, warnings


def cmd_static(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    spec_path = Path(args.spec) if os.path.isabs(args.spec) else project / args.spec
    spec = load_spec(spec_path)
    if section(spec) is None:
        log("spec has no monitoring section — not applicable")
        return 3
    if not (project / "package.json").exists():
        log("no package.json — not applicable")
        return 3
    errors = validate(spec)
    if not errors:
        errors, warnings = static_check(project, spec)
    else:
        warnings = []
    for w in warnings:
        print(f"  ⚠ {w}")
    for e in errors:
        print(f"  ✗ {e}")
    if errors:
        log(f"error: {len(errors)} problem(s) — skill error-monitoring has the wiring")
        return 1
    log("error reporting wired: SDK, DSN from the environment, no PII, health route, probe"
        + (f" ({len(warnings)} warning(s))" if warnings else ""))
    return 0


# ─── probe ────────────────────────────────────────────────────────────────────

class Ingest:
    """A stand-in for GlitchTip's ingest endpoint: stores every request body it receives."""

    def __init__(self) -> None:
        self.bodies: list[str] = []
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 — http.server API
                if "chunked" in (self.headers.get("transfer-encoding") or "").lower():
                    raw = b""   # the Node SDK streams its envelopes
                    while True:
                        size = int(self.rfile.readline().strip().split(b";")[0] or b"0", 16)
                        if size == 0:
                            self.rfile.readline()
                            break
                        raw += self.rfile.read(size)
                        self.rfile.readline()
                else:
                    length = int(self.headers.get("content-length") or 0)
                    raw = self.rfile.read(length) if length else b""
                enc = (self.headers.get("content-encoding") or "").lower()
                try:
                    if enc == "gzip":
                        raw = gzip.decompress(raw)
                    elif enc == "deflate":
                        raw = zlib.decompress(raw)
                except (OSError, zlib.error):
                    pass
                with outer.lock:
                    outer.bodies.append(raw.decode("utf-8", errors="replace"))
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("access-control-allow-origin", "*")
                self.end_headers()
                self.wfile.write(b'{"id":"00000000000000000000000000000000"}')

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(204)
                self.send_header("access-control-allow-origin", "*")
                self.send_header("access-control-allow-headers", "*")
                self.end_headers()

            def log_message(self, *a: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "Ingest":
        self.thread.start()
        return self

    def __exit__(self, *a: Any) -> None:
        self.server.shutdown()
        self.server.server_close()

    def text(self) -> str:
        with self.lock:
            return "\n".join(self.bodies)

    def wait_for(self, needle: str, seconds: float) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if needle in self.text():
                return True
            time.sleep(0.25)
        return needle in self.text()


def get(url: str, headers: dict[str, str] | None = None) -> tuple[int | None, str]:
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 — local URL
            return resp.status, resp.read(4000).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(4000).decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError) as exc:
        return None, str(exc)


def cmd_probe(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    spec_path = Path(args.spec) if os.path.isabs(args.spec) else project / args.spec
    spec = load_spec(spec_path)
    mon = section(spec)
    if mon is None:
        log("spec has no monitoring section — not applicable")
        return 3
    if not (project / "package.json").exists():
        log("no package.json — not applicable")
        return 3
    hp = health_path(mon)
    token = secrets.token_urlsafe(24)
    cookie_secret = "oc-cookie-" + secrets.token_hex(12)
    bearer = "oc-bearer-" + secrets.token_hex(12)
    out_dir = project / ".onecommand" / "monitoring"
    out_dir.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    with Ingest() as ingest:
        dsn = f"http://{secrets.token_hex(16)}@127.0.0.1:{ingest.port}/1"
        env = {var: dsn for var in DSN_VARS}
        if mon.get("dsn_env"):
            env[str(mon["dsn_env"])] = dsn
        # A proxy from the environment (CI, corporate network) must not swallow the local ingest requests.
        no_proxy = ",".join(x for x in (os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or "", "127.0.0.1,localhost") if x)
        env.update({"NO_PROXY": no_proxy, "no_proxy": no_proxy})
        env.update({"MONITORING_PROBE_TOKEN": token, "SENTRY_ENVIRONMENT": "onecommand-probe",
                    "SENTRY_RELEASE": "onecommand-probe"})
        port = tour.free_port(args.port)
        server = tour.Server(project, port, out_dir / "server.log", env)
        log(f"▶ production server on port {port} with the DSN pointing at a local ingest on {ingest.port}")
        problem = server.start(args.start_timeout)
        if problem:
            server.stop()
            print(f"  ✗ {problem}")
            return 1
        try:
            base = server.base_url
            status, body = get(base + hp)
            if status != 200:
                problems.append(f"GET {hp} answered {status} — the health route answers 200 when the app is up ({body[:200]})")
            else:
                print(f"  ✓ GET {hp} → 200")
            before = len(ingest.bodies)
            get(base + hp, {PROBE_HEADER: "wrong-" + token})
            time.sleep(args.quiet)
            if PROBE_MARKER in "\n".join(ingest.bodies[before:]):
                problems.append(f"a wrong {PROBE_HEADER} token produced the probe error — compare it with "
                                "MONITORING_PROBE_TOKEN (constant-time) and do nothing on a mismatch")
            else:
                print("  ✓ wrong probe token: no event")
            status, _ = get(base + hp, {PROBE_HEADER: token, "cookie": f"session={cookie_secret}",
                                        "authorization": f"Bearer {bearer}"})
            if ingest.wait_for(PROBE_MARKER, args.wait):
                print(f"  ✓ probe error arrived at the monitoring endpoint (route answered {status})")
                text = ingest.text()
                if cookie_secret in text:
                    problems.append("the event contains the request's cookie — drop request.cookies in beforeSend "
                                    "and leave sendDefaultPii off")
                if bearer in text:
                    problems.append("the event contains the Authorization header — drop request.headers.authorization in beforeSend")
                if not problems:
                    print("  ✓ no cookie and no Authorization header in the event")
            else:
                problems.append(f"no event with \"{PROBE_MARKER}\" reached the monitoring endpoint within {args.wait}s after "
                                f"GET {hp} with {PROBE_HEADER} — capture the error and await Sentry.flush(2000) before "
                                f"answering; is the SDK initialised in the production server (instrumentation.ts)? "
                                f"Server log: {server.tail(8)}")
        finally:
            server.stop()
        (out_dir / "probe-events.txt").write_text(ingest.text()[:200000], encoding="utf-8")
    for p in problems:
        print(f"  ✗ {p}")
    if problems:
        log(f"error: {len(problems)} problem(s) — events received: {out_dir / 'probe-events.txt'}")
        return 1
    log("errors reach the monitoring — health route, probe and scrubbing verified")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("validate", help="check spec.monitoring")
    p.add_argument("--spec", default=".onecommand-spec.json")
    p.set_defaults(func=cmd_validate)
    for name, func in (("static", cmd_static), ("probe", cmd_probe)):
        p = sub.add_parser(name)
        p.add_argument("--project-dir", default=".")
        p.add_argument("--spec", default=".onecommand-spec.json")
        if name == "probe":
            p.add_argument("--port", type=int, default=3280)
            p.add_argument("--start-timeout", type=int, default=120)
            p.add_argument("--wait", type=float, default=15.0, help="seconds to wait for the probe event")
            p.add_argument("--quiet", type=float, default=3.0, help="seconds to watch for an event after a wrong token")
        p.set_defaults(func=func)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SystemExit as exc:
        if isinstance(exc.code, str):
            print(exc.code, file=sys.stderr)
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())
