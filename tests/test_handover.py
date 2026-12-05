"""hooks/handover.py — manual (PDF), walkthrough video and go-live checklist for the end customer."""

from __future__ import annotations

import json
import os
import shutil
import struct
import zlib
from pathlib import Path

import pytest

from conftest import HOOKS, py, write_json


def png(path: Path, width: int, height: int, rgb: tuple[int, int, int]) -> Path:
    """A solid-colour PNG without image libraries."""
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    return path


SPEC = {
    "project_name": "Trattoria Luna", "app_type": "web-app", "build_targets": ["web"], "ui_language": "de",
    "blueprint": {"id": "restaurant", "with": [], "context": [], "scope": "software"},
    "roles": [{"id": "admin", "name": "Inhaber / Betriebsleitung", "can": "alles"},
              {"id": "kitchen", "name": "Küche / Bar", "can": "Bons sehen"}],
    "module_features": {"menu": ["Kategorien, Gerichte, Getränke mit Preis", "Die 14 Hauptallergene nach LMIV"],
                        "kitchen-display": ["Bons je Station"]},
    "acceptance_criteria": [{"id": "AC-001", "feature": "menu", "start": "/admin/menu"},
                            {"id": "AC-002", "feature": "kitchen-display", "start": "/kitchen"}],
    "demo": {"login_path": "/login", "accounts": [{"role": "admin", "email": "admin@demo.example"},
                                                   {"role": "kitchen", "email": "kitchen@demo.example"}]},
    "production_dependencies": ["email", "stripe"],
    "compliance": [{"rule": "Die 14 Hauptallergene zugänglich machen", "source": "Art. 9 LMIV"}],
    "integrations": {"connectable": ["Zertifizierte Kassensysteme mit API"]},
    "demo_facts": [{"field": "Impressum: Anschrift", "value": "Ottenser Hauptstraße 21, 22765 Hamburg"}],
    "locales": {"default": "de", "supported": ["de", "en"], "routing": "prefix"},
    "handover": {"support": {"name": "Urban Holding UG", "email": "support@example.com"}, "seconds_per_screen": 1},
}


def project(tmp_path: Path, kitchen_sees_same_screen: bool = True, **spec_changes) -> Path:
    p = tmp_path / "app"
    write_json(p / ".onecommand-spec.json", {**SPEC, **spec_changes})
    tour = p / ".onecommand" / "tour"
    visits = []
    for i, (account, role, path) in enumerate([(None, None, "/login"), ("admin@demo.example", "admin", "/dashboard"),
                                               ("admin@demo.example", "admin", "/admin/menu"),
                                               ("admin@demo.example", "admin", "/kitchen"),
                                               ("kitchen@demo.example", "kitchen", "/kitchen"),
                                               ("kitchen@demo.example", "kitchen", "/kitchen/bar")]):
        name = f"{i:03d}-shot.png"
        shade = 3 if (i == 4 and kitchen_sees_same_screen) else i          # /kitchen: same screen as the admin's
        png(tour / name, 288, 400, (40 * shade % 255, 120, 200))
        visits.append({"account": account, "role": role, "viewport": "desktop", "path": path, "status": 200, "screenshot": name})
    visits.append({"account": "admin@demo.example", "role": "admin", "viewport": "mobile", "path": "/dashboard",
                   "status": 200, "screenshot": "000-shot.png"})
    write_json(tour / "report.json", {"version": 1, "finished_at": "2026-12-05 03:00 UTC", "visits": visits})
    (p / ".env.example").write_text("DATABASE_URL=\nAUTH_SECRET=\nSTRIPE_SECRET_KEY=\nNODE_ENV=production\n")
    return p


def hand(*args: str):
    return py("handover.py", *args, timeout=900)


def test_checklist_covers_secrets_demo_logins_services_env_duties_and_demo_facts(tmp_path):
    p = project(tmp_path)
    r = hand("checklist", "--project-dir", str(p))
    assert r.returncode == 0, r.stdout
    text = (p / ".onecommand/handover/livegang-checkliste.md").read_text()
    for needle in ("# Livegang-Checkliste — Trattoria Luna", "Demo-Zugang admin@demo.example (Inhaber / Betriebsleitung)",
                   "Demo-Zugang kitchen@demo.example (Küche / Bar)", "SPF, DKIM und DMARC", "Stripe auf Live-Schlüssel",
                   "`AUTH_SECRET` gesetzt", "`STRIPE_SECRET_KEY` gesetzt", "Die 14 Hauptallergene zugänglich machen (Art. 9 LMIV)",
                   "Zertifizierte Kassensysteme mit API — eingerichtet oder bewusst weggelassen",
                   "**Impressum: Anschrift**: Ottenser Hauptstraße 21, 22765 Hamburg (Demo-Wert) ersetzt",
                   "Jede Sprache (de, en)", "Tägliche Sicherung"):
        assert needle in text, needle
    assert "NODE_ENV" not in text and "## Webseite" not in text        # a back-office app gets no website section
    manifest = json.loads((p / ".onecommand/handover/handover.json").read_text())
    assert manifest["parts"]["checklist"]["ok"] and "livegang-checkliste.md" in manifest["files"]


def test_website_checklist_has_seo_and_budget_and_english_texts(tmp_path):
    p = project(tmp_path, ui_language="en", blueprint={"id": "website", "scope": "website"},
                performance_budget={"lcp_ms": 2000, "cls": 0.05, "page_kb": 1200})
    assert hand("checklist", "--project-dir", str(p)).returncode == 0
    text = (p / ".onecommand/handover/go-live-checklist.md").read_text()
    assert "## Website" in text and "LCP ≤ 2000 ms" in text and "Search Console" in text


def test_manual_html_has_login_roles_and_one_screen_per_page_and_role(tmp_path):
    p = project(tmp_path)
    r = hand("manual", "--project-dir", str(p))
    html = (p / ".onecommand/handover/bedienhandbuch.html").read_text()
    # without Playwright in the project the HTML is written and the PDF step fails with a clear message
    assert r.returncode == 1 and "no PDF — Playwright or node missing" in r.stdout
    assert "<h1>Trattoria Luna</h1>" in html and "admin@demo.example" in html and "Rollen und Rechte" in html
    assert "Öffentliche Seiten" in html and "Bildschirme für Inhaber / Betriebsleitung" in html
    assert "Speisekarte mit Allergenen &amp; Zusatzstoffen" in html          # module name from the blueprint
    assert "Die 14 Hauptallergene nach LMIV" in html                          # what can be done on that screen
    kitchen = html.split("<h2>Bildschirme für Küche / Bar")[1]
    assert "/kitchen/bar" in kitchen and 'class="path">/kitchen<' not in kitchen   # pages the admin chapter shows are not repeated
    assert html.count('class="screen"') == 5 and "support@example.com" in html


def playwright_dir() -> Path | None:
    for candidate in (os.environ.get("OC_PLAYWRIGHT_PROJECT"), str(HOOKS.parent), "/opt/node-tools"):
        if candidate and any((Path(candidate) / "node_modules" / m / "package.json").exists()
                             for m in ("@playwright/test", "playwright")):
            return Path(candidate) / "node_modules"
    return None


def test_manual_pdf_with_real_chromium(tmp_path):
    modules = playwright_dir()
    if modules is None or shutil.which("node") is None:
        pytest.skip("Playwright (OC_PLAYWRIGHT_PROJECT) not available")
    p = project(tmp_path)
    (p / "node_modules").symlink_to(modules)
    r = hand("manual", "--project-dir", str(p))
    assert r.returncode == 0, r.stdout + r.stderr
    pdf = p / ".onecommand/handover/bedienhandbuch.pdf"
    assert pdf.read_bytes()[:5] == b"%PDF-" and pdf.stat().st_size > 5000


def test_video_from_the_screenshots_passes_video_check(tmp_path):
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("ffmpeg not installed")
    p = project(tmp_path)
    r = hand("video", "--project-dir", str(p))
    assert r.returncode == 0, r.stdout + r.stderr
    out = p / ".onecommand/handover"
    assert {"rundgang.mp4", "rundgang.webm", "rundgang.jpg", "rundgang.vtt"} <= {f.name for f in out.iterdir()}
    vtt = (out / "rundgang.vtt").read_text()
    assert vtt.startswith("WEBVTT") and "00:00:01.000 --> 00:00:02.000" in vtt and "(Küche / Bar)" in vtt
    hand("checklist", "--project-dir", str(p))
    c = hand("check", "--project-dir", str(p))
    assert c.returncode == 1 and "bedienhandbuch.pdf missing" in c.stdout and "rundgang" not in c.stdout


def test_check_requires_every_part_and_a_fresh_manual(tmp_path):
    p = project(tmp_path)
    r = hand("check", "--project-dir", str(p), "--no-video")
    assert r.returncode == 1 and "bedienhandbuch.pdf missing" in r.stdout and "livegang-checkliste.md missing" in r.stdout
    out = p / ".onecommand/handover"
    out.mkdir(parents=True, exist_ok=True)
    (out / "bedienhandbuch.pdf").write_bytes(b"%PDF-1.7\n" + b"0" * 2000)
    hand("checklist", "--project-dir", str(p))
    assert hand("check", "--project-dir", str(p), "--no-video").returncode == 0
    report = p / ".onecommand/tour/report.json"
    os.utime(report, (report.stat().st_mtime + 60, report.stat().st_mtime + 60))   # a newer tour ran
    r = hand("check", "--project-dir", str(p), "--no-video")
    assert r.returncode == 1 and "older than the latest UI tour" in r.stdout


def test_no_tour_and_non_web_builds(tmp_path):
    p = project(tmp_path)
    shutil.rmtree(p / ".onecommand" / "tour")
    r = hand("manual", "--project-dir", str(p))
    assert r.returncode == 1 and "run quality-gate.sh --stage tour first" in r.stdout
    write_json(p / ".onecommand-spec.json", {**SPEC, "app_type": "game"})
    assert hand("all", "--project-dir", str(p)).returncode == 3


def test_a_shared_route_that_looks_different_for_another_role_is_kept(tmp_path):
    p = project(tmp_path, kitchen_sees_same_screen=False)
    hand("manual", "--project-dir", str(p))
    html = (p / ".onecommand/handover/bedienhandbuch.html").read_text()
    kitchen = html.split("<h2>Bildschirme für Küche / Bar")[1]
    assert 'class="path">/kitchen<' in kitchen and html.count('class="screen"') == 6


def test_check_requires_a_video_newer_than_the_tour(tmp_path):
    p = project(tmp_path)
    out = p / ".onecommand/handover"
    out.mkdir(parents=True, exist_ok=True)
    (out / "bedienhandbuch.pdf").write_bytes(b"%PDF-1.7\n" + b"0" * 2000)
    (out / "rundgang.mp4").write_bytes(b"0" * 2000)
    hand("checklist", "--project-dir", str(p))
    report = p / ".onecommand/tour/report.json"
    later = (out / "rundgang.mp4").stat().st_mtime + 60
    os.utime(report, (later, later))
    os.utime(out / "bedienhandbuch.pdf", (later + 1, later + 1))
    r = hand("check", "--project-dir", str(p))
    assert r.returncode == 1 and "rundgang.mp4 is older than the latest UI tour" in r.stdout, r.stdout


@pytest.mark.parametrize("changes,code,needle", [
    ({"ui_language": "fr"}, 1, "set handover.language to \"de\" or \"en\""),
    ({"ui_language": "fr", "handover": {"language": "it"}}, 1, "handover.language 'it' is not supported"),
    ({"ui_language": "fr", "handover": {"language": "en"}}, 0, ""),
    ({"ui_language": "de-AT"}, 0, ""),
])
def test_handover_language_for_apps_in_other_languages(tmp_path, changes, code, needle):
    p = project(tmp_path, **changes)
    r = hand("checklist", "--project-dir", str(p))
    assert r.returncode == code and needle in r.stdout, r.stdout
    if code == 0:
        name = "go-live-checklist.md" if changes.get("handover", {}).get("language") == "en" else "livegang-checkliste.md"
        assert (p / ".onecommand/handover" / name).exists()
