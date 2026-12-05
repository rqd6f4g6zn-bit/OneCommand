"""hooks/perf-gate.py — budget validation, page plan, verdicts, audits, report, and a real phone visit.

The browser test runs when Playwright and its Chromium are available (CI's e2e job, developer machines);
everything else is pure Python.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import HOOKS, py, write_json

spec_loader = importlib.util.spec_from_file_location("perf_gate", HOOKS / "perf-gate.py")
perf = importlib.util.module_from_spec(spec_loader)
spec_loader.loader.exec_module(perf)

SPEC = {"project_name": "Site", "app_type": "website", "build_targets": ["web"],
        "pages": ["/", "/leistungen", "/kontakt", "/login", "/blog/[slug]"],
        "performance_budget": {"lcp_ms": 2500, "cls": 0.1, "page_kb": 1500, "mobile": {"lcp_ms": 3000}}}


def spec_file(tmp_path: Path, **changes) -> Path:
    data = json.loads(json.dumps(SPEC))
    for key, value in changes.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    return write_json(tmp_path / ".onecommand-spec.json", data)


# ─── validate ─────────────────────────────────────────────────────────────────

def test_valid_budget(tmp_path):
    r = py("perf-gate.py", "validate", "--spec", str(spec_file(tmp_path)))
    assert r.returncode == 0, r.stdout
    assert '"lcp_ms": 3000' in r.stdout and '"js_kb": 300' in r.stdout   # spec value over the website default


@pytest.mark.parametrize("budget,message", [
    ({"lcp": 1}, "unknown key(s) lcp"),
    ({"mobile": {"lcp": 1}}, "performance_budget.mobile.lcp is unknown"),
    ({"mobile": {"js_kb": -5}}, "mobile.js_kb must be a non-negative number"),
    ({"mobile": "fast"}, "performance_budget.mobile must be an object"),
    ({"lighthouse": {"performance": 120}}, "score from 0 to 100"),
    ({"lighthouse": {"speed": 90}}, "lighthouse.speed is unknown"),
    ({"pages": ["/blog/[slug]"]}, "must be concrete paths"),
    ({"pages": ["kontakt"]}, "non-empty list of paths"),
    ({"max_pages": 0}, "max_pages must be a positive integer"),
    ({"cls": True}, "performance_budget.cls must be a non-negative number"),
])
def test_invalid_budgets(tmp_path, budget, message):
    r = py("perf-gate.py", "validate", "--spec", str(spec_file(tmp_path, performance_budget=budget)))
    assert r.returncode == 1 and message in r.stdout, r.stdout


def test_not_applicable_without_budget_or_for_games(tmp_path):
    assert py("perf-gate.py", "validate", "--spec", str(spec_file(tmp_path, performance_budget=None))).returncode == 3
    assert py("perf-gate.py", "validate", "--spec", str(spec_file(tmp_path, app_type="game"))).returncode == 3


def test_ui_tour_accepts_the_phone_budget_keys(tmp_path):
    spec = spec_file(tmp_path, demo={"seed_command": "npm run db:seed", "accounts": []}, auth_type="none",
                     performance_budget=perf.defaults("pro", "website"))
    r = py("ui-tour.py", "validate", "--spec", str(spec))
    assert r.returncode == 0, r.stdout


# ─── defaults ─────────────────────────────────────────────────────────────────

def test_defaults_per_tier_and_kind():
    pro_site = perf.defaults("pro", "website")
    assert pro_site["lighthouse"]["performance"] == 80 and pro_site["mobile"]["lcp_ms"] == 3000
    ent_site = perf.defaults("enterprise", "website")
    assert ent_site["lcp_ms"] == 2000 and ent_site["cls"] == 0.05 and ent_site["mobile"]["lcp_ms"] == 2400
    assert ent_site["lighthouse"]["seo"] == 100
    app = perf.defaults("pro", "app")
    assert "lighthouse" not in app and app["mobile"]["lcp_ms"] == 4000
    assert "lighthouse" not in perf.defaults("mvp", "website")
    for budget in (pro_site, ent_site, app):
        assert perf.validate({"performance_budget": budget}) == []
    r = py("perf-gate.py", "defaults", "--tier", "enterprise", "--kind", "app")
    assert r.returncode == 0 and json.loads(r.stdout)["lighthouse"]["performance"] == 80


def test_wordpress_and_blueprint_websites_get_the_website_budget():
    assert perf.mobile_budget({}, {"wordpress": {}})["js_kb"] == 300
    assert perf.mobile_budget({}, {"blueprint": {"id": "website"}})["js_kb"] == 300
    assert perf.mobile_budget({}, {"app_type": "web-app"})["js_kb"] == 500


# ─── page plan ────────────────────────────────────────────────────────────────

def test_plan_public_pages_home_first_auth_last_dynamic_left_out():
    public, private, left = perf.plan_pages(SPEC)
    assert public == ["/", "/leistungen", "/kontakt", "/login"] and private == [] and left == []


def test_plan_with_login_and_page_limit():
    spec = {**SPEC, "auth_type": "jwt", "pages": ["/login", "/dashboard", "/kontakte", "/rechnungen", "/logout"],
            "demo": {"login_path": "/login", "accounts": [{"role": "admin", "email": "a@x.demo", "password": "x"}]},
            "performance_budget": {"max_pages": 2}}
    public, private, left = perf.plan_pages(spec)
    assert public == ["/login"] and private == ["/dashboard"] and left == ["/kontakte", "/rechnungen"]


def test_explicit_pages_are_taken_as_given():
    spec = {**SPEC, "performance_budget": {"pages": ["/kontakt", "/"]}}
    assert perf.plan_pages(spec)[0] == ["/kontakt", "/"]


# ─── verdict and audit ────────────────────────────────────────────────────────

def req(url, type_, kb, **kw):
    return {"url": url, "type": type_, "bytes": kb * 1024, "status": kw.get("status", 200), "mime": kw.get("mime"),
            "host": kw.get("host", "127.0.0.1"), "same_origin": kw.get("same_origin", True),
            "encoding": kw.get("encoding"), "cache_control": kw.get("cache_control")}


PAGE = {
    "path": "/", "lcp_ms": 4200, "fcp_ms": 900, "cls": 0.02, "tbt_ms": 120, "dpr": 1.75,
    "lcp_element": {"tag": "img", "src": "http://127.0.0.1:3000/hero.jpg", "loading": "lazy"},
    "images": [{"src": "http://127.0.0.1:3000/hero.jpg", "natural_w": 2400, "natural_h": 1600, "shown_w": 412, "shown_h": 275}],
    "blocking_scripts": ["http://127.0.0.1:3000/legacy.js"],
    "requests": [
        req("http://127.0.0.1:3000/", "document", 30, encoding="br"),
        req("http://127.0.0.1:3000/hero.jpg", "image", 900, mime="image/jpeg", cache_control="public, max-age=31536000, immutable"),
        req("http://127.0.0.1:3000/_next/app.js", "js", 420, cache_control="no-cache"),
        req("http://127.0.0.1:3000/legacy.js", "js", 20, cache_control="public, max-age=31536000"),
        req("https://fonts.gstatic.com/x.woff2", "font", 40, host="fonts.gstatic.com", same_origin=False),
        req("http://127.0.0.1:3000/film.mp4", "media", 5000),
    ],
}


def test_totals_leave_video_out():
    t = perf.totals(PAGE)
    assert t == {"js_kb": 440, "css_kb": 0, "font_kb": 40, "image_kb": 900, "page_kb": 1410, "requests": 5}


def test_violations_name_metric_value_limit_and_fix():
    budget = perf.mobile_budget({"mobile": {"lcp_ms": 3000}}, {"app_type": "website"})
    found = {v["metric"]: v for v in perf.violations(PAGE, budget)}
    assert set(found) == {"lcp_ms", "js_kb"}
    assert found["lcp_ms"]["msg"] == "LCP 4200 ms > 3000 ms" and "preload" in found["lcp_ms"]["fix"]
    assert "dynamic import()" in found["js_kb"]["fix"]


def test_unmeasured_lcp_is_not_a_budget_violation():
    assert not [v for v in perf.violations({**PAGE, "lcp_ms": 0}, {"lcp_ms": 100}) if v["metric"] == "lcp_ms"]


def test_audit_findings_and_allow_list():
    kinds = {f["kind"]: f for f in perf.audit(PAGE, [])}
    assert set(kinds) == {"oversized-image", "image-format", "uncompressed", "no-cache", "blocking-script",
                          "third-party", "lazy-lcp"}
    assert "2400px wide, shown at 412px" in kinds["oversized-image"]["msg"]
    assert "/_next/app.js" in kinds["no-cache"]["msg"] and "legacy.js" not in kinds["no-cache"]["msg"]
    assert "fetchpriority" in kinds["lazy-lcp"]["fix"]
    assert "third-party" not in {f["kind"] for f in perf.audit(PAGE, ["fonts.gstatic.com"])}


def test_repeated_findings_are_merged():
    page = {"requests": [req(f"http://127.0.0.1/i{i}.png", "image", 5) for i in range(6)], "images": []}
    findings = perf.audit(page, [])
    assert len(findings) == 1 and findings[0]["kind"] == "no-cache" and "(+3 more)" in findings[0]["msg"]


def test_report_lists_table_fixes_and_lighthouse(tmp_path):
    budget = perf.mobile_budget({}, {"app_type": "website"})
    page = {"path": "/", "login": False, "lcp_ms": 4200, "fcp_ms": 900, "cls": 0.02, "tbt_ms": 120,
            "totals": perf.totals(PAGE), "lcp_element": PAGE["lcp_element"], "issues": [],
            "violations": perf.violations(PAGE, budget), "findings": perf.audit(PAGE, []), "biggest": perf.biggest(PAGE)}
    perf.write_report(tmp_path, {"measured_at": "now", "budget": budget, "pages": [page], "left_out": ["/x"],
                                 "max_pages": 8, "lighthouse": [{"path": "/", "scores": {"performance": 71}}],
                                 "lighthouse_minimums": {"performance": 80}, "problems": ["Lighthouse performance on /: 71 < 80"]})
    md = (tmp_path / "report.md").read_text()
    assert "| / | 4200 | 900 |" in md and "✗ LCP 4200 ms > 3000 ms" in md
    assert "LCP element: `<img>` /hero.jpg" in md and "Biggest files: /hero.jpg (image, 900 KB)" in md
    assert "Not measured (max_pages 8): /x" in md and "| / | 71 |" in md
    assert json.loads((tmp_path / "report.json").read_text())["pages"][0]["path"] == "/"


def test_lighthouse_missing_is_a_clear_problem(tmp_path):
    (tmp_path / "package.json").write_text("{}")
    env_path = os.environ.get("PATH", "")
    try:
        os.environ["PATH"] = str(tmp_path)   # no global lighthouse either
        results, problems = perf.run_lighthouse(tmp_path, tmp_path, "http://127.0.0.1:1", ["/"], {"performance": 90}, 10)
    finally:
        os.environ["PATH"] = env_path
    assert results == [] and "npm install --save-dev lighthouse" in problems[0]


# ─── real phone visit ─────────────────────────────────────────────────────────

SITE = r"""
const http = require('http'); const zlib = require('zlib'); const crypto = require('crypto');
function crc(buf) { let c, t = []; for (let n = 0; n < 256; n++) { c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; }
  c = 0xffffffff; for (const b of buf) c = t[(c ^ b) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; }
function png(w, h) {
  const raw = Buffer.alloc((w * 3 + 1) * h); crypto.randomFillSync(raw);
  for (let y = 0; y < h; y++) raw[y * (w * 3 + 1)] = 0;
  const chunk = (t, d) => { const l = Buffer.alloc(4); l.writeUInt32BE(d.length); const td = Buffer.concat([Buffer.from(t), d]);
    const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([l, td, c]); };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  return Buffer.concat([Buffer.from([137,80,78,71,13,10,26,10]), chunk('IHDR', ihdr), chunk('IDAT', zlib.deflateSync(raw, {level: 0})), chunk('IEND', Buffer.alloc(0))]);
}
const HERO = png(600, 400);
const page = (heavy) => `<!doctype html><html lang="de"><head><meta name="viewport" content="width=device-width"><title>P</title>
${heavy ? '<script src="/legacy.js"></script>' : ''}</head><body><h1>Willkommen</h1>
${heavy ? '<img src="/hero.png" loading="lazy" style="width:100px;height:67px" alt="">' : '<p>Leicht.</p>'}</body></html>`;
http.createServer((req, res) => {
  const u = req.url.split('?')[0];
  if (u === '/hero.png') return res.writeHead(200, {'content-type': 'image/png'}).end(HERO);
  if (u === '/legacy.js') return res.writeHead(200, {'content-type': 'text/javascript'}).end('window.a=' + JSON.stringify('x'.repeat(30000)));
  const authed = /sid=ok/.test(req.headers.cookie || '');
  if (u === '/login' && req.method === 'POST') return res.writeHead(303, {'set-cookie': 'sid=ok; Path=/; HttpOnly', location: '/dashboard'}).end();
  if (u === '/login') return res.writeHead(200, {'content-type': 'text/html'}).end('<!doctype html><html><body><h1>Anmelden</h1><form method="post" action="/login"><input type="email" name="email"><input type="password" name="password"><button type="submit">Login</button></form></body></html>');
  if (u === '/dashboard') return authed ? res.writeHead(200, {'content-type': 'text/html'}).end('<!doctype html><html><body><h1>Übersicht</h1><p>Willkommen zurück.</p></body></html>') : res.writeHead(302, {location: '/login'}).end();
  if (u === '/' || u === '/leicht') return res.writeHead(200, {'content-type': 'text/html; charset=utf-8'}).end(page(u === '/'));
  res.writeHead(404).end();
}).listen(process.env.PORT, '127.0.0.1');
"""


def playwright_dir() -> Path | None:
    if not shutil.which("node"):
        return None
    probe = ("try{const p=require.resolve('playwright/package.json');const pw=require('playwright');"
             "const fs=require('fs');if(fs.existsSync(pw.chromium.executablePath()))console.log(require('path').dirname(p))}catch{}")
    for cwd in (Path.cwd(), Path("/opt/node-tools")):
        if not cwd.exists():
            continue
        out = subprocess.run(["node", "-e", probe], cwd=cwd, capture_output=True, text=True, timeout=30)
        if out.stdout.strip():
            return Path(out.stdout.strip().splitlines()[-1])
    return None


@pytest.fixture(scope="module")
def site(tmp_path_factory) -> Path:
    pw = playwright_dir()
    if pw is None:
        pytest.skip("Playwright with Chromium not available")
    d = tmp_path_factory.mktemp("perf") / "site"
    (d / "node_modules").mkdir(parents=True)
    (d / "node_modules" / "playwright").symlink_to(pw)
    core = pw.parent / "playwright-core"
    if core.exists():
        (d / "node_modules" / "playwright-core").symlink_to(core)
    (d / "server.js").write_text(SITE)
    write_json(d / "package.json", {"name": "site", "private": True, "scripts": {"start": "node server.js"}})
    write_json(d / ".onecommand-spec.json", {
        "project_name": "Site", "app_type": "website", "build_targets": ["web"], "pages": ["/", "/leicht"],
        "performance_budget": {"mobile": {"image_kb": 300, "lcp_ms": 6000}}})
    return d


def test_phone_visit_finds_heavy_page_and_passes_light_one(site):
    r = py("perf-gate.py", "run", "--project-dir", str(site), timeout=600)
    assert r.returncode == 1, r.stdout + r.stderr
    report = json.loads((site / ".onecommand" / "perf" / "report.json").read_text())
    pages = {p["path"]: p for p in report["pages"]}
    heavy, light = pages["/"], pages["/leicht"]
    assert [v["metric"] for v in heavy["violations"]] == ["image_kb"]
    assert heavy["totals"]["image_kb"] > 600 and heavy["lcp_element"]["tag"] == "img"
    assert {"oversized-image", "image-format", "uncompressed", "blocking-script", "lazy-lcp"} <= {f["kind"] for f in heavy["findings"]}
    assert not light["violations"] and not light["issues"] and light["lcp_ms"] > 0
    assert "images" in (site / ".onecommand" / "perf" / "report.md").read_text()
    # Within budget once the page is allowed its images.
    write_json(site / ".onecommand-spec.json", {
        "project_name": "Site", "app_type": "website", "build_targets": ["web"], "pages": ["/leicht"],
        "performance_budget": {"mobile": {"lcp_ms": 6000}}})
    r = py("perf-gate.py", "run", "--project-dir", str(site), timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr


def test_pages_behind_the_login_are_measured_and_the_password_stays_off_disk(site):
    write_json(site / ".onecommand-spec.json", {
        "project_name": "Site", "app_type": "web-app", "build_targets": ["web"], "auth_type": "session",
        "pages": ["/leicht", "/login", "/dashboard"],
        "demo": {"login_path": "/login", "accounts": [{"role": "admin", "email": "a@x.demo", "password": "Geheim-123!"}]},
        "performance_budget": {"mobile": {"lcp_ms": 6000}}})
    r = py("perf-gate.py", "run", "--project-dir", str(site), timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    out = site / ".onecommand" / "perf"
    report = json.loads((out / "report.json").read_text())
    dash = next(p for p in report["pages"] if p["path"] == "/dashboard")
    assert dash["login"] and not dash["issues"]
    for f in out.iterdir():
        assert "Geheim-123!" not in f.read_text(errors="replace"), f.name
    assert not (out / "storage-state.json").exists()


def test_lighthouse_pages_cover_public_and_private():
    assert perf.lighthouse_pages(["/", "/a", "/b"], ["/app", "/app/x"], 3) == ["/", "/a", "/app"]
    assert perf.lighthouse_pages(["/login"], ["/app", "/app/x", "/app/y"], 3) == ["/login", "/app", "/app/x"]
    assert perf.lighthouse_pages(["/", "/a", "/b"], [], 3) == ["/", "/a", "/b"]
    assert perf.lighthouse_pages([], ["/app"], 3) == ["/app"]


def test_session_cookie_from_storage_state(tmp_path):
    state = tmp_path / "s.json"
    write_json(state, {"cookies": [{"name": "sid", "value": "ok", "domain": "127.0.0.1"},
                                   {"name": "ad", "value": "x", "domain": ".tracker.example"}]})
    assert perf.session_cookie(state, "http://127.0.0.1:3260") == "sid=ok"
    assert perf.session_cookie(tmp_path / "missing.json", "http://127.0.0.1") is None
