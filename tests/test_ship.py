"""hooks/ship.py — live checks, deploy + rollback for every target.

A local HTTPS site (own CA, passed with --cafile) plays the deployed app; its behaviour is
read from a mode file on every request, so the fake platform CLIs / APIs can "deploy" a broken
release and "roll back" to a good one. Nothing talks to Vercel, Fly, Hetzner or Coolify.
"""

from __future__ import annotations

import json
import os
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import make_executable, py, require, write_json

require("openssl")

LEGAL = "Urban Holding UG (haftungsbeschränkt)"
LONG = " ".join(["Angaben gemäß § 5 DDG.", LEGAL, "Beispielweg 4, 20095 Hamburg.",
                 "Vertreten durch die Geschäftsführung. Registergericht Amtsgericht Hamburg."] * 4)
PRIVACY = " ".join(["Verantwortlicher im Sinne der DSGVO ist", LEGAL, "Wir verarbeiten Daten nur nach Art. 6 DSGVO."] * 5)
GOOD_HEADERS = {
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=()",
}


# ─── local HTTPS site ────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def certs(tmp_path_factory) -> dict[str, Path]:
    d = tmp_path_factory.mktemp("certs")

    def ossl(*args: str) -> None:
        subprocess.run(["openssl", *args], cwd=d, check=True, capture_output=True)

    ossl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30", "-subj", "/CN=OneCommand Test CA",
         "-keyout", "ca.key", "-out", "ca.pem", "-addext", "basicConstraints=critical,CA:TRUE",
         "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    ossl("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost", "-keyout", "site.key", "-out", "site.csr")
    (d / "ext.cnf").write_text("subjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=CA:FALSE\n"
                               "keyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n"
                               "authorityKeyIdentifier=keyid\nsubjectKeyIdentifier=hash\n")
    ossl("x509", "-req", "-in", "site.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-days", "90",
         "-out", "site.pem", "-extfile", "ext.cnf")
    return {"ca": d / "ca.pem", "cert": d / "site.pem", "key": d / "site.key"}


class Site:
    """The deployed app. mode: good | bad (no CSP, no Impressum link) | placeholder | down."""

    def __init__(self, certs: dict[str, Path], mode_file: Path):
        self.mode_file = mode_file
        self.redirect_to = ""
        mode_file.write_text("good")
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def do_GET(self):
                mode = site.mode_file.read_text().strip()
                if mode == "down":
                    return self.reply(503, "<h1>down</h1>", {})
                headers = dict(GOOD_HEADERS)
                if mode == "bad":
                    headers.pop("Content-Security-Policy")
                path = self.path.split("?")[0]
                if path == "/":
                    links = '<a href="/datenschutz">Datenschutz</a>'
                    if mode != "bad":
                        links += ' <a href="/impressum">Impressum</a>'
                    return self.reply(200, f"<html><body><h1>Start</h1><footer>{links}</footer></body></html>", headers)
                if path == "/impressum":
                    body = LONG + (" Musterstraße 1" if mode == "placeholder" else "")
                    return self.reply(200, f"<html><body><h1>Impressum</h1><p>{body}</p></body></html>", headers)
                if path == "/datenschutz":
                    return self.reply(200, f"<html><body><h1>Datenschutz</h1><p>{PRIVACY}</p></body></html>", headers)
                if path in ("/api/health", "/kontakt"):
                    return self.reply(200, "ok", headers)
                if path == "/galerie":
                    return self.reply(200, '<img src="http://cdn.example.com/a.jpg">', headers)
                if path == "/redirect-health":
                    return self.reply(302, "", {**headers, "Location": site.redirect_to})
                return self.reply(404, "not found", headers)

            def reply(self, code, body, headers):
                data = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.handle_error = lambda *a: None  # the TLS probe hangs up without a request
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certs["cert"], certs["key"])
        self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
        self.url = f"https://localhost:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def set(self, mode: str) -> None:
        self.mode_file.write_text(mode)


@pytest.fixture
def site(certs, tmp_path):
    s = Site(certs, tmp_path / "mode")
    yield s
    s.httpd.shutdown()


class FakeApi:
    """Plain-HTTP stand-in for the Vercel and Coolify APIs. routes: (METHOD, path-prefix) → (code, json)."""

    def __init__(self, routes: dict[tuple[str, str], tuple[int, object]], on_call=None):
        self.calls: list[tuple[str, str, str]] = []
        self.headers: list[dict[str, str]] = []
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def handle_any(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode() if length else ""
                api.calls.append((method, self.path, body))
                api.headers.append(dict(self.headers))
                if on_call:
                    on_call(method, self.path, body)
                for (m, prefix), (code, payload) in routes.items():
                    if m == method and self.path.startswith(prefix):
                        data = json.dumps(payload).encode()
                        self.send_response(code)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                self.send_response(404)
                self.end_headers()

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def base_env(tmp_path: Path, bin_dir: Path | None = None, **extra: str) -> dict[str, str]:
    env = {"NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost", "ONECOMMAND_SHIP_POLL": "0.05"}
    if bin_dir:
        env["PATH"] = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
    env.update(extra)
    return env


def project(tmp_path: Path, ship: dict, gate_passed: bool = True) -> Path:
    p = tmp_path / "app"
    p.mkdir(parents=True, exist_ok=True)
    write_json(p / ".onecommand-spec.json", {"project_name": "Demo", "ship": ship})
    write_json(p / ".onecommand" / "gate" / "result.json", {"passed": gate_passed, "stage": "all",
                                                            "failed_steps": [] if gate_passed else ["e2e"]})
    return p


def result(p: Path, sub: str = "") -> dict:
    return json.loads((p / ".onecommand" / "ship" / sub / "result.json").read_text())


def checked(p: Path) -> dict:
    return result(p, "check")


def steps(res: dict, phase: str = "deploy") -> dict[str, str]:
    return {s["step"]: s["status"] for s in res["steps"] if s["phase"] == phase}


# ─── check ───────────────────────────────────────────────────────────────────

def test_check_passes_on_a_compliant_site(site, certs, tmp_path):
    p = project(tmp_path, {"url": site.url, "pages": ["/", "/kontakt"], "health_path": "/api/health",
                           "legal_name": LEGAL})
    r = py("ship.py", "check", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser",
           env=base_env(tmp_path))
    assert r.returncode == 0, r.stdout
    res = checked(p)
    assert res["status"] == "checked" and res["passed"]
    s = steps(res)
    for step in ("tls", "home", "header-hsts", "header-csp", "header-nosniff", "header-framing", "header-referrer",
                 "mixed-content", "impressum", "datenschutz", "pages", "health"):
        assert s[step] == "pass", (step, r.stdout)
    assert s["http-redirect"] == "skipped"  # custom port
    assert "✅ CHECKS PASSED" in (p / ".onecommand" / "ship" / "check" / "report.md").read_text()


def test_check_fails_on_missing_csp_and_impressum_link(site, certs, tmp_path):
    site.set("bad")
    p = project(tmp_path, {"url": site.url})
    r = py("ship.py", "check", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser",
           env=base_env(tmp_path))
    assert r.returncode == 1
    s = steps(checked(p))
    assert s["header-csp"] == "fail"
    assert s["impressum"] == "fail"
    assert "exists but the home page does not link to it" in r.stdout
    assert "header-csp" in (p / ".onecommand" / "ship" / "check" / "errors.txt").read_text()


def test_impressum_placeholder_and_missing_legal_name_fail(site, certs, tmp_path):
    site.set("placeholder")
    p = project(tmp_path, {"url": site.url})
    r = py("ship.py", "check", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser",
           env=base_env(tmp_path))
    assert r.returncode == 1 and "Musterstraße" in r.stdout
    site.set("good")
    p2 = project(tmp_path / "b", {"url": site.url, "legal_name": "Andere Firma GmbH"})
    r = py("ship.py", "check", "--project-dir", str(p2), "--cafile", str(certs["ca"]), "--no-browser",
           env=base_env(tmp_path))
    assert r.returncode == 1 and "does not name Andere Firma GmbH" in r.stdout


def test_untrusted_certificate_fails_tls(site, tmp_path):
    p = project(tmp_path, {"url": site.url})
    r = py("ship.py", "check", "--project-dir", str(p), "--no-browser", env=base_env(tmp_path))
    assert r.returncode == 1
    assert steps(checked(p))["tls"] == "fail"
    assert "certificate not trusted" in r.stdout


def test_live_e2e_warns_without_tagged_tests(site, certs, tmp_path):
    p = project(tmp_path, {"url": site.url})
    (p / "playwright.config.ts").write_text("export default {}\n")
    (p / "e2e").mkdir()
    (p / "e2e" / "a.spec.ts").write_text("test('AC-001 register', async () => {})\n")
    r = py("ship.py", "check", "--project-dir", str(p), "--cafile", str(certs["ca"]), env=base_env(tmp_path))
    assert r.returncode == 0, r.stdout
    assert steps(checked(p))["live-e2e"] == "warn"
    assert "no acceptance test tagged @live" in r.stdout


# ─── vercel ──────────────────────────────────────────────────────────────────

TOKEN = "vercel-secret-token-123"


def fake_vercel(bin_dir: Path, mode_file: Path, deploy_mode: str, calls: Path) -> None:
    make_executable(bin_dir / "vercel", f"""#!/bin/sh
echo "$@" >> {calls}
case "$1" in
  deploy) echo "{deploy_mode}" > {mode_file}; echo "Inspect: https://vercel.com/x"; echo "Production: https://demo-abc123.vercel.app" ;;
  rollback) echo good > {mode_file}; echo "Success! demo was rolled back to $2" ;;
esac
""")


@pytest.fixture
def vercel_api():
    api = FakeApi({("GET", "/v6/deployments"): (200, {"deployments": [{"uid": "dpl_previous"}]})})
    yield api
    api.close()


def vercel_project(tmp_path: Path, site: Site) -> Path:
    p = project(tmp_path, {"target": "vercel", "url": site.url, "legal_name": LEGAL})
    write_json(p / ".vercel" / "project.json", {"projectId": "prj_1", "orgId": "team_1"})
    return p


def test_vercel_deploy_goes_live(site, certs, tmp_path, vercel_api):
    bin_dir, calls = tmp_path / "bin", tmp_path / "calls"
    fake_vercel(bin_dir, site.mode_file, "good", calls)
    p = vercel_project(tmp_path, site)
    r = py("ship.py", "deploy", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser", "--wait", "5",
           env=base_env(tmp_path, bin_dir, VERCEL_TOKEN=TOKEN, VERCEL_API_URL=vercel_api.url))
    assert r.returncode == 0, r.stdout
    res = result(p)
    assert res["status"] == "live" and res["previous_ref"] == "dpl_previous"
    assert res["deployed_ref"] == "https://demo-abc123.vercel.app"
    assert "deploy --prod --yes --token" in calls.read_text() and "--scope team_1" in calls.read_text()
    assert "rollback" not in calls.read_text()
    assert "teamId=team_1" in vercel_api.calls[0][1]
    # the token never reaches a log or the output
    assert TOKEN not in r.stdout
    assert all(TOKEN not in f.read_text() for f in (p / ".onecommand" / "ship").glob("*.log"))
    assert (p / ".onecommand" / "ship" / "history.jsonl").read_text().count("\n") == 1


def test_vercel_broken_release_is_rolled_back(site, certs, tmp_path, vercel_api):
    bin_dir, calls = tmp_path / "bin", tmp_path / "calls"
    fake_vercel(bin_dir, site.mode_file, "bad", calls)
    p = vercel_project(tmp_path, site)
    r = py("ship.py", "deploy", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser", "--wait", "5",
           env=base_env(tmp_path, bin_dir, VERCEL_TOKEN=TOKEN, VERCEL_API_URL=vercel_api.url))
    assert r.returncode == 1, r.stdout
    res = result(p)
    assert res["status"] == "rolled_back"
    assert res["rollback"]["ok"] and res["rollback"]["to"] == "dpl_previous"
    assert "rollback dpl_previous" in calls.read_text()
    assert steps(res)["header-csp"] == "fail"
    after = steps(res, "rollback")
    assert after["rollback"] == "pass" and after["header-csp"] == "pass" and after["impressum"] == "pass"
    assert "ROLLED BACK" in (p / ".onecommand" / "ship" / "report.md").read_text()


def test_first_deploy_failure_is_not_restored(site, certs, tmp_path):
    api = FakeApi({("GET", "/v6/deployments"): (200, {"deployments": []})})
    try:
        bin_dir, calls = tmp_path / "bin", tmp_path / "calls"
        fake_vercel(bin_dir, site.mode_file, "bad", calls)
        p = vercel_project(tmp_path, site)
        r = py("ship.py", "deploy", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser",
               "--wait", "5", env=base_env(tmp_path, bin_dir, VERCEL_TOKEN=TOKEN, VERCEL_API_URL=api.url))
    finally:
        api.close()
    assert r.returncode == 4, r.stdout
    assert result(p)["status"] == "failed"
    assert "first deploy" in result(p)["rollback"]["detail"]
    assert "rollback" not in calls.read_text()


def test_failed_gate_blocks_the_deploy(site, tmp_path):
    bin_dir, calls = tmp_path / "bin", tmp_path / "calls"
    fake_vercel(bin_dir, site.mode_file, "good", calls)
    p = project(tmp_path, {"target": "vercel", "url": site.url}, gate_passed=False)
    r = py("ship.py", "deploy", "--project-dir", str(p), "--no-browser",
           env=base_env(tmp_path, bin_dir, VERCEL_TOKEN=TOKEN))
    assert r.returncode == 2
    assert "the last quality gate failed (e2e)" in r.stdout
    assert not calls.exists()
    assert result(p)["status"] == "preflight_failed"


def test_plan_lists_missing_token_and_unknown_target(tmp_path):
    p = project(tmp_path, {"target": "vercel", "url": "https://example.de"})
    r = py("ship.py", "plan", "--project-dir", str(p), env={"VERCEL_TOKEN": ""})
    assert r.returncode == 2 and "VERCEL_TOKEN is not set" in r.stdout
    r = py("ship.py", "plan", "--project-dir", str(p), "--target", "heroku")
    assert r.returncode == 2
    p2 = project(tmp_path / "x", {"url": "https://example.de"})
    r = py("ship.py", "plan", "--project-dir", str(p2))
    assert r.returncode == 2 and "no deploy target" in r.stdout


# ─── fly ─────────────────────────────────────────────────────────────────────

def test_fly_rolls_back_to_the_previous_image(site, certs, tmp_path):
    bin_dir, calls = tmp_path / "bin", tmp_path / "calls"
    releases = json.dumps([{"Version": 7, "Status": "complete", "ImageRef": "registry.fly.io/demo@sha256:prev"}])
    make_executable(bin_dir / "flyctl", f"""#!/bin/sh
echo "$@" >> {calls}
case "$*" in
  *releases*) echo '{releases}' ;;
  *--image*) echo good > {site.mode_file} ;;
  deploy*) echo bad > {site.mode_file} ;;
esac
""")
    p = project(tmp_path, {"target": "fly", "url": site.url, "fly": {"app": "demo"}})
    (p / "fly.toml").write_text('app = "demo"\n')
    r = py("ship.py", "deploy", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser", "--wait", "5",
           env=base_env(tmp_path, bin_dir, FLY_API_TOKEN="fly-token-abcdef"))
    assert r.returncode == 1, r.stdout
    assert "deploy --app demo --image registry.fly.io/demo@sha256:prev --yes" in calls.read_text()
    assert result(p)["status"] == "rolled_back"


# ─── hetzner ─────────────────────────────────────────────────────────────────

def test_hetzner_releases_and_rollback(site, certs, tmp_path):
    bin_dir, log = tmp_path / "bin", tmp_path / "ssh.log"
    make_executable(bin_dir / "ssh", f"""#!/bin/sh
echo "ARGS: $@" >> {log}
if [ "$(eval echo \\${{$#}})" = "-s" ]; then
  script=$(cat); echo "$script" >> {log}
  case "$script" in
    *"echo READY"*) echo READY ;;
    *readlink*) echo /opt/demo/releases/20250101000000 ;;
    *"releases/20250101000000"*"docker compose"*) echo good > {site.mode_file} ;;
    *"docker compose"*) echo bad > {site.mode_file} ;;
  esac
else
  cat > /dev/null
fi
""")
    p = project(tmp_path, {"target": "hetzner", "url": site.url,
                           "hetzner": {"host": "203.0.113.10", "user": "deploy", "path": "/opt/demo"}})
    (p / "docker-compose.yml").write_text("services: {}\n")
    (p / ".env").write_text("SECRET=1\n")
    r = py("ship.py", "deploy", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser", "--wait", "5",
           env=base_env(tmp_path, bin_dir))
    assert r.returncode == 1, r.stdout
    text = log.read_text()
    assert "deploy@203.0.113.10" in text and "BatchMode=yes" in text
    assert "ln -sfn /opt/demo/shared/.env .env" in text
    assert "-p demo up -d --build --remove-orphans" in text
    res = result(p)
    assert res["previous_ref"] == "20250101000000" and res["status"] == "rolled_back"


def test_hetzner_needs_server_env_file(tmp_path):
    bin_dir = tmp_path / "bin"
    make_executable(bin_dir / "ssh", "#!/bin/sh\ncat >/dev/null\necho 'MISSING shared/.env'\nexit 4\n")
    p = project(tmp_path, {"target": "hetzner", "url": "https://example.de", "hetzner": {"host": "h"}})
    (p / "docker-compose.yml").write_text("services: {}\n")
    r = py("ship.py", "deploy", "--project-dir", str(p), "--no-browser", env=base_env(tmp_path, bin_dir))
    assert r.returncode == 2
    assert "shared/.env missing on the server" in r.stdout


# ─── coolify ─────────────────────────────────────────────────────────────────

def test_coolify_deploy_poll_and_rollback(site, certs, tmp_path):
    def on_call(method, path, body):
        if method == "POST" and path.startswith("/api/v1/deploy"):
            site.set("bad")
        if method == "POST" and path.endswith("/rollback"):
            site.set("good")

    api = FakeApi({
        ("GET", "/api/v1/applications/app-1/rollback-images"): (200, {"current": "abc123", "images": []}),
        ("POST", "/api/v1/deploy"): (200, {"deployments": [{"deployment_uuid": "dep-new", "resource_uuid": "app-1"}]}),
        ("POST", "/api/v1/applications/app-1/rollback"): (200, {"deployment_uuid": "dep-rb"}),
        ("GET", "/api/v1/deployments/"): (200, {"status": "finished", "logs": "[]"}),
        ("GET", "/api/v1/applications/app-1"): (200, {"fqdn": site.url}),
    }, on_call)
    try:
        p = project(tmp_path, {"target": "coolify", "url": site.url, "coolify": {"app_uuid": "app-1"}})
        r = py("ship.py", "deploy", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser",
               "--wait", "5", env=base_env(tmp_path, COOLIFY_URL=api.url, COOLIFY_TOKEN="coolify-token-xyz"))
    finally:
        api.close()
    assert r.returncode == 1, r.stdout
    rb = [c for c in api.calls if c[1].endswith("/rollback")]
    assert rb and json.loads(rb[0][2]) == {"commit": "abc123"}
    assert result(p)["status"] == "rolled_back"


# ─── status ──────────────────────────────────────────────────────────────────

def test_status_without_ship(tmp_path):
    r = py("ship.py", "status", "--project-dir", str(tmp_path))
    assert r.returncode == 3 and "No ship yet" in r.stdout


# ─── review findings ─────────────────────────────────────────────────────────

def test_rollback_that_does_not_restore_a_working_site_is_exit_4(site, certs, tmp_path, vercel_api):
    bin_dir, calls = tmp_path / "bin", tmp_path / "calls"
    make_executable(bin_dir / "vercel", f"""#!/bin/sh
echo "$@" >> {calls}
case "$1" in
  deploy) echo bad > {site.mode_file}; echo "Production: https://demo-abc123.vercel.app" ;;
  rollback) echo "Success!" ;;
esac
""")
    p = vercel_project(tmp_path, site)
    r = py("ship.py", "deploy", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser", "--wait", "5",
           env=base_env(tmp_path, bin_dir, VERCEL_TOKEN=TOKEN, VERCEL_API_URL=vercel_api.url))
    assert r.returncode == 4, r.stdout
    res = result(p)
    assert res["status"] == "rollback_unverified" and res["rollback"]["verified"] is False
    assert "ROLLBACK NOT VERIFIED" in (p / ".onecommand" / "ship" / "report.md").read_text()


def test_check_does_not_overwrite_the_deploy_result(site, certs, tmp_path, vercel_api):
    bin_dir, calls = tmp_path / "bin", tmp_path / "calls"
    fake_vercel(bin_dir, site.mode_file, "good", calls)
    p = vercel_project(tmp_path, site)
    env = base_env(tmp_path, bin_dir, VERCEL_TOKEN=TOKEN, VERCEL_API_URL=vercel_api.url)
    assert py("ship.py", "deploy", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser",
              "--wait", "5", env=env).returncode == 0
    assert py("ship.py", "check", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser",
              env=env).returncode == 0
    assert result(p)["previous_ref"] == "dpl_previous"
    r = py("ship.py", "rollback", "--project-dir", str(p), env=env)
    assert r.returncode == 0, r.stdout
    assert "rollback dpl_previous" in calls.read_text()


def test_missing_legal_name_is_a_warning(site, certs, tmp_path):
    p = project(tmp_path, {"url": site.url})
    r = py("ship.py", "check", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser",
           env=base_env(tmp_path))
    assert r.returncode == 0
    assert steps(checked(p))["impressum"] == "warn" and "legal_name is not set" in r.stdout


def test_partial_gate_stage_blocks_the_deploy(site, tmp_path):
    p = project(tmp_path, {"target": "vercel", "url": site.url})
    write_json(p / ".onecommand" / "gate" / "result.json", {"passed": True, "stage": "e2e"})
    r = py("ship.py", "plan", "--project-dir", str(p), env={"VERCEL_TOKEN": TOKEN})
    assert r.returncode == 2 and "ran only stage 'e2e'" in r.stdout


def test_mixed_content_on_a_configured_page_fails(site, certs, tmp_path):
    p = project(tmp_path, {"url": site.url, "legal_name": LEGAL, "pages": ["/", "/galerie"]})
    r = py("ship.py", "check", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser",
           env=base_env(tmp_path))
    assert r.returncode == 1
    assert steps(checked(p))["pages"] == "fail" and "/galerie: mixed content" in r.stdout


def test_probe_token_is_not_sent_to_another_origin(site, certs, tmp_path):
    api = FakeApi({("GET", "/"): (200, {"ok": True})})
    site.redirect_to = f"{api.url}/health"
    try:
        p = project(tmp_path, {"url": site.url, "legal_name": LEGAL, "health_path": "/redirect-health"})
        py("ship.py", "check", "--project-dir", str(p), "--cafile", str(certs["ca"]), "--no-browser",
           env=base_env(tmp_path, MONITORING_PROBE_TOKEN="probe-secret-123"))
    finally:
        api.close()
    assert api.calls, "the redirect target was not requested"
    assert all("probe-secret-123" not in json.dumps(h) for h in api.headers)
