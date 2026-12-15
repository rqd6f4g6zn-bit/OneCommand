#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-UrbanHolding-Proprietary
# Copyright (c) 2026 Urban Holding UG. All rights reserved. No AI training or TDM (Sec. 44b UrhG); see LICENSE.
"""OneCommand ship — deploy a built project, test it live, roll back on failure.

A build is "shipped" only when the deployed URL passes the live checks:

  tls          HTTPS with a certificate the system trusts, TLS ≥ 1.2, ≥ min_cert_days left
  http         plain http:// redirects to https:// (never serves the app unencrypted)
  headers      HSTS, Content-Security-Policy, X-Content-Type-Options, frame protection,
               Referrer-Policy (fail) · Permissions-Policy, version leaks, cookies (warn)
  impressum    linked from the home page, answers 200, no placeholders (§ 5 DDG)
  datenschutz  privacy policy linked from the home page and reachable (Art. 13 DSGVO)
  mixed        no http:// scripts, images or stylesheets on the home page
  pages        every ship.pages path answers without 404 / 5xx
  health       ship.health_path answers 200 (header x-monitoring-probe when MONITORING_PROBE_TOKEN is set)
  live-e2e     acceptance tests tagged @live (read-only) run against the live URL
  perf         hooks/perf-gate.py run --base-url <url>, when that script exists (warn only)

When a check fails, the previous release is restored and checked again.

Targets (spec "ship": {"target": …} or --target):

  vercel   vercel CLI + VERCEL_TOKEN; previous production deployment from the Vercel API
           (.vercel/project.json or VERCEL_PROJECT_ID); rollback: vercel rollback <id>
  fly      flyctl + FLY_API_TOKEN; app from ship.fly.app or fly.toml; previous image from
           fly releases --json; rollback: fly deploy --image <previous image>
  hetzner  any SSH server with Docker Compose (Hetzner Cloud, own VPS): releases/<id> + current
           symlink under ship.hetzner.path, shared/.env stays on the server; rollback: previous release
  coolify  COOLIFY_URL + COOLIFY_TOKEN + ship.coolify.app_uuid; Coolify API v1 deploy, poll,
           rollback via /applications/{uuid}/rollback (fallback: /deploy?docker_tag=<previous>)

Spec section (written by spec-analyzer, all keys optional except target and url):

  "ship": {
    "target": "vercel",
    "url": "https://www.example.de",          # the public URL the checks run against
    "pages": ["/", "/leistungen", "/kontakt"],
    "health_path": "/api/health",
    "legal_name": "Example GmbH",             # must appear in the Impressum
    "min_cert_days": 14,
    "live_tests": "@live",                    # Playwright --grep for read-only tests
    "fly": {"app": "example"},
    "hetzner": {"host": "203.0.113.10", "user": "deploy", "port": 22, "path": "/opt/example",
                "compose_file": "docker-compose.yml", "keep": 5},
    "coolify": {"app_uuid": "…"}
  }

Commands:
  plan      preflight only: target, missing CLIs / tokens / config, the commands it would run
  deploy    preflight → remember previous release → deploy → wait → live checks → rollback on failure
  check     live checks against any URL (no deploy)
  rollback  restore the release that was live before the last deploy (or --to <ref>)
  status    print the last result

Output: <project>/.onecommand/ship/result.json, report.md, errors.txt, <step>.log, history.jsonl

Exit codes: 0 live and passed · 1 failed, previous release restored · 2 usage / preflight error
(nothing deployed) · 4 failed and not restored (first deploy, --no-rollback, rollback failed or the
restored release failed its checks). `check` writes to .onecommand/ship/check/, never over the deploy result.
"""

from __future__ import annotations

import argparse
import html.parser
import http.client
import json
import os
import re
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HOOKS = Path(__file__).resolve().parent
TARGETS = ("vercel", "fly", "hetzner", "coolify")
SPEC_FILE = ".onecommand-spec.json"
USER_AGENT = "OneCommand-ship/1 (+live-check)"
MAX_BODY = 3 * 1024 * 1024
HSTS_MIN = 15552000  # 180 days
IMPRESSUM = re.compile(r"impressum|imprint|legal[-_ ]?notice|anbieterkennzeichnung", re.I)
PRIVACY = re.compile(r"datenschutz|privacy", re.I)
PLACEHOLDER = re.compile(r"lorem ipsum|musterstra(ß|ss)e|max mustermann|erika mustermann|\bTODO\b|\bTBD\b|"
                         r"\[(firma|name|adresse|anschrift|telefon|e-?mail)[^\]]*\]|x{3,}", re.I)
EXIT_LIVE, EXIT_ROLLED_BACK, EXIT_USAGE, EXIT_NOT_RESTORED = 0, 1, 2, 4


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str) -> None:
    print(f"[ship] {msg}", flush=True)


class ShipError(Exception):
    """A preflight or usage problem: nothing was deployed."""


# ─── result bookkeeping ───────────────────────────────────────────────────────

class Report:
    MARKS = {"pass": "✓", "fail": "✗", "warn": "⚠", "skipped": "○"}

    def __init__(self, out: Path, verbose: bool = False):
        self.out, self.verbose = out, verbose
        self.steps: list[dict[str, Any]] = []
        self.errors: list[str] = []
        out.mkdir(parents=True, exist_ok=True)

    def record(self, step: str, status: str, detail: str = "", phase: str = "deploy") -> bool:
        self.steps.append({"step": step, "status": status, "detail": detail, "phase": phase})
        log(f"  {self.MARKS[status]} {step}" + (f" — {detail}" if detail else ""))
        if status == "fail":
            self.errors.append(f"===== {step} ({phase}) =====\n{detail}\n")
        return status != "fail"

    def failed(self, phase: str) -> list[str]:
        return [s["step"] for s in self.steps if s["phase"] == phase and s["status"] == "fail"]


class Runner:
    """Runs external commands with a log file per step; secrets never reach a log."""

    def __init__(self, cwd: Path, out: Path, secrets: list[str], verbose: bool = False):
        self.cwd, self.out, self.verbose = cwd, out, verbose
        self.secrets = [s for s in secrets if s and len(s) >= 6]

    def redact(self, text: str) -> str:
        for s in self.secrets:
            text = text.replace(s, "***")
        return text

    def run(self, step: str, cmd: list[str], timeout: int = 900, stdin: bytes | None = None,
            env: dict[str, str] | None = None, cwd: Path | None = None) -> tuple[int, str]:
        logfile = self.out / f"{step}.log"
        shown = self.redact(" ".join(shlex.quote(c) for c in cmd))
        log(f"▶ {step}: {shown}")
        try:
            proc = subprocess.run(cmd, cwd=cwd or self.cwd, input=stdin, capture_output=True, timeout=timeout,
                                  env={**os.environ, **(env or {})},
                                  stdin=None if stdin is not None else subprocess.DEVNULL)
            rc, output = proc.returncode, (proc.stdout + b"\n" + proc.stderr).decode("utf-8", "replace")
        except subprocess.TimeoutExpired as exc:
            rc = 124
            output = ((exc.stdout or b"") + b"\n" + (exc.stderr or b"")).decode("utf-8", "replace")
            output += f"\ntimed out after {timeout}s"
        except FileNotFoundError as exc:
            rc, output = 127, str(exc)
        output = self.redact(output)
        logfile.write_text(f"$ {shown}\n{output}", encoding="utf-8")
        if self.verbose:
            print(output)
        return rc, output


def tail(text: str, lines: int = 25) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


# ─── HTTP helpers ─────────────────────────────────────────────────────────────

class Response:
    def __init__(self, url: str, status: int, headers: list[tuple[str, str]], body: bytes, elapsed: float,
                 chain: list[tuple[str, int]]):
        self.url, self.status, self.body, self.elapsed, self.chain = url, status, body, elapsed, chain
        self.header_list = headers
        self.headers = {k.lower(): v for k, v in headers}

    def all(self, name: str) -> list[str]:
        return [v for k, v in self.header_list if k.lower() == name.lower()]

    @property
    def text(self) -> str:
        charset = "utf-8"
        m = re.search(r"charset=([\w-]+)", self.headers.get("content-type", ""))
        if m:
            charset = m.group(1)
        try:
            return self.body.decode(charset, "replace")
        except LookupError:
            return self.body.decode("utf-8", "replace")


def ssl_context(cafile: str | None) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=cafile) if cafile else ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def fetch(url: str, *, cafile: str | None = None, follow: bool = True, timeout: float = 20,
          method: str = "GET", headers: dict[str, str] | None = None, max_redirects: int = 6) -> Response:
    chain: list[tuple[str, int]] = []
    start = time.monotonic()
    current = url
    origin = urllib.parse.urlsplit(url)[:2]
    extra = dict(headers or {})
    for _ in range(max_redirects + 1):
        parts = urllib.parse.urlsplit(current)
        if parts.scheme not in ("http", "https"):
            raise ValueError(f"unsupported URL scheme: {current}")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if parts.scheme == "https":
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(parts.hostname, port, timeout=timeout,
                                                                           context=ssl_context(cafile))
        else:
            conn = http.client.HTTPConnection(parts.hostname, port, timeout=timeout)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        try:
            conn.request(method, path, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*",
                                                "Accept-Encoding": "identity", **extra})
            resp = conn.getresponse()
            body = resp.read(MAX_BODY) if method != "HEAD" else b""
            status, hdrs = resp.status, resp.getheaders()
        finally:
            conn.close()
        chain.append((current, status))
        location = dict((k.lower(), v) for k, v in hdrs).get("location")
        if follow and status in (301, 302, 303, 307, 308) and location:
            current = urllib.parse.urljoin(current, location)
            if urllib.parse.urlsplit(current)[:2] != origin:
                extra = {}  # never forward probe tokens or other caller headers to another origin
            continue
        return Response(current, status, hdrs, body, time.monotonic() - start, chain)
    raise ValueError(f"more than {max_redirects} redirects from {url}")


class LinkParser(html.parser.HTMLParser):
    """Collects <a href> with their visible text (incl. aria-label / title)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            a = dict(attrs)
            self._href = a.get("href") or ""
            self._text = [a.get("aria-label") or "", a.get("title") or ""]

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join(t.strip() for t in self._text if t and t.strip())))
            self._href = None


def find_link(page: Response, pattern: re.Pattern[str]) -> str | None:
    parser = LinkParser()
    try:
        parser.feed(page.text)
    except Exception:  # malformed HTML must not crash the gate
        return None
    for href, text in parser.links:
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        if pattern.search(text) or pattern.search(href):
            return urllib.parse.urljoin(page.url, href)
    return None


def visible_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", markup)
    return re.sub(r"\s+", " ", re.sub(r"(?s)<[^>]+>", " ", markup))


# ─── live checks ──────────────────────────────────────────────────────────────

def check_tls(url: str, cafile: str | None, min_days: int) -> tuple[str, str]:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        return "fail", f"{url} is not HTTPS"
    host, port = parts.hostname or "", parts.port or 443
    try:
        with socket.create_connection((host, port), timeout=15) as sock:
            with ssl_context(cafile).wrap_socket(sock, server_hostname=host) as tls:
                cert, version = tls.getpeercert(), tls.version()
    except ssl.SSLCertVerificationError as exc:
        return "fail", f"certificate not trusted: {exc.verify_message}"
    except (ssl.SSLError, OSError) as exc:
        return "fail", f"TLS handshake with {host}:{port} failed: {exc}"
    expires = ssl.cert_time_to_seconds(cert["notAfter"])
    days = int((expires - time.time()) // 86400)
    issuer = dict(x[0] for x in cert.get("issuer", ()))
    detail = f"{version}, valid {days} more days, issuer {issuer.get('organizationName') or issuer.get('commonName', '?')}"
    if days < min_days:
        return "fail", f"certificate expires in {days} days (minimum {min_days}) — renewal is not working; {detail}"
    if days < min_days * 2:
        return "warn", f"certificate expires soon — {detail}"
    return "pass", detail


def check_http_redirect(url: str) -> tuple[str, str]:
    parts = urllib.parse.urlsplit(url)
    if parts.port and parts.port != 443:
        return "skipped", f"custom port {parts.port} — no port-80 counterpart to test"
    plain = urllib.parse.urlunsplit(("http", parts.hostname, parts.path or "/", "", ""))
    try:
        resp = fetch(plain, follow=False, timeout=10)
    except (OSError, http.client.HTTPException) as exc:
        return "warn", f"{plain} not reachable ({exc.__class__.__name__}) — visitors typing the bare domain get an error"
    location = resp.headers.get("location", "")
    if resp.status in (301, 302, 307, 308) and location.startswith("https://"):
        return ("pass" if resp.status in (301, 308) else "warn"), f"{plain} → {resp.status} {location}"
    return "fail", f"{plain} answers {resp.status} without redirecting to HTTPS"


def check_headers(resp: Response) -> list[tuple[str, str, str]]:
    h = resp.headers
    out: list[tuple[str, str, str]] = []
    hsts = h.get("strict-transport-security", "")
    m = re.search(r"max-age=(\d+)", hsts)
    if not hsts or not m:
        out.append(("header-hsts", "fail", "Strict-Transport-Security missing"))
    elif int(m.group(1)) < HSTS_MIN:
        out.append(("header-hsts", "warn", f"HSTS max-age {m.group(1)} < {HSTS_MIN} (180 days)"))
    else:
        out.append(("header-hsts", "pass", hsts))
    csp = h.get("content-security-policy", "")
    if not csp:
        ro = h.get("content-security-policy-report-only")
        out.append(("header-csp", "fail", "Content-Security-Policy missing" + (" (only Report-Only set)" if ro else "")))
    else:
        script = re.search(r"script-src([^;]*)", csp) or re.search(r"default-src([^;]*)", csp)
        weak = [w for w in ("'unsafe-eval'", "*") if script and re.search(rf"(^|\s){re.escape(w)}(\s|$)", script.group(1))]
        out.append(("header-csp", "warn" if weak else "pass",
                    f"script-src allows {', '.join(weak)}" if weak else csp[:160]))
    xcto = h.get("x-content-type-options", "").lower()
    out.append(("header-nosniff", "pass" if xcto == "nosniff" else "fail",
                "X-Content-Type-Options: nosniff" if xcto == "nosniff" else "X-Content-Type-Options: nosniff missing"))
    xfo = h.get("x-frame-options", "").upper()
    if xfo in ("DENY", "SAMEORIGIN") or "frame-ancestors" in csp:
        out.append(("header-framing", "pass", f"X-Frame-Options {xfo}" if xfo else "CSP frame-ancestors"))
    else:
        out.append(("header-framing", "fail", "neither X-Frame-Options nor CSP frame-ancestors (clickjacking)"))
    ref = h.get("referrer-policy", "").lower()
    if not ref:
        out.append(("header-referrer", "fail", "Referrer-Policy missing"))
    elif "unsafe-url" in ref or ref == "no-referrer-when-downgrade":
        out.append(("header-referrer", "warn", f"Referrer-Policy {ref} leaks full URLs"))
    else:
        out.append(("header-referrer", "pass", ref))
    out.append(("header-permissions", "pass" if h.get("permissions-policy") else "warn",
                h.get("permissions-policy", "Permissions-Policy missing")[:160]))
    leaks = [f"{k}: {h[k]}" for k in ("server", "x-aspnet-version") if k in h and re.search(r"\d", h[k])]
    if "x-powered-by" in h:
        leaks.append(f"x-powered-by: {h['x-powered-by']}")
    out.append(("header-leak", "warn" if leaks else "pass", "; ".join(leaks) or "no version banner"))
    insecure = [c.split("=", 1)[0] for c in resp.all("set-cookie") if not re.search(r";\s*secure", c, re.I)]
    if insecure:
        out.append(("cookies", "warn", f"cookies without Secure: {', '.join(insecure[:5])}"))
    return out


def check_mixed(resp: Response) -> tuple[str, str]:
    markup = resp.text
    hits = re.findall(r"""<(?:script|img|iframe|video|audio|source)\b[^>]*\bsrc=["']http://[^"']+""", markup, re.I)
    hits += re.findall(r"""<link\b[^>]*\bhref=["']http://[^"']+""", markup, re.I)
    if hits:
        return "fail", f"{len(hits)} insecure resource(s), e.g. {hits[0][:140]}"
    return "pass", "no http:// resources"


def check_legal_page(home: Response, pattern: re.Pattern[str], fallbacks: list[str], label: str,
                     cafile: str | None, legal_name: str | None) -> tuple[str, str]:
    link = find_link(home, pattern)
    if not link:
        for path in fallbacks:
            candidate = urllib.parse.urljoin(home.url, path)
            try:
                if fetch(candidate, cafile=cafile, timeout=15).status == 200:
                    return "fail", f"{candidate} exists but the home page does not link to it ({label} must be one click away)"
            except (OSError, ValueError, http.client.HTTPException):
                pass
        return "fail", f"no {label} link on the home page"
    try:
        page = fetch(link, cafile=cafile, timeout=20)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        return "fail", f"{link} not reachable: {exc}"
    if page.status != 200:
        return "fail", f"{link} answers {page.status}"
    text = visible_text(page.text)
    if len(text.strip()) < 200:
        return "fail", f"{link} has almost no text ({len(text.strip())} characters) — rendered client-side or empty"
    hit = PLACEHOLDER.search(text)
    if hit:
        return "fail", f"{link} contains a placeholder: “{hit.group(0)}”"
    if label == "Impressum":
        if legal_name and legal_name.lower() not in text.lower():
            return "fail", f"{link} does not name {legal_name}"
        if re.search(r"§\s*5\s*TMG", text):
            return "warn", f"{link} cites § 5 TMG — replaced by § 5 DDG since 14 May 2024"
        if not legal_name:
            return "warn", f"{link} reachable, but ship.legal_name is not set — the operator's name was not verified"
    return "pass", link


def live_checks(url: str, spec_ship: dict[str, Any], report: Report, phase: str, *, cafile: str | None,
                project: Path | None, run_browser: bool, runner: Runner | None) -> bool:
    ok = True
    status, detail = check_tls(url, cafile, int(spec_ship.get("min_cert_days", 14)))
    ok = report.record("tls", status, detail, phase) and ok
    status, detail = check_http_redirect(url)
    ok = report.record("http-redirect", status, detail, phase) and ok
    try:
        home = fetch(url, cafile=cafile)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        report.record("home", "fail", f"{url} not reachable: {exc}", phase)
        return False
    if home.status != 200:
        report.record("home", "fail", f"{url} answers {home.status} (via {' → '.join(f'{u} {s}' for u, s in home.chain)})",
                      phase)
        return False
    if urllib.parse.urlsplit(home.url).scheme != "https":
        ok = report.record("home", "fail", f"redirects to unencrypted {home.url}", phase) and False
    else:
        speed = "warn" if home.elapsed > 3 else "pass"
        ok = report.record("home", speed, f"200 in {home.elapsed:.2f}s" + (" (slow)" if speed == "warn" else ""),
                           phase) and ok
    for step, status, detail in check_headers(home):
        ok = report.record(step, status, detail, phase) and ok
    status, detail = check_mixed(home)
    ok = report.record("mixed-content", status, detail, phase) and ok
    legal_name = spec_ship.get("legal_name")
    status, detail = check_legal_page(home, IMPRESSUM, ["/impressum", "/imprint", "/legal-notice"], "Impressum",
                                      cafile, legal_name)
    ok = report.record("impressum", status, detail, phase) and ok
    status, detail = check_legal_page(home, PRIVACY, ["/datenschutz", "/privacy", "/datenschutzerklaerung"],
                                      "Datenschutz", cafile, None)
    ok = report.record("datenschutz", status, detail, phase) and ok
    bad: list[str] = []
    for path in spec_ship.get("pages") or []:
        target = urllib.parse.urljoin(url, path)
        try:
            page = fetch(target, cafile=cafile)
        except (OSError, ValueError, http.client.HTTPException) as exc:
            bad.append(f"{path}: {exc.__class__.__name__}")
            continue
        if page.status == 404 or page.status >= 500:
            bad.append(f"{path}: {page.status}")
        elif page.status == 200 and "html" in page.headers.get("content-type", "html"):
            status, detail = check_mixed(page)
            if status == "fail":
                bad.append(f"{path}: mixed content — {detail}")
    if spec_ship.get("pages"):
        ok = report.record("pages", "fail" if bad else "pass",
                           "; ".join(bad) if bad else f"{len(spec_ship['pages'])} page(s) reachable", phase) and ok
    if spec_ship.get("health_path"):
        target = urllib.parse.urljoin(url, spec_ship["health_path"])
        probe = os.environ.get("MONITORING_PROBE_TOKEN")
        try:
            code = fetch(target, cafile=cafile, headers={"x-monitoring-probe": probe} if probe else None).status
            ok = report.record("health", "pass" if code == 200 else "fail", f"{target} → {code}", phase) and ok
        except (OSError, ValueError, http.client.HTTPException) as exc:
            ok = report.record("health", "fail", f"{target}: {exc}", phase) and False
    if run_browser and project is not None and runner is not None:
        ok = live_e2e(url, spec_ship, report, phase, project, runner) and ok
    return ok


def playwright_config(project: Path) -> Path | None:
    for name in ("playwright.config.ts", "playwright.config.js", "playwright.config.mjs"):
        if (project / name).is_file():
            return project / name
    return None


def tagged_tests(project: Path, tag: str) -> int:
    count = 0
    for folder in ("e2e", "tests", "test"):
        base = project / folder
        if not base.is_dir():
            continue
        for f in base.rglob("*"):
            if f.suffix in (".ts", ".js", ".mjs") and "node_modules" not in f.parts and f.is_file():
                count += f.read_text(errors="replace").count(tag)
    return count


def live_e2e(url: str, spec_ship: dict[str, Any], report: Report, phase: str, project: Path, runner: Runner) -> bool:
    tag = spec_ship.get("live_tests", "@live")
    config = playwright_config(project)
    if not config:
        return report.record("live-e2e", "warn", "no playwright.config — only HTTP checks ran", phase)
    if not tagged_tests(project, tag):
        return report.record("live-e2e", "warn", f"no acceptance test tagged {tag} (read-only tests that may run "
                                                 "against production) — only HTTP checks ran", phase)
    results = report.out / f"live-e2e-{phase}.json"
    npx = "npx.cmd" if os.name == "nt" else "npx"
    rc, output = runner.run(f"live-e2e-{phase}", [npx, "playwright", "test", "--config", str(config), "--grep", tag,
                                                  "--reporter=list,json", "--retries=1"], 1200,
                            env={"E2E_BASE_URL": url, "BASE_URL": url, "PLAYWRIGHT_JSON_OUTPUT_NAME": str(results),
                                 "CI": "true", "ONECOMMAND_LIVE": "1"}, cwd=project)
    summary = ""
    if results.exists():
        try:
            stats = json.loads(results.read_text()).get("stats", {})
            summary = f"{stats.get('expected', 0)} passed, {stats.get('unexpected', 0)} failed, {stats.get('flaky', 0)} flaky"
        except (ValueError, AttributeError):
            pass
    if rc == 0:
        return report.record("live-e2e", "pass", summary or f"{tag} tests passed", phase)
    return report.record("live-e2e", "fail", (summary + "\n" if summary else "") + tail(output), phase)


def perf_check(url: str, report: Report, runner: Runner, project: Path, phase: str) -> None:
    script = HOOKS / "perf-gate.py"
    if not script.exists():
        return
    rc, output = runner.run(f"perf-{phase}", [sys.executable, str(script), "run", "--base-url", url,
                                              "--project-dir", str(project)], 900)
    report.record("perf", "pass" if rc == 0 else "warn",
                  "perf-gate passed" if rc == 0 else f"perf-gate exit {rc} (not a ship blocker): {tail(output, 5)}", phase)


# ─── providers ────────────────────────────────────────────────────────────────

def which(*names: str) -> str | None:
    for n in names:
        found = shutil.which(n)
        if found:
            return found
    return None


class Provider:
    name = ""

    def __init__(self, project: Path, cfg: dict[str, Any], runner: Runner):
        self.project, self.cfg, self.runner = project, cfg, runner

    def problems(self) -> list[str]:
        raise NotImplementedError

    def warnings(self) -> list[str]:
        return []

    def plan(self) -> list[str]:
        raise NotImplementedError

    def current(self) -> str | None:
        """The release that is live now (before the deploy), or None for a first deploy."""
        raise NotImplementedError

    def deploy(self) -> tuple[bool, str | None, str | None, str]:
        """→ (ok, url, new release ref, detail)."""
        raise NotImplementedError

    def rollback(self, ref: str) -> tuple[bool, str]:
        raise NotImplementedError

    def default_url(self) -> str | None:
        return None


class Vercel(Provider):
    name = "vercel"
    API = os.environ.get("VERCEL_API_URL", "https://api.vercel.com")

    def cli(self) -> list[str]:
        exe = which("vercel")
        return [exe] if exe else ["npx", "--yes", "vercel@latest"]

    def token(self) -> str:
        return os.environ.get("VERCEL_TOKEN", "")

    def link(self) -> dict[str, str]:
        data: dict[str, str] = {}
        f = self.project / ".vercel" / "project.json"
        if f.exists():
            try:
                data = json.loads(f.read_text())
            except ValueError:
                data = {}
        return {"projectId": os.environ.get("VERCEL_PROJECT_ID") or data.get("projectId", ""),
                "orgId": os.environ.get("VERCEL_ORG_ID") or data.get("orgId", "")}

    def problems(self) -> list[str]:
        out = []
        if not self.token():
            out.append("VERCEL_TOKEN is not set (vercel.com → Account Settings → Tokens)")
        if not which("vercel", "npx"):
            out.append("neither the vercel CLI nor npx is installed (npm i -g vercel)")
        return out

    def warnings(self) -> list[str]:
        if not self.link()["projectId"]:
            return ["no .vercel/project.json or VERCEL_PROJECT_ID — the previous production deployment cannot be "
                    "looked up, so a failed deploy cannot be rolled back (run `vercel link` once)"]
        return []

    def _flags(self) -> list[str]:
        flags = ["--token", self.token()]
        org = self.link()["orgId"]
        if org.startswith("team_"):
            flags += ["--scope", org]
        return flags

    def plan(self) -> list[str]:
        return [" ".join(self.cli() + ["deploy", "--prod", "--yes", "--token", "***"]),
                f"GET {self.API}/v6/deployments?projectId=…&target=production&state=READY (previous release)",
                " ".join(self.cli() + ["rollback", "<previous deployment id>", "--token", "***"]) + "  (on failure)"]

    def current(self) -> str | None:
        link = self.link()
        if not link["projectId"]:
            return None
        query = {"projectId": link["projectId"], "target": "production", "state": "READY", "limit": "1"}
        if link["orgId"].startswith("team_"):
            query["teamId"] = link["orgId"]
        req = urllib.request.Request(f"{self.API}/v6/deployments?{urllib.parse.urlencode(query)}",
                                     headers={"Authorization": f"Bearer {self.token()}", "User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as resp:
            deployments = json.loads(resp.read()).get("deployments") or []
        return deployments[0].get("uid") if deployments else None

    def deploy(self) -> tuple[bool, str | None, str | None, str]:
        rc, output = self.runner.run("deploy", self.cli() + ["deploy", "--prod", "--yes"] + self._flags(), 1800)
        urls = re.findall(r"https://[\w.-]+\.vercel\.app", output)
        if rc != 0:
            return False, None, None, tail(output)
        return True, urls[-1] if urls else None, urls[-1] if urls else None, urls[-1] if urls else "deployed"

    def rollback(self, ref: str) -> tuple[bool, str]:
        rc, output = self.runner.run("rollback", self.cli() + ["rollback", ref, "--timeout", "5m"] + self._flags(), 600)
        note = (" — Vercel turns off automatic production assignment after a rollback; after the fix, "
                "`vercel promote <deployment>` or the next /oc-ship re-enables it")
        return rc == 0, (f"restored {ref}" + note) if rc == 0 else tail(output)


class Fly(Provider):
    name = "fly"

    def cli(self) -> str | None:
        return which("flyctl", "fly")

    def app(self) -> str:
        if self.cfg.get("fly", {}).get("app"):
            return str(self.cfg["fly"]["app"])
        toml = self.project / "fly.toml"
        if toml.exists():
            m = re.search(r"""^\s*app\s*=\s*["']([^"']+)["']""", toml.read_text(), re.M)
            if m:
                return m.group(1)
        return ""

    def problems(self) -> list[str]:
        out = []
        if not self.cli():
            out.append("flyctl is not installed (curl -L https://fly.io/install.sh | sh)")
        if not os.environ.get("FLY_API_TOKEN"):
            out.append("FLY_API_TOKEN is not set (fly tokens create deploy)")
        if not self.app():
            out.append("no Fly app: set ship.fly.app or app = \"…\" in fly.toml (fly launch --no-deploy)")
        if not (self.project / "fly.toml").exists():
            out.append("fly.toml missing (fly launch --no-deploy writes it)")
        return out

    def plan(self) -> list[str]:
        app = self.app() or "<app>"
        return [f"fly releases --app {app} --json (previous image)",
                f"fly deploy --app {app} --remote-only --yes",
                f"fly deploy --app {app} --image <previous image> --yes  (on failure)"]

    def default_url(self) -> str | None:
        return f"https://{self.app()}.fly.dev" if self.app() else None

    def current(self) -> str | None:
        rc, output = self.runner.run("releases", [self.cli() or "flyctl", "releases", "--app", self.app(), "--json"], 120)
        if rc != 0:
            raise ShipError(f"fly releases failed: {tail(output, 5)}")
        start = output.find("[")
        try:
            releases = json.loads(output[start:output.rfind("]") + 1]) if start >= 0 else []
        except ValueError:
            return None
        for rel in releases:
            ref = rel.get("ImageRef") or rel.get("image_ref")
            status = str(rel.get("Status") or rel.get("status") or "").lower()
            if ref and status in ("", "complete", "succeeded", "successful"):
                return ref
        return None

    def deploy(self) -> tuple[bool, str | None, str | None, str]:
        rc, output = self.runner.run("deploy", [self.cli() or "flyctl", "deploy", "--app", self.app(), "--remote-only",
                                                "--yes"], 1800)
        if rc != 0:
            return False, None, None, tail(output)
        try:
            ref = self.current()
        except ShipError:
            ref = None
        return True, self.default_url(), ref, ref or "deployed"

    def rollback(self, ref: str) -> tuple[bool, str]:
        rc, output = self.runner.run("rollback", [self.cli() or "flyctl", "deploy", "--app", self.app(), "--image", ref,
                                                  "--yes"], 1200)
        return rc == 0, (f"redeployed {ref} (secrets and database migrations are not reverted)" if rc == 0
                         else tail(output))


class Hetzner(Provider):
    """Any SSH host with Docker Compose — the Hetzner Cloud default, works for every VPS."""

    name = "hetzner"
    EXCLUDES = (".git", "node_modules", ".onecommand", ".next/cache", ".env", ".env.*", "test-results",
                "playwright-report", ".vercel", "__pycache__", ".venv")

    def conf(self) -> dict[str, Any]:
        c = dict(self.cfg.get("hetzner") or {})
        slug = re.sub(r"[^a-z0-9-]+", "-", str(self.cfg.get("_project_name") or self.project.name).lower()).strip("-")
        c.setdefault("user", "root")
        c.setdefault("port", 22)
        c.setdefault("path", f"/opt/{slug or 'app'}")
        c.setdefault("compose_file", "docker-compose.yml")
        c.setdefault("keep", 5)
        c.setdefault("compose_project", slug or "app")
        c["host"] = c.get("host") or os.environ.get("HETZNER_HOST", "")
        return c

    def ssh(self) -> list[str]:
        c = self.conf()
        cmd = [which("ssh") or "ssh", "-p", str(c["port"]), "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
               "-o", "ConnectTimeout=20"]
        key = os.environ.get("HETZNER_SSH_KEY")
        if key:
            cmd += ["-i", key]
        return cmd + [f"{c['user']}@{c['host']}"]

    def remote(self, step: str, script: str, timeout: int = 900) -> tuple[int, str]:
        return self.runner.run(step, self.ssh() + ["bash", "-s"], timeout,
                               stdin=("set -euo pipefail\n" + script).encode())

    def problems(self) -> list[str]:
        c, out = self.conf(), []
        if not c["host"]:
            out.append("no server: set ship.hetzner.host (or HETZNER_HOST)")
        for tool in ("ssh", "tar"):
            if not which(tool):
                out.append(f"{tool} is not installed")
        if not (self.project / c["compose_file"]).exists():
            out.append(f"{c['compose_file']} missing — the hetzner target runs the app with Docker Compose "
                       "(automation-installer writes it, incl. a Caddy/Traefik service for HTTPS)")
        return out

    def plan(self) -> list[str]:
        c = self.conf()
        return [f"tar (without .env, node_modules, .git) | ssh {c['user']}@{c['host']} → {c['path']}/releases/<id>",
                f"ln -s {c['path']}/shared/.env → release; docker compose -p {c['compose_project']} up -d --build",
                f"ln -sfn releases/<id> {c['path']}/current; keep {c['keep']} releases",
                f"on failure: docker compose up in {c['path']}/releases/<previous>, current → previous"]

    def preflight_remote(self) -> list[str]:
        c = self.conf()
        rc, output = self.remote("remote-preflight", f"""
command -v docker >/dev/null || {{ echo 'MISSING docker'; exit 3; }}
docker compose version >/dev/null 2>&1 || {{ echo 'MISSING docker-compose-plugin'; exit 3; }}
mkdir -p {shlex.quote(c['path'])}/releases {shlex.quote(c['path'])}/shared
test -f {shlex.quote(c['path'])}/shared/.env || {{ echo 'MISSING shared/.env'; exit 4; }}
echo READY
""", 120)
        if rc == 0:
            return []
        if "MISSING shared/.env" in output:
            return [f"{c['path']}/shared/.env missing on the server — copy the production environment there once "
                    f"(scp .env.production {c['user']}@{c['host']}:{c['path']}/shared/.env); it never leaves the server"]
        if "MISSING docker" in output:
            return ["Docker (with the compose plugin) is not installed on the server: curl -fsSL https://get.docker.com | sh"]
        return [f"SSH to {c['user']}@{c['host']}:{c['port']} failed: {tail(output, 5)}"]

    def current(self) -> str | None:
        c = self.conf()
        rc, output = self.remote("current", f"readlink {shlex.quote(c['path'])}/current || true", 60)
        ref = output.strip().splitlines()[0].strip() if rc == 0 and output.strip() else ""
        return Path(ref).name or None

    def _activate(self, release: str) -> str:
        c = self.conf()
        base, rel = shlex.quote(c["path"]), shlex.quote(release)
        return f"""
cd {base}/releases/{rel}
ln -sfn {base}/shared/.env .env
docker compose -f {shlex.quote(c['compose_file'])} -p {shlex.quote(c['compose_project'])} up -d --build --remove-orphans
ln -sfn {base}/releases/{rel} {base}/current.tmp && mv -Tf {base}/current.tmp {base}/current
"""

    def deploy(self) -> tuple[bool, str | None, str | None, str]:
        c = self.conf()
        release = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        excludes = [f"--exclude=./{e}" for e in self.EXCLUDES] + [f"--exclude={e}" for e in self.EXCLUDES]
        archive = subprocess.run(["tar", "-czf", "-", *excludes, "."], cwd=self.project, capture_output=True, timeout=600)
        if archive.returncode != 0:
            return False, None, None, archive.stderr.decode("utf-8", "replace")[-2000:]
        base = shlex.quote(c["path"])
        rc, output = self.runner.run("upload", self.ssh() + [f"mkdir -p {base}/releases/{release} && "
                                                             f"tar -xzf - -C {base}/releases/{release}"], 900,
                                     stdin=archive.stdout)
        if rc != 0:
            return False, None, None, tail(output)
        keep = max(int(c["keep"]), 2)
        rc, output = self.remote("deploy", self._activate(release) + f"""
cd {base}/releases && ls -1 | sort | head -n -{keep} | while read -r old; do
  [ "$old" = "{release}" ] || rm -rf -- "$old"
done
""", 1800)
        if rc != 0:
            return False, None, release, tail(output)
        return True, None, release, f"release {release}"

    def rollback(self, ref: str) -> tuple[bool, str]:
        rc, output = self.remote("rollback", self._activate(ref), 1200)
        return rc == 0, f"current → releases/{ref}" if rc == 0 else tail(output)


class Coolify(Provider):
    name = "coolify"
    DONE = {"finished", "success", "failed", "error", "cancelled", "cancelled-by-user", "canceled"}

    def base(self) -> str:
        return os.environ.get("COOLIFY_URL", "").rstrip("/")

    def uuid(self) -> str:
        return str((self.cfg.get("coolify") or {}).get("app_uuid") or os.environ.get("COOLIFY_APP_UUID", ""))

    def problems(self) -> list[str]:
        out = []
        if not self.base():
            out.append("COOLIFY_URL is not set (e.g. https://coolify.example.de)")
        if not os.environ.get("COOLIFY_TOKEN"):
            out.append("COOLIFY_TOKEN is not set (Coolify → Keys & Tokens → API tokens, permission deploy)")
        if not self.uuid():
            out.append("no Coolify application: set ship.coolify.app_uuid (or COOLIFY_APP_UUID)")
        return out

    def plan(self) -> list[str]:
        return [f"GET {self.base() or '$COOLIFY_URL'}/api/v1/applications/{self.uuid() or '<uuid>'}/rollback-images",
                f"POST /api/v1/deploy?uuid={self.uuid() or '<uuid>'} → poll /api/v1/deployments/<id>",
                "on failure: POST /api/v1/applications/<uuid>/rollback {commit: <previous>}"]

    def api(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        req = urllib.request.Request(f"{self.base()}/api/v1{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {os.environ.get('COOLIFY_TOKEN', '')}",
                                              "Accept": "application/json", "Content-Type": "application/json",
                                              "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw)
            except ValueError:
                return exc.code, {"message": raw.decode("utf-8", "replace")[:500]}

    def current(self) -> str | None:
        code, data = self.api("GET", f"/applications/{self.uuid()}/rollback-images")
        if code == 200 and isinstance(data, dict) and data.get("current"):
            return str(data["current"])
        code, data = self.api("GET", f"/deployments/applications/{self.uuid()}?take=20")
        if code == 401:
            raise ShipError("Coolify rejected COOLIFY_TOKEN (401)")
        for dep in (data.get("deployments") if isinstance(data, dict) else None) or []:
            if str(dep.get("status")).lower() in ("finished", "success") and not dep.get("pull_request_id"):
                return dep.get("commit") or dep.get("docker_registry_image_tag")
        return None

    def wait(self, deployment: str, step: str) -> tuple[bool, str]:
        deadline = time.monotonic() + float(os.environ.get("ONECOMMAND_SHIP_DEPLOY_TIMEOUT", "1800"))
        interval = float(os.environ.get("ONECOMMAND_SHIP_POLL", "5"))
        status = "queued"
        while time.monotonic() < deadline:
            code, data = self.api("GET", f"/deployments/{deployment}")
            if code == 200 and isinstance(data, dict):
                status = str(data.get("status", "")).lower()
                if status in self.DONE:
                    (self.runner.out / f"{step}.log").write_text(str(data.get("logs", ""))[-20000:], encoding="utf-8")
                    return status in ("finished", "success"), status
            time.sleep(interval)
        return False, f"still {status} after the deploy timeout"

    def deploy(self) -> tuple[bool, str | None, str | None, str]:
        log(f"▶ deploy: POST {self.base()}/api/v1/deploy?uuid={self.uuid()}")
        code, data = self.api("POST", f"/deploy?uuid={urllib.parse.quote(self.uuid())}&force=false")
        if code == 405:  # Coolify < 4.2 only knows GET
            code, data = self.api("GET", f"/deploy?uuid={urllib.parse.quote(self.uuid())}&force=false")
        deployments = (data.get("deployments") if isinstance(data, dict) else None) or []
        if code != 200 or not deployments:
            return False, None, None, f"Coolify deploy request failed ({code}): {json.dumps(data)[:400]}"
        dep = deployments[0].get("deployment_uuid")
        ok, status = self.wait(dep, "deploy")
        url = None
        c2, app = self.api("GET", f"/applications/{self.uuid()}")
        if c2 == 200 and isinstance(app, dict) and app.get("fqdn"):
            url = str(app["fqdn"]).split(",")[0].strip()
        ref = None
        if ok:
            try:
                ref = self.current()
            except ShipError:
                ref = None
        return ok, url, ref, f"deployment {dep}: {status}"

    def rollback(self, ref: str) -> tuple[bool, str]:
        log(f"▶ rollback: POST {self.base()}/api/v1/applications/{self.uuid()}/rollback ({ref})")
        code, data = self.api("POST", f"/applications/{self.uuid()}/rollback", {"commit": ref})
        if code in (404, 405):  # older Coolify without the rollback endpoint
            code, data = self.api("POST", f"/deploy?uuid={urllib.parse.quote(self.uuid())}&docker_tag="
                                          f"{urllib.parse.quote(ref)}")
            dep = ((data.get("deployments") or [{}])[0].get("deployment_uuid") if isinstance(data, dict) else None)
        else:
            dep = data.get("deployment_uuid") if isinstance(data, dict) else None
        if code != 200 or not dep:
            return False, f"Coolify rollback request failed ({code}): {json.dumps(data)[:400]}"
        ok, status = self.wait(dep, "rollback")
        return ok, f"rollback deployment {dep}: {status}"


PROVIDERS: dict[str, type[Provider]] = {"vercel": Vercel, "fly": Fly, "hetzner": Hetzner, "coolify": Coolify}


# ─── orchestration ────────────────────────────────────────────────────────────

def load_spec(project: Path) -> dict[str, Any]:
    f = project / SPEC_FILE
    if not f.exists():
        return {}
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ShipError(f"{SPEC_FILE} is not valid JSON: {exc}") from exc


def ship_config(spec: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    cfg = dict(spec.get("ship") or {})
    cfg["_project_name"] = spec.get("project_name")
    target = getattr(args, "target", None) or cfg.get("target") or spec.get("deploy_target")
    if not target:
        raise ShipError(f"no deploy target: pass --target {{{','.join(TARGETS)}}} or set ship.target in {SPEC_FILE}")
    target = str(target).lower()
    if target not in TARGETS:
        raise ShipError(f"unknown target '{target}' — supported: {', '.join(TARGETS)}")
    cfg["target"] = target
    if getattr(args, "url", None):
        cfg["url"] = args.url
    if cfg.get("url"):
        parts = urllib.parse.urlsplit(cfg["url"])
        if parts.scheme not in ("https", "http") or not parts.hostname:
            raise ShipError(f"ship.url must be an absolute https:// URL, got {cfg['url']!r}")
    return cfg


def secrets() -> list[str]:
    return [os.environ.get(k, "") for k in ("VERCEL_TOKEN", "FLY_API_TOKEN", "COOLIFY_TOKEN", "MONITORING_PROBE_TOKEN")]


def gate_problem(project: Path) -> str | None:
    f = project / ".onecommand" / "gate" / "result.json"
    if not f.exists():
        return "no quality-gate result — run hooks/quality-gate.sh --stage all first (or --skip-gate)"
    try:
        gate = json.loads(f.read_text())
    except ValueError:
        return f"{f} is not valid JSON"
    if not gate.get("passed"):
        return f"the last quality gate failed ({', '.join(gate.get('failed_steps') or []) or 'see errors.txt'})"
    if gate.get("stage") not in ("all", "ml"):  # ml-gate.py runs every step in one stage
        return (f"the last gate ran only stage '{gate.get('stage')}' — run hooks/quality-gate.sh --stage all "
                "before shipping")
    return None


def wait_until_up(url: str, cafile: str | None, seconds: float) -> tuple[bool, str]:
    deadline = time.monotonic() + seconds
    last = ""
    while True:
        try:
            resp = fetch(url, cafile=cafile, timeout=15)
            if resp.status < 500:
                return True, f"{resp.status}"
            last = f"HTTP {resp.status}"
        except (OSError, ValueError, http.client.HTTPException) as exc:
            last = f"{exc.__class__.__name__}: {exc}"
        if time.monotonic() >= deadline:
            return False, last
        time.sleep(min(5.0, max(0.5, seconds / 20)))


def write_result(project: Path, out: Path, result: dict[str, Any], report: Report) -> None:
    result["steps"] = report.steps
    result["finished_at"] = now()
    (out / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "errors.txt").write_text("\n".join(report.errors), encoding="utf-8")
    with open(out / "history.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({k: result.get(k) for k in ("finished_at", "target", "url", "status", "previous_ref",
                                                         "deployed_ref", "rollback")}, ensure_ascii=False) + "\n")
    labels = {"live": "✅ LIVE", "rolled_back": "↩️ ROLLED BACK", "failed": "❌ FAILED — NOT RESTORED",
              "checked": "✅ CHECKS PASSED", "check_failed": "❌ CHECKS FAILED",
              "rollback_unverified": "❌ ROLLBACK NOT VERIFIED"}
    lines = [f"# Ship report — {labels.get(result['status'], result['status'])}", "",
             f"- Target: {result.get('target') or '–'}", f"- URL: {result.get('url') or '–'}",
             f"- Previous release: {result.get('previous_ref') or '– (first deploy)'}",
             f"- Deployed release: {result.get('deployed_ref') or '–'}",
             f"- Time: {result['started_at']} → {result['finished_at']}", ""]
    if result.get("rollback"):
        rb = result["rollback"]
        lines += [f"**Rollback:** {'restored' if rb.get('ok') else 'FAILED'} — {rb.get('detail', '')}", ""]
    for phase in ("deploy", "rollback"):
        steps = [s for s in report.steps if s["phase"] == phase]
        if not steps:
            continue
        lines += [f"## {'Live checks' if phase == 'deploy' else 'After rollback'}", "", "| Check | Result | Detail |",
                  "|---|---|---|"]
        for s in steps:
            detail = s["detail"].replace("\n", " ").replace("|", "\\|")[:220]
            lines.append(f"| {s['step']} | {Report.MARKS[s['status']]} {s['status']} | {detail} |")
        lines.append("")
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")


def cmd_plan(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    out = Path(args.out).resolve() if args.out else project / ".onecommand" / "ship"
    spec = load_spec(project)
    cfg = ship_config(spec, args)
    out.mkdir(parents=True, exist_ok=True)
    provider = PROVIDERS[cfg["target"]](project, cfg, Runner(project, out, secrets(), args.verbose))
    problems = provider.problems()
    gp = None if args.skip_gate else gate_problem(project)
    url = cfg.get("url") or provider.default_url()
    print(f"Target:  {cfg['target']}\nProject: {project}\nURL:     {url or '(from the deploy output)'}")
    print("Steps:")
    for line in provider.plan():
        print(f"  · {line}")
    print("  · live checks: tls, http-redirect, headers, mixed-content, impressum, datenschutz"
          + (", pages" if cfg.get("pages") else "") + (", health" if cfg.get("health_path") else "")
          + ", live-e2e (@live tests)")
    for w in provider.warnings():
        print(f"⚠ {w}")
    if not url and cfg["target"] == "hetzner":
        problems.append("ship.url is required for the hetzner target (the server's public https:// address)")
    if gp:
        problems.append(gp)
    if problems:
        print("Missing before /oc-ship can deploy:")
        for p in problems:
            print(f"  ✗ {p}")
        return EXIT_USAGE
    print("Ready to ship.")
    return 0


def run_checks(url: str, cfg: dict[str, Any], report: Report, phase: str, args: argparse.Namespace,
               project: Path | None, runner: Runner | None) -> bool:
    return live_checks(url, cfg, report, phase, cafile=args.cafile, project=project,
                       run_browser=not args.no_browser, runner=runner)


def cmd_deploy(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    out = Path(args.out).resolve() if args.out else project / ".onecommand" / "ship"
    spec = load_spec(project)
    cfg = ship_config(spec, args)
    report = Report(out, args.verbose)
    runner = Runner(project, out, secrets(), args.verbose)
    provider = PROVIDERS[cfg["target"]](project, cfg, runner)
    result: dict[str, Any] = {"version": 1, "target": cfg["target"], "project_dir": str(project), "started_at": now(),
                              "url": cfg.get("url") or provider.default_url(), "previous_ref": None,
                              "deployed_ref": None, "rollback": None, "status": "failed", "passed": False}
    log(f"Ship {project.name} → {cfg['target']}")

    problems = provider.problems()
    if cfg["target"] == "hetzner" and not result["url"]:
        problems.append("ship.url is required for the hetzner target (the server's public https:// address)")
    if args.skip_gate:
        report.record("gate", "warn", "--skip-gate: shipping without a passed quality gate", "preflight")
    else:
        gp = gate_problem(project)
        if gp:
            problems.append(gp)
    if not problems and isinstance(provider, Hetzner):
        problems += provider.preflight_remote()
    for w in provider.warnings():
        report.record("preflight", "warn", w, "preflight")
    if problems:
        for p in problems:
            report.record("preflight", "fail", p, "preflight")
        result["status"] = "preflight_failed"
        write_result(project, out, result, report)
        log(f"❌ nothing deployed — fix the preflight problems ({out / 'errors.txt'})")
        return EXIT_USAGE
    try:
        result["previous_ref"] = provider.current()
    except (ShipError, OSError, urllib.error.URLError, ValueError) as exc:
        report.record("previous-release", "warn", f"could not determine the live release: {exc} — no rollback possible",
                      "preflight")
    report.record("previous-release", "pass" if result["previous_ref"] else "warn",
                  result["previous_ref"] or "none — first deploy, a failure cannot be rolled back", "preflight")

    ok, deploy_url, ref, detail = provider.deploy()
    result["deployed_ref"] = ref
    result["url"] = cfg.get("url") or deploy_url or result["url"]
    report.record("deploy", "pass" if ok else "fail", detail, "deploy")
    checks_ok = False
    if ok and not result["url"]:
        report.record("url", "fail", "no URL to test — set ship.url", "deploy")
    elif ok:
        up, why = wait_until_up(result["url"], args.cafile, args.wait)
        report.record("reachable", "pass" if up else "fail", f"{result['url']} → {why}", "deploy")
        if up:
            checks_ok = run_checks(result["url"], cfg, report, "deploy", args, project, runner)
            if checks_ok and not args.no_browser:
                perf_check(result["url"], report, runner, project, "deploy")

    if ok and checks_ok:
        result.update(status="live", passed=True)
        write_result(project, out, result, report)
        log(f"✅ LIVE — {result['url']} passed every live check ({out / 'report.md'})")
        return EXIT_LIVE

    failed = report.failed("deploy")
    log(f"❌ failed: {', '.join(failed)}")
    if args.no_rollback or not result["previous_ref"]:
        why = "--no-rollback" if args.no_rollback else "no previous release (first deploy)"
        result["rollback"] = {"ok": False, "detail": f"not attempted: {why}"}
        write_result(project, out, result, report)
        log(f"❌ FAILED and NOT restored ({why}) — {out / 'report.md'}")
        return EXIT_NOT_RESTORED
    rb_ok, rb_detail = provider.rollback(result["previous_ref"])
    result["rollback"] = {"ok": rb_ok, "detail": rb_detail, "to": result["previous_ref"]}
    report.record("rollback", "pass" if rb_ok else "fail", rb_detail, "rollback")
    verified = False
    if rb_ok and result["url"]:
        up, why = wait_until_up(result["url"], args.cafile, args.wait)
        report.record("reachable", "pass" if up else "fail", f"{result['url']} → {why}", "rollback")
        if up:
            # the previous release is checked without browser tests: it may predate today's @live suite
            verified = live_checks(result["url"], cfg, report, "rollback", cafile=args.cafile, project=None,
                                   run_browser=False, runner=None)
    result["rollback"]["verified"] = verified
    if rb_ok and verified:
        result["status"] = "rolled_back"
        write_result(project, out, result, report)
        log(f"↩️  ROLLED BACK to {result['previous_ref']} — the new release failed {', '.join(failed)} "
            f"({out / 'report.md'})")
        return EXIT_ROLLED_BACK
    result["status"] = "rollback_unverified" if rb_ok else "failed"
    write_result(project, out, result, report)
    if rb_ok:
        log(f"❌ the platform accepted the rollback to {result['previous_ref']}, but the restored release failed "
            f"{', '.join(report.failed('rollback'))} — check the site by hand ({out / 'report.md'})")
    else:
        log(f"❌ FAILED and the rollback failed too — restore by hand: {rb_detail}")
    return EXIT_NOT_RESTORED


def cmd_check(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    # own directory: a check must never overwrite the deploy result that `rollback` reads
    out = Path(args.out).resolve() if args.out else project / ".onecommand" / "ship" / "check"
    spec = load_spec(project) if (project / SPEC_FILE).exists() else {}
    cfg = dict(spec.get("ship") or {})
    url = args.url or cfg.get("url")
    if not url:
        raise ShipError("no URL: pass --url https://… or set ship.url in the spec")
    report = Report(out, args.verbose)
    runner = Runner(project, out, secrets(), args.verbose)
    result: dict[str, Any] = {"version": 1, "target": cfg.get("target"), "project_dir": str(project),
                              "started_at": now(), "url": url, "previous_ref": None, "deployed_ref": None,
                              "rollback": None}
    log(f"Live checks for {url}")
    ok = run_checks(url, cfg, report, "deploy", args, project if (project / SPEC_FILE).exists() else None, runner)
    result.update(status="checked" if ok else "check_failed", passed=ok)
    write_result(project, out, result, report)
    log(("✅ every live check passed" if ok else "❌ live checks failed") + f" — {out / 'report.md'}")
    return 0 if ok else 1


def cmd_rollback(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    out = Path(args.out).resolve() if args.out else project / ".onecommand" / "ship"
    spec = load_spec(project)
    last: dict[str, Any] = {}
    if (out / "result.json").exists():
        last = json.loads((out / "result.json").read_text())
    if not args.target and last.get("target"):
        args.target = last["target"]
    cfg = ship_config(spec, args)
    ref = args.to or last.get("previous_ref")
    if not ref:
        raise ShipError("no release to restore: the last ship had no previous release — pass --to <ref>")
    report = Report(out, args.verbose)
    provider = PROVIDERS[cfg["target"]](project, cfg, Runner(project, out, secrets(), args.verbose))
    problems = provider.problems()
    if problems:
        raise ShipError("; ".join(problems))
    ok, detail = provider.rollback(ref)
    report.record("rollback", "pass" if ok else "fail", detail, "rollback")
    result = {"version": 1, "target": cfg["target"], "project_dir": str(project), "started_at": now(),
              "url": cfg.get("url") or last.get("url"), "previous_ref": last.get("deployed_ref"), "deployed_ref": ref,
              "rollback": {"ok": ok, "detail": detail, "to": ref}, "status": "rolled_back" if ok else "failed",
              "passed": False}
    write_result(project, out, result, report)
    return 0 if ok else 1


def cmd_status(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    out = Path(args.out).resolve() if args.out else project / ".onecommand" / "ship"
    f = out / "result.json"
    if not f.exists():
        print("No ship yet — run /oc-ship.")
        return 3
    data = json.loads(f.read_text())
    print(f"{data.get('status')} · {data.get('target')} · {data.get('url')} · {data.get('finished_at')}")
    for s in data.get("steps", []):
        if s["status"] in ("fail", "warn"):
            print(f"  {Report.MARKS[s['status']]} [{s['phase']}] {s['step']}: {s['detail'].splitlines()[0][:160]}")
    return 0 if data.get("passed") else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--project-dir", default=".")
        p.add_argument("--out", help="output directory (default <project>/.onecommand/ship)")
        p.add_argument("--verbose", "-v", action="store_true")

    p = sub.add_parser("plan", help="preflight only, deploy nothing")
    common(p)
    p.add_argument("--target", choices=TARGETS)
    p.add_argument("--url")
    p.add_argument("--skip-gate", action="store_true")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("deploy", help="deploy, test live, roll back on failure")
    common(p)
    p.add_argument("--target", choices=TARGETS)
    p.add_argument("--url", help="public URL to test (overrides ship.url)")
    p.add_argument("--skip-gate", action="store_true", help="ship without a passed quality gate (recorded as warning)")
    p.add_argument("--no-rollback", action="store_true", help="leave a failed release live (for debugging)")
    p.add_argument("--no-browser", action="store_true", help="skip @live Playwright tests and perf-gate")
    p.add_argument("--wait", type=float, default=180, help="seconds to wait for the URL to answer (default 180)")
    p.add_argument("--cafile", help="extra CA bundle (staging with an internal CA)")
    p.set_defaults(func=cmd_deploy)

    p = sub.add_parser("check", help="live checks against a URL, no deploy")
    common(p)
    p.add_argument("--url")
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--cafile")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("rollback", help="restore the release that was live before the last ship")
    common(p)
    p.add_argument("--target", choices=TARGETS)
    p.add_argument("--url")
    p.add_argument("--to", help="release ref (Vercel deployment id, Fly image, Hetzner release dir, Coolify tag)")
    p.set_defaults(func=cmd_rollback)

    p = sub.add_parser("status", help="print the last ship result")
    common(p)
    p.set_defaults(func=cmd_status)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ShipError as exc:
        log(f"✗ {exc}")
        return EXIT_USAGE
    except KeyboardInterrupt:
        log("interrupted")
        return 130


if __name__ == "__main__":
    sys.exit(main())
