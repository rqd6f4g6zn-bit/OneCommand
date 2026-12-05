"""hooks/monitoring-check.py — spec validation, static wiring checks and the probe against a running app.

The probe app speaks the Sentry envelope protocol with plain Node (no SDK download in tests); a manual
run against @sentry/node 10.78 confirmed the same flow, including the chunked request body.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from conftest import py, write_json

SPEC = {"project_name": "App", "app_type": "web-app", "build_targets": ["web"], "pages": ["/"],
        "monitoring": {"provider": "glitchtip", "health_path": "/api/health", "uptime": ["/", "/api/health"]}}

INIT = """import * as Sentry from "@sentry/nextjs";
import { scrubEvent } from "@/lib/monitoring";

Sentry.init({
  dsn: process.env.SENTRY_DSN,
  release: process.env.SENTRY_RELEASE,
  sendDefaultPii: false,
  beforeSend: scrubEvent,
});
"""
CLIENT = INIT.replace("SENTRY_DSN", "NEXT_PUBLIC_SENTRY_DSN").replace("sendDefaultPii: false,", "sendDefaultPii: false,\n  tunnel: \"/monitoring\",")
HEALTH = """import * as Sentry from "@sentry/nextjs";
export async function GET(req: Request) {
  if (req.headers.get("x-monitoring-probe") === process.env.MONITORING_PROBE_TOKEN) {
    Sentry.captureException(new Error("OneCommand monitoring probe"));
    await Sentry.flush(2000);
  }
  return Response.json({ status: "ok" });
}
"""
COMPOSE = """services:
  web:
    image: glitchtip/glitchtip
    environment:
      SECRET_KEY: ${SECRET_KEY}
      GLITCHTIP_DOMAIN: ${GLITCHTIP_DOMAIN}
      EMAIL_URL: ${EMAIL_URL}
"""


def project(tmp_path: Path, **files: str | None) -> Path:
    p = tmp_path / "app"
    base = {
        "package.json": json.dumps({"name": "app", "scripts": {"start": "node server.js"},
                                    "dependencies": {"@sentry/nextjs": "^10.0.0"}}),
        ".onecommand-spec.json": json.dumps(SPEC),
        "sentry.server.config.ts": INIT,
        "instrumentation-client.ts": CLIENT,
        "app/api/health/route.ts": HEALTH,
        ".env.example": "SENTRY_DSN=\nNEXT_PUBLIC_SENTRY_DSN=\nMONITORING_PROBE_TOKEN=\n",
        "deploy/monitoring/docker-compose.yml": COMPOSE,
        "deploy/monitoring/README.md": "Uptime checks: https://app.example.de/ and https://app.example.de/api/health\n",
    }
    base.update(files)
    for name, content in base.items():
        if content is None:
            continue
        path = p / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return p


def static(p: Path):
    return py("monitoring-check.py", "static", "--project-dir", str(p))


# ─── validate ─────────────────────────────────────────────────────────────────

def test_valid_spec(tmp_path):
    spec = write_json(tmp_path / "s.json", SPEC)
    assert py("monitoring-check.py", "validate", "--spec", str(spec)).returncode == 0


@pytest.mark.parametrize("monitoring,message", [
    ({"provider": "datadog"}, "monitoring.provider must be one of glitchtip, sentry"),
    ({"uptime": "/"}, "monitoring.uptime must be a list of paths"),
    ({"health_path": "health"}, "health_path must be a path"),
    ({"dsn_env": "sentry-dsn"}, "dsn_env must be an environment variable name"),
    ({"alert_email": "nobody"}, "alert_email must be an e-mail address"),
    ({"pager": True}, "unknown key(s) pager"),
    ("yes", "monitoring must be an object"),
])
def test_invalid_specs(tmp_path, monitoring, message):
    spec = write_json(tmp_path / "s.json", {**SPEC, "monitoring": monitoring})
    r = py("monitoring-check.py", "validate", "--spec", str(spec))
    assert r.returncode == 1 and message in r.stdout, r.stdout


def test_wordpress_is_monitored_by_its_host(tmp_path):
    spec = write_json(tmp_path / "s.json", {**SPEC, "wordpress": {"theme": "x"}})
    assert "monitored by its host" in py("monitoring-check.py", "validate", "--spec", str(spec)).stdout


def test_not_applicable_without_section(tmp_path):
    spec = write_json(tmp_path / "s.json", {k: v for k, v in SPEC.items() if k != "monitoring"})
    assert py("monitoring-check.py", "validate", "--spec", str(spec)).returncode == 3
    p = project(tmp_path, **{".onecommand-spec.json": json.dumps({k: v for k, v in SPEC.items() if k != "monitoring"})})
    assert static(p).returncode == 3


# ─── static ───────────────────────────────────────────────────────────────────

def test_complete_wiring_passes(tmp_path):
    r = static(project(tmp_path))
    assert r.returncode == 0, r.stdout
    assert "⚠" not in r.stdout


@pytest.mark.parametrize("files,message", [
    ({"sentry.server.config.ts": INIT.replace("process.env.SENTRY_DSN",
                                              "\"https://0123456789abcdef0123456789abcdef@fehler.example.de/3\"")},
     "DSN in the source"),
    ({"sentry.server.config.ts": INIT.replace("sendDefaultPii: false", "sendDefaultPii: true")}, "sendDefaultPii: true"),
    ({"sentry.server.config.ts": INIT.replace("  dsn: process.env.SENTRY_DSN,\n", "")}, "Sentry.init without dsn"),
    ({"sentry.server.config.ts": INIT.replace("process.env.SENTRY_DSN", "config.monitoringKey")}, "not read from the environment"),
    ({"package.json": json.dumps({"name": "app", "dependencies": {}})}, "no Sentry-compatible SDK"),
    ({"package.json": json.dumps({"name": "app", "devDependencies": {"@sentry/node": "^10"}})}, "is a devDependency"),
    ({"app/api/health/route.ts": None}, "no health route /api/health"),
    ({"app/api/health/route.ts": "export async function GET() { return Response.json({status: 'ok'}); }"}, "no monitoring probe"),
    ({".env.example": None}, ".env.example is missing"),
    ({".env.example": "NEXT_PUBLIC_SENTRY_DSN=\n"}, "does not list MONITORING_PROBE_TOKEN"),
    ({"deploy/monitoring/docker-compose.yml": None}, "docker-compose.yml is missing"),
    ({"deploy/monitoring/docker-compose.yml": COMPOSE.replace("${SECRET_KEY}", "supersecret123")}, "SECRET_KEY is hard-coded"),
    ({"deploy/monitoring/docker-compose.yml": COMPOSE.replace("EMAIL_URL", "MAIL")}, "does not set EMAIL_URL"),
    ({"deploy/monitoring/README.md": "Uptime: https://app.example.de/\n"}, "does not name the uptime check for /api/health"),
])
def test_static_problems(tmp_path, files, message):
    r = static(project(tmp_path, **files))
    assert r.returncode == 1 and message in r.stdout, r.stdout


def test_sentry_provider_needs_no_compose(tmp_path):
    spec = {**SPEC, "monitoring": {**SPEC["monitoring"], "provider": "sentry"}}
    p = project(tmp_path, **{".onecommand-spec.json": json.dumps(spec), "deploy/monitoring/docker-compose.yml": None,
                             "deploy/monitoring/README.md": None})
    assert static(p).returncode == 0


def test_warnings_for_missing_tunnel_and_release(tmp_path):
    p = project(tmp_path, **{
        "sentry.server.config.ts": INIT.replace("  release: process.env.SENTRY_RELEASE,\n", ""),
        "instrumentation-client.ts": INIT.replace("SENTRY_DSN", "NEXT_PUBLIC_SENTRY_DSN").replace("  release: process.env.SENTRY_RELEASE,\n", ""),
    })
    r = static(p)
    assert r.returncode == 0, r.stdout
    assert "without tunnel" in r.stdout and "sets no release" in r.stdout


def test_missing_scrubber_blocks(tmp_path):
    r = static(project(tmp_path, **{"sentry.server.config.ts": INIT.replace("  beforeSend: scrubEvent,\n", "")}))
    assert r.returncode == 1 and "has no beforeSend" in r.stdout


def test_tests_and_build_output_are_not_scanned(tmp_path):
    dsn = 'const dsn = "https://0123456789abcdef0123456789abcdef@x.example/1";'
    p = project(tmp_path, **{"e2e/fixture.ts": dsn, ".next/server/chunk.js": dsn, "src/x.test.ts": dsn})
    assert static(p).returncode == 0


# ─── probe ────────────────────────────────────────────────────────────────────

APP = r"""
const http = require('http');
const LEAK = process.env.LEAK === '1';
function send(dsn, event) {
  const u = new URL(dsn);
  const body = JSON.stringify({ sent_at: new Date().toISOString() }) + '\n' + JSON.stringify({ type: 'event' }) + '\n' + JSON.stringify(event);
  return new Promise((resolve) => {
    const req = http.request({ host: u.hostname, port: u.port, method: 'POST', path: `/api${u.pathname}/envelope/?sentry_key=${u.username}`,
                               headers: { 'content-type': 'application/x-sentry-envelope' } }, (res) => { res.resume(); res.on('end', resolve); });
    req.on('error', resolve);
    req.write(body.slice(0, 20)); req.end(body.slice(20));   // chunked, like @sentry/node
  });
}
http.createServer(async (req, res) => {
  if (req.url === '/api/health') {
    const token = process.env.MONITORING_PROBE_TOKEN;
    if (process.env.BROKEN !== '1' && token && req.headers['x-monitoring-probe'] === token && process.env.SENTRY_DSN) {
      const event = { exception: { values: [{ type: 'Error', value: 'OneCommand monitoring probe' }] }, request: { headers: {} } };
      if (LEAK) event.request.headers = { cookie: req.headers.cookie, authorization: req.headers.authorization };
      await send(process.env.SENTRY_DSN, event);
      return res.writeHead(500, { 'content-type': 'application/json' }).end('{"status":"probe sent"}');
    }
    return res.writeHead(200, { 'content-type': 'application/json' }).end('{"status":"ok"}');
  }
  res.writeHead(200, { 'content-type': 'text/html' }).end('<h1>App</h1>');
}).listen(process.env.PORT, '127.0.0.1');
"""


def probe_app(tmp_path: Path, start: str = "node server.js") -> Path:
    if not shutil.which("node"):
        pytest.skip("node not on PATH")
    p = tmp_path / "probe-app"
    p.mkdir()
    (p / "server.js").write_text(APP)
    write_json(p / "package.json", {"name": "probe", "scripts": {"start": start}})
    write_json(p / ".onecommand-spec.json", SPEC)
    return p


def probe(p: Path):
    return py("monitoring-check.py", "probe", "--project-dir", str(p), "--wait", "8", "--quiet", "1", timeout=120)


def test_probe_event_arrives_without_secrets(tmp_path):
    r = probe(probe_app(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "probe error arrived" in r.stdout and "wrong probe token: no event" in r.stdout
    assert "OneCommand monitoring probe" in (tmp_path / "probe-app" / ".onecommand" / "monitoring" / "probe-events.txt").read_text()


def test_probe_reports_leaked_cookie_and_authorization(tmp_path):
    r = probe(probe_app(tmp_path, "LEAK=1 node server.js"))
    assert r.returncode == 1
    assert "contains the request's cookie" in r.stdout and "contains the Authorization header" in r.stdout


def test_probe_reports_missing_event(tmp_path):
    r = probe(probe_app(tmp_path, "BROKEN=1 node server.js"))
    assert r.returncode == 1 and "no event with \"OneCommand monitoring probe\"" in r.stdout
