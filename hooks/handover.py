#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-UrbanHolding-Proprietary
# Copyright (c) 2026 Urban Holding UG. All rights reserved. No AI training or TDM (Sec. 44b UrhG); see LICENSE.
"""OneCommand handover package for the end customer.

A build is delivered to a developer as ONECOMMAND-DELIVERY.md. The business that
will use the product needs something else: how do I log in, what can my staff do
on which screen, what has to happen before the site goes live? This script turns
what the gate already produced — the UI tour's screenshots and the spec — into a
package the customer can keep:

  .onecommand/handover/
    bedienhandbuch.pdf / user-manual.pdf    manual: login, roles, every screen with its screenshot and
                                            what can be done there (from the spec's modules), per role
    bedienhandbuch.html                     the same as HTML (source of the PDF)
    rundgang.mp4 / .webm / .jpg / .vtt      walkthrough video of the screenshots (hooks/video.py),
                                            chapter captions as WebVTT
    livegang-checkliste.md                  go-live checklist: domain, secrets, demo logins, services
                                            (production_dependencies), environment variables, legal
                                            duties with their source, integrations, demo facts,
                                            languages, website basics, operations
    handover.json                           manifest

Subcommands
-----------
manual     Build the manual (HTML → PDF via the project's Playwright/Chromium).
video      Build the walkthrough video (needs ffmpeg).
checklist  Write the go-live checklist.
all        All three.
check      Exit 0 only when the package is complete: PDF, video (video.py check) and checklist exist
           and match the latest tour.

Optional spec.handover: {"customer": "Trattoria Luna", "support": {"name": "…", "email": "…",
"phone": "…"}, "seconds_per_screen": 3.5, "max_screens": 30}

Exit codes: 0 ok · 1 failed / incomplete · 2 usage error · 3 not applicable (no UI tour for this build)
"""

from __future__ import annotations

import argparse
import hashlib
import html
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
COMPANY = "Urban Holding UG"

TEXT = {
    "de": {
        "manual": "Bedienhandbuch", "manual_file": "bedienhandbuch", "video_file": "rundgang",
        "checklist_file": "livegang-checkliste", "for": "für", "as_of": "Stand",
        "toc": "Inhalt", "login": "Anmelden", "roles": "Rollen und Rechte", "role": "Rolle", "can": "Darf",
        "public": "Öffentliche Seiten", "screens_of": "Bildschirme für", "what": "Was Sie hier tun können",
        "seen_by": "Sichtbar für", "anonymous": "Besucher ohne Anmeldung", "support": "Hilfe und Kontakt",
        "login_text": "Öffnen Sie {url} und melden Sie sich mit Ihrer E-Mail-Adresse und Ihrem Passwort an. "
                      "Die Zugänge in diesem Handbuch sind Demo-Zugänge; vor dem Livegang erhalten Sie Ihre eigenen.",
        "no_login": "Diese Anwendung braucht keine Anmeldung.",
        "demo_accounts": "Demo-Zugänge (nur bis zum Livegang)", "screens": "Bildschirme",
        "support_text": "Bei Fragen wenden Sie sich an:",
        "footer": f"Erstellt mit OneCommand · {COMPANY}",
        "chapter": "Kapitel", "page": "Seite",
    },
    "en": {
        "manual": "User manual", "manual_file": "user-manual", "video_file": "walkthrough",
        "checklist_file": "go-live-checklist", "for": "for", "as_of": "As of",
        "toc": "Contents", "login": "Signing in", "roles": "Roles and permissions", "role": "Role", "can": "Can",
        "public": "Public pages", "screens_of": "Screens for", "what": "What you can do here",
        "seen_by": "Visible to", "anonymous": "visitors without login", "support": "Help and contact",
        "login_text": "Open {url} and sign in with your e-mail address and password. The logins in this manual "
                      "are demo logins; you receive your own before going live.",
        "no_login": "This application needs no login.",
        "demo_accounts": "Demo logins (until go-live only)", "screens": "Screens",
        "support_text": "For questions contact:",
        "footer": f"Made with OneCommand · {COMPANY}",
        "chapter": "Chapter", "page": "Page",
    },
}

CSS = """
@page { size: A4; margin: 18mm 16mm 20mm; }
* { box-sizing: border-box; }
body { font-family: "Inter", "Helvetica Neue", Arial, sans-serif; color: #1b1d21; font-size: 10.5pt; line-height: 1.5; margin: 0; }
h1 { font-size: 30pt; line-height: 1.1; margin: 0 0 8mm; letter-spacing: -0.01em; }
h2 { font-size: 17pt; margin: 0 0 4mm; page-break-before: always; }
h3 { font-size: 12.5pt; margin: 7mm 0 2mm; }
.cover { height: 250mm; display: flex; flex-direction: column; justify-content: flex-end; border-left: 3mm solid #1b1d21; padding-left: 10mm; }
.cover .meta { color: #5b616b; font-size: 11pt; }
.toc ol { padding-left: 5mm; } .toc li { margin: 1mm 0; }
table { border-collapse: collapse; width: 100%; margin: 3mm 0 6mm; }
th, td { text-align: left; vertical-align: top; padding: 2mm 3mm; border-bottom: 0.3mm solid #d9dce1; }
th { font-weight: 600; color: #5b616b; font-size: 9pt; text-transform: uppercase; letter-spacing: 0.04em; }
.screen { page-break-inside: avoid; margin: 0 0 8mm; }
.shot { width: 100%; aspect-ratio: 16 / 10; overflow: hidden; border: 0.3mm solid #d9dce1; border-radius: 2mm; }
.shot img { width: 100%; display: block; }
.path { font-family: "SFMono-Regular", Menlo, monospace; font-size: 8.5pt; color: #5b616b; }
ul { margin: 1mm 0 0; padding-left: 5mm; }
.who { color: #5b616b; font-size: 9pt; margin-top: 1mm; }
footer { margin-top: 10mm; color: #8a9099; font-size: 8.5pt; }
"""

PDF_JS = r"""
import fs from 'node:fs';
const [, , htmlPath, pdfPath] = process.argv;
let chromium;
try { ({ chromium } = await import('@playwright/test')); } catch { ({ chromium } = await import('playwright')); }
const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  await page.goto('file://' + htmlPath, { waitUntil: 'load' });
  await page.pdf({ path: pdfPath, format: 'A4', printBackground: true, preferCSSPageSize: true,
                   displayHeaderFooter: true, headerTemplate: '<span></span>',
                   footerTemplate: '<div style="font-size:8px;width:100%;text-align:center;color:#8a9099"><span class="pageNumber"></span> / <span class="totalPages"></span></div>' });
} finally { await browser.close(); }
if (!fs.existsSync(pdfPath)) process.exit(1);
"""


def log(msg: str) -> None:
    print(f"[handover] {msg}", flush=True)


def load_json(path: Path, what: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError as exc:
        raise SystemExit(f"[handover] {what} is not valid JSON ({path}): {exc}") from None


HANDOVER_LANGS = ("de", "en")


def lang_of(spec: dict[str, Any]) -> tuple[str, str | None]:
    """Language of the handover package and an error when it cannot be decided. The package is written in
    German or English; an app in another language must say which of the two its customer reads."""
    handover = spec.get("handover") if isinstance(spec.get("handover"), dict) else {}
    chosen = str(handover.get("language") or "").lower()
    if chosen:
        if chosen in HANDOVER_LANGS:
            return chosen, None
        return "en", (f"handover.language '{chosen}' is not supported — the handover package is written in "
                      f"{' or '.join(HANDOVER_LANGS)}")
    ui = str(spec.get("ui_language") or "de").lower()
    base = ui.split("-")[0].split("_")[0]
    if base in HANDOVER_LANGS:
        return base, None
    return "en", (f"ui_language '{ui}' — the handover package is written in {' or '.join(HANDOVER_LANGS)}; set "
                  f"handover.language to \"de\" or \"en\" in the spec so the customer gets a manual they can read")


def import_hook(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class Context:
    def __init__(self, project: Path, spec_arg: str, tour_arg: str | None, out_arg: str | None):
        self.project = project
        spec_path = Path(spec_arg) if os.path.isabs(spec_arg) else project / spec_arg
        spec = load_json(spec_path, "spec")
        if spec is None:
            raise SystemExit(f"[handover] spec not found: {spec_path}")
        self.spec: dict[str, Any] = spec
        self.tour_dir = Path(tour_arg).resolve() if tour_arg else project / ".onecommand" / "tour"
        self.out = Path(out_arg).resolve() if out_arg else project / ".onecommand" / "handover"
        self.lang, self.lang_error = lang_of(spec)
        self.t = TEXT[self.lang]
        self.report = load_json(self.tour_dir / "report.json", "tour report") or {}
        self.handover = spec.get("handover") if isinstance(spec.get("handover"), dict) else {}

    @property
    def name(self) -> str:
        return str(self.handover.get("customer") or self.spec.get("project_name") or "App")

    def file(self, key: str, ext: str) -> Path:
        return self.out / f"{self.t[key]}.{ext}"


# ─── screens from the tour ────────────────────────────────────────────────────

def module_names(spec: dict[str, Any]) -> dict[str, str]:
    """Module id → readable name from the blueprints the spec was expanded from."""
    info = spec.get("blueprint") if isinstance(spec.get("blueprint"), dict) else {}
    if not info.get("id"):
        return {}
    try:
        bp = import_hook("oc_blueprint", "blueprint.py")
        names: dict[str, str] = {}
        for bid in [info["id"], *(info.get("with") or []), *(info.get("context") or [])]:
            data = bp.load(bid)
            for m in data.get("modules", []) + (data.get("website") or {}).get("modules", []):
                names.setdefault(m["id"], m["name"])
            for plat in (data.get("platforms") or {}).values():
                for m in plat.get("modules", []):
                    names.setdefault(m["id"], m["name"])
        return names
    except (SystemExit, Exception):  # a renamed or missing blueprint only costs the nice titles
        return {}


def path_title(path: str) -> str:
    parts = [p for p in path.strip("/").split("/") if p and not p.startswith("[")]
    if not parts:
        return "Start"
    return " › ".join(p.replace("-", " ").capitalize() for p in parts)


def page_modules(spec: dict[str, Any]) -> dict[str, list[str]]:
    """Page → module ids whose acceptance criteria start on that page."""
    result: dict[str, list[str]] = {}
    for c in spec.get("acceptance_criteria") or []:
        if isinstance(c, dict) and c.get("start") and c.get("feature"):
            mods = result.setdefault(str(c["start"]), [])
            if c["feature"] not in mods:
                mods.append(str(c["feature"]))
    return result


def role_names(spec: dict[str, Any]) -> dict[str, str]:
    return {str(r.get("id")): str(r.get("name") or r.get("id")) for r in spec.get("roles") or [] if isinstance(r, dict)}


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def screens(ctx: Context) -> list[dict[str, Any]]:
    """Desktop screenshots in manual order: anonymous pages, the first account's pages, then each other role's
    own pages and the shared pages that look different for them — every image exists on disk."""
    visits = [v for v in ctx.report.get("visits") or [] if v.get("screenshot") and v.get("viewport") == "desktop"
              and (ctx.tour_dir / v["screenshot"]).exists() and (v.get("status") in (None, 200))]
    if not visits:
        return []
    names = module_names(ctx.spec)
    by_page = page_modules(ctx.spec)
    features = ctx.spec.get("module_features") or {}
    rnames = role_names(ctx.spec)
    accounts = [v.get("account") for v in visits if v.get("account")]
    first = accounts[0] if accounts else None
    # A shared route is shown once — unless another role sees a different screen there (other menu, other
    # data, fewer buttons): then its screenshot goes into that role's chapter too.
    first_hashes: dict[str, set[str]] = {}
    for v in visits:
        if v.get("account") == first:
            first_hashes.setdefault(v.get("pattern") or v["path"], set()).add(file_hash(ctx.tour_dir / v["screenshot"]))
    ordered: list[dict[str, Any]] = []
    seen_keys: set[tuple[str | None, str]] = set()
    for v in visits:
        page = v.get("pattern") or v["path"]
        account = v.get("account")
        if account and account != first and page in first_hashes \
                and file_hash(ctx.tour_dir / v["screenshot"]) in first_hashes[page]:
            continue
        key = (v.get("role") or account, page)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        mods = by_page.get(page, []) or by_page.get(v["path"], [])
        title = " · ".join(names.get(m, m.replace("-", " ").capitalize()) for m in mods[:2]) or path_title(page)
        what = [f for m in mods for f in (features.get(m) or [])][:8]
        who = (rnames.get(v.get("role") or "", v.get("role") or "") if account else ctx.t["anonymous"])
        ordered.append({"file": ctx.tour_dir / v["screenshot"], "path": v["path"], "page": page, "title": title,
                        "what": what, "role": v.get("role"), "account": account, "who": who})
    limit = int(ctx.handover.get("max_screens") or 0)
    return ordered[:limit] if limit > 0 else ordered


# ─── manual ───────────────────────────────────────────────────────────────────

def manual_html(ctx: Context, shots: list[dict[str, Any]]) -> str:
    t, spec, e = ctx.t, ctx.spec, html.escape
    now = datetime.now().strftime("%d.%m.%Y" if ctx.lang == "de" else "%Y-%m-%d")
    demo = spec.get("demo") if isinstance(spec.get("demo"), dict) else {}
    accounts = [a for a in demo.get("accounts") or [] if isinstance(a, dict)]
    rnames = role_names(spec)
    chapters: list[tuple[str, list[dict[str, Any]]]] = []
    anon = [s for s in shots if not s["account"]]
    if anon:
        chapters.append((t["public"], anon))
    for role in unique([s["role"] or s["account"] for s in shots if s["account"]]):
        chapters.append((f"{t['screens_of']} {rnames.get(role, role)}", [s for s in shots if s["account"] and (s["role"] or s["account"]) == role]))
    sections = [t["login"]] + ([t["roles"]] if spec.get("roles") else []) + [c[0] for c in chapters]
    support = ctx.handover.get("support") if isinstance(ctx.handover.get("support"), dict) else {}
    if support:
        sections.append(t["support"])

    out = ["<!doctype html>", f'<html lang="{ctx.lang}"><head><meta charset="utf-8">',
           f"<title>{e(t['manual'])} — {e(ctx.name)}</title><style>{CSS}</style></head><body>",
           f'<section class="cover"><div class="meta">{e(t["manual"])}</div><h1>{e(ctx.name)}</h1>',
           f'<div class="meta">{e(t["as_of"])} {now} · {len(shots)} {e(t["screens"])}</div></section>',
           f'<section class="toc"><h2>{e(t["toc"])}</h2><ol>' + "".join(f"<li>{e(s)}</li>" for s in sections) + "</ol></section>",
           f"<section><h2>{e(t['login'])}</h2>"]
    login_path = demo.get("login_path")
    if login_path and accounts:
        out.append(f"<p>{e(t['login_text'].format(url=login_path))}</p>")
        out.append(f"<h3>{e(t['demo_accounts'])}</h3><table><tr><th>{e(t['role'])}</th><th>E-Mail</th></tr>")
        out += [f"<tr><td>{e(rnames.get(str(a.get('role')), str(a.get('role'))))}</td><td>{e(str(a.get('email', '')))}</td></tr>"
                for a in accounts]
        out.append("</table>")
    else:
        out.append(f"<p>{e(t['no_login'])}</p>")
    out.append("</section>")
    if spec.get("roles"):
        out.append(f"<section><h2>{e(t['roles'])}</h2><table><tr><th>{e(t['role'])}</th><th>{e(t['can'])}</th></tr>")
        out += [f"<tr><td>{e(str(r.get('name', r.get('id'))))}</td><td>{e(str(r.get('can', '')))}</td></tr>"
                for r in spec["roles"] if isinstance(r, dict)]
        out.append("</table></section>")
    for title, items in chapters:
        out.append(f"<section><h2>{e(title)}</h2>")
        for s in items:
            rel = os.path.relpath(s["file"], ctx.out)
            out.append(f'<div class="screen"><h3>{e(s["title"])}</h3><div class="path">{e(s["path"])}</div>'
                       f'<div class="shot"><img src="{e(rel)}" alt="{e(s["title"])}"></div>')
            if s["what"]:
                out.append(f"<p><strong>{e(t['what'])}:</strong></p><ul>" + "".join(f"<li>{e(w)}</li>" for w in s["what"]) + "</ul>")
            out.append(f'<div class="who">{e(t["seen_by"])}: {e(s["who"])}</div></div>')
        out.append("</section>")
    if support:
        out.append(f"<section><h2>{e(t['support'])}</h2><p>{e(t['support_text'])}</p><p>"
                   + "<br>".join(e(str(support[k])) for k in ("name", "email", "phone") if support.get(k)) + "</p></section>")
    out.append(f"<footer>{e(t['footer'])}</footer></body></html>")
    return "\n".join(out)


def unique(items: list[Any]) -> list[Any]:
    seen, out = set(), []
    for i in items:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def has_playwright(project: Path) -> bool:
    return any((project / "node_modules" / n / "package.json").exists() for n in ("@playwright/test", "playwright"))


def build_manual(ctx: Context) -> tuple[bool, str]:
    shots = screens(ctx)
    if not shots:
        return False, f"no desktop screenshots in {ctx.tour_dir}/report.json — run quality-gate.sh --stage tour first"
    ctx.out.mkdir(parents=True, exist_ok=True)
    html_path = ctx.file("manual_file", "html")
    html_path.write_text(manual_html(ctx, shots), encoding="utf-8")
    pdf_path = ctx.file("manual_file", "pdf")
    pdf_path.unlink(missing_ok=True)
    if not shutil.which("node") or not has_playwright(ctx.project):
        return False, f"{html_path.name} written, but no PDF — Playwright or node missing in the project"
    script = ctx.out / "pdf.mjs"
    script.write_text(PDF_JS, encoding="utf-8")
    try:
        proc = subprocess.run(["node", str(script), str(html_path), str(pdf_path)], cwd=ctx.project,
                              capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return False, "PDF rendering timed out after 600s"
    finally:
        script.unlink(missing_ok=True)
    if proc.returncode != 0 or not pdf_path.exists() or pdf_path.stat().st_size < 1000:
        return False, f"PDF rendering failed: {(proc.stderr or proc.stdout).strip()[-800:]}"
    return True, f"{pdf_path.name}: {len(shots)} screens, {pdf_path.stat().st_size // 1024} KB"


# ─── video ────────────────────────────────────────────────────────────────────

def vtt_time(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, rest = divmod(ms, 3600_000)
    m, rest = divmod(rest, 60_000)
    s, ms = divmod(rest, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def build_video(ctx: Context) -> tuple[bool, str]:
    shots = screens(ctx)
    if not shots:
        return False, f"no desktop screenshots in {ctx.tour_dir}/report.json — run quality-gate.sh --stage tour first"
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        return False, "ffmpeg/ffprobe not installed — no walkthrough video"
    per = float(ctx.handover.get("seconds_per_screen") or 3.5)
    limit = int(ctx.handover.get("max_screens") or 30)
    shots = shots[:limit]
    ctx.out.mkdir(parents=True, exist_ok=True)
    name = ctx.t["video_file"]
    with tempfile.TemporaryDirectory(prefix="oc-handover-") as tmp:
        work = Path(tmp)
        clips = []
        for i, s in enumerate(shots):
            # The first screen of a full-page screenshot (16:9 from the top), not its middle.
            frame = work / f"{i:03d}.png"
            proc = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(s["file"]), "-vf",
                                   "crop=iw:min(ih\\,iw*9/16):0:0", "-frames:v", "1", str(frame)],
                                  capture_output=True, text=True)
            if proc.returncode != 0 or not frame.exists():
                return False, f"could not prepare {s['file'].name}: {proc.stderr.strip()[-300:]}"
            clips.append({"src": str(frame), "duration": per, "zoom": 1.04})
        plan = {"outputs": [{"name": name, "width": 1280, "height": 720, "fps": 25, "muted": True, "fade": 0.4,
                             "max_kb": int(ctx.handover.get("video_max_kb") or 20000), "formats": ["mp4", "webm"],
                             "poster": True, "clips": clips}]}
        plan_path = work / "plan.json"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        render_dir = work / "out"
        proc = subprocess.run([sys.executable, str(HERE / "video.py"), "render", "--plan", str(plan_path),
                               "--root", str(work), "--out-dir", str(render_dir)], capture_output=True, text=True, timeout=1800)
        if proc.returncode != 0:
            return False, f"video.py render failed: {(proc.stdout + proc.stderr).strip()[-800:]}"
        for f in render_dir.iterdir():
            target = ctx.out / ("video-manifest.json" if f.name == "videos.json" else f.name)
            shutil.copy2(f, target)
    cues = ["WEBVTT", ""]
    for i, s in enumerate(shots):
        cues += [str(i + 1), f"{vtt_time(i * per)} --> {vtt_time((i + 1) * per)}", f"{s['title']} ({s['who']})", ""]
    (ctx.out / f"{name}.vtt").write_text("\n".join(cues), encoding="utf-8")
    mp4 = ctx.out / f"{name}.mp4"
    return True, f"{mp4.name}: {len(shots)} screens × {per:g} s, {mp4.stat().st_size // 1024} KB, chapters in {name}.vtt"


# ─── checklist ────────────────────────────────────────────────────────────────

SERVICE_ITEMS = {
    "de": {
        "email": ["E-Mail-Versand über den eigenen SMTP-Dienst des Kunden eingerichtet (Absender-Domain)",
                  "SPF, DKIM und DMARC für die Absender-Domain gesetzt; Testmail landet nicht im Spam"],
        "stripe": ["Stripe auf Live-Schlüssel umgestellt (STRIPE_SECRET_KEY, Publishable Key) — Testmodus aus",
                   "Stripe-Webhook auf die Produktions-URL eingerichtet, Webhook-Secret gesetzt, Testzahlung mit echter Karte und Erstattung"],
        "sms": ["SMS-Anbieter mit Live-Zugang, Absendername registriert, Test-SMS an eigene Nummer"],
        "sentry": ["Fehler-Tracking mit Produktions-DSN aktiv"],
    },
    "en": {
        "email": ["E-mail sending through the customer's own SMTP service (sender domain)",
                  "SPF, DKIM and DMARC set for the sender domain; a test mail does not land in spam"],
        "stripe": ["Stripe switched to live keys (STRIPE_SECRET_KEY, publishable key) — test mode off",
                   "Stripe webhook on the production URL with its secret; test payment with a real card and refund"],
        "sms": ["SMS provider with live access, sender name registered, test SMS to own number"],
        "sentry": ["Error tracking active with the production DSN"],
    },
}

CHECK_TEXT = {
    "de": {
        "title": "Livegang-Checkliste", "intro": "Erst live schalten, wenn jede Zeile abgehakt ist. "
        "Eine Zeile, die bewusst nicht gilt, wird mit Begründung durchgestrichen.",
        "domain": "Domain und Hosting", "secrets": "Zugänge und Geheimnisse", "services": "Dienste",
        "env": "Umgebungsvariablen in Produktion", "data": "Daten und Sicherung", "legal": "Rechtliches",
        "integrations": "Anbindungen", "demo": "Demo-Werte ersetzen", "languages": "Sprachen",
        "website": "Webseite", "ops": "Betrieb und Übergabe",
        "d1": "Domain verbunden, HTTPS aktiv, Weiterleitung von http und www auf die Hauptadresse",
        "d2": "APP_URL bzw. NEXTAUTH_URL/AUTH_URL zeigen auf die Produktionsdomain",
        "s1": "Neue, starke Secrets in Produktion — nicht die Werte aus .env oder der Entwicklung",
        "s2": "Demo-Zugang {email} ({role}) gelöscht oder Passwort geändert",
        "s3": "Eigene Konten für den Kunden und sein Team angelegt, Rollen geprüft",
        "e1": "{var} gesetzt",
        "b1": "Datenbank-Migrationen auf Produktion ausgeführt; Demo-Daten nicht in Produktion geladen",
        "b2": "Tägliche Sicherung eingerichtet und eine Wiederherstellung einmal getestet",
        "l1": "Impressum mit echten Angaben (Name, Anschrift, Kontakt, Register, USt-IdNr.)",
        "l2": "Datenschutzerklärung nennt alle Dienste (Hosting, E-Mail, Zahlung, Karten, Analyse)",
        "l3": "Einwilligungsbanner nur, wenn Tracking oder externe Inhalte geladen werden — Ablehnen gleichwertig",
        "l4": "Auftragsverarbeitungsverträge mit Hoster und Diensten abgeschlossen",
        "lr": "{rule} ({source})",
        "i1": "{item} — eingerichtet oder bewusst weggelassen",
        "dm": "**{field}**: {value} (Demo-Wert) ersetzt",
        "g1": "Jede Sprache ({langs}) einmal komplett durchgeklickt, Sprachumschalter führt auf dieselbe Seite",
        "g2": "hreflang-Links zeigen auf die Produktionsdomain",
        "w1": "sitemap.xml und robots.txt erreichbar, robots.txt sperrt die Seite nicht für Suchmaschinen (kein `Disallow: /` unter `User-agent: *`; die Sperre für KI-Trainingscrawler bleibt bewusst drin)",
        "w2": "Seite in der Google Search Console angemeldet, Sitemap eingereicht",
        "w3": "Google-Unternehmensprofil mit denselben Daten wie die Webseite (Öffnungszeiten, Telefon, Adresse)",
        "w4": "Ladezeit auf der Produktionsdomain im Budget (LCP ≤ {lcp} ms, CLS ≤ {cls}, Seite ≤ {kb} KB)",
        "o1": "Erreichbarkeits-Monitoring mit Alarm an eine Person, die reagieren kann",
        "o2": "Fehler-Logging aktiv; Server-Logs ohne Passwörter und personenbezogene Daten",
        "o3": "Bedienhandbuch und Rundgang-Video an den Kunden übergeben",
        "o4": "Ansprechpartner und Reaktionszeit für Störungen vereinbart",
        "footer": f"*OneCommand · Livegang-Checkliste · {COMPANY}*",
    },
    "en": {
        "title": "Go-live checklist", "intro": "Go live only when every line is ticked. A line that deliberately "
        "does not apply is struck through with a reason.",
        "domain": "Domain and hosting", "secrets": "Logins and secrets", "services": "Services",
        "env": "Environment variables in production", "data": "Data and backup", "legal": "Legal",
        "integrations": "Integrations", "demo": "Replace demo values", "languages": "Languages",
        "website": "Website", "ops": "Operations and handover",
        "d1": "Domain connected, HTTPS active, http and www redirect to the main address",
        "d2": "APP_URL or NEXTAUTH_URL/AUTH_URL point to the production domain",
        "s1": "New strong secrets in production — not the values from .env or development",
        "s2": "Demo login {email} ({role}) deleted or password changed",
        "s3": "Own accounts for the customer and the team created, roles checked",
        "e1": "{var} set",
        "b1": "Database migrations run on production; demo data not loaded in production",
        "b2": "Daily backup set up and a restore tested once",
        "l1": "Legal notice with real details (name, address, contact, register, VAT ID)",
        "l2": "Privacy policy names every service (hosting, e-mail, payment, maps, analytics)",
        "l3": "Consent banner only when tracking or external content loads — rejecting as easy as accepting",
        "l4": "Data processing agreements signed with the host and services",
        "lr": "{rule} ({source})",
        "i1": "{item} — set up or deliberately left out",
        "dm": "**{field}**: {value} (demo value) replaced",
        "g1": "Every language ({langs}) clicked through once, the language switch leads to the same page",
        "g2": "hreflang links point to the production domain",
        "w1": "sitemap.xml and robots.txt reachable, robots.txt does not block the site for search engines (no `Disallow: /` under `User-agent: *`; the block for AI training crawlers stays on purpose)",
        "w2": "Site added to Google Search Console, sitemap submitted",
        "w3": "Google Business Profile has the same data as the website (hours, phone, address)",
        "w4": "Load time on the production domain within budget (LCP ≤ {lcp} ms, CLS ≤ {cls}, page ≤ {kb} KB)",
        "o1": "Uptime monitoring alerting a person who can react",
        "o2": "Error logging active; server logs without passwords or personal data",
        "o3": "User manual and walkthrough video handed to the customer",
        "o4": "Contact and response time for incidents agreed",
        "footer": f"*OneCommand · Go-live checklist · {COMPANY}*",
    },
}

SKIP_ENV = re.compile(r"^(NODE_ENV|PORT|HOSTNAME|NEXT_TELEMETRY_DISABLED|ONECOMMAND_.*|CI|SEED_MODE)$")


def env_vars(project: Path) -> list[str]:
    for name in (".env.example", ".env.sample", ".env.template"):
        f = project / name
        if f.exists():
            keys = []
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=", line)
                if m and not SKIP_ENV.match(m.group(1)) and m.group(1) not in keys:
                    keys.append(m.group(1))
            return keys
    return []


def checklist_md(ctx: Context) -> str:
    spec, lang = ctx.spec, ctx.lang
    c = CHECK_TEXT[lang]
    rnames = role_names(spec)
    lines = [f"# {c['title']} — {ctx.name}", "", c["intro"], ""]

    def section(title: str, items: list[str]) -> None:
        if items:
            lines.extend([f"## {title}", ""] + [f"- [ ] {i}" for i in items] + [""])

    section(c["domain"], [c["d1"], c["d2"]])
    demo = spec.get("demo") if isinstance(spec.get("demo"), dict) else {}
    accounts = [a for a in demo.get("accounts") or [] if isinstance(a, dict)]
    section(c["secrets"], [c["s1"]] + [c["s2"].format(email=a.get("email", "?"), role=rnames.get(str(a.get("role")), a.get("role")))
                                       for a in accounts] + ([c["s3"]] if accounts else []))
    deps = [str(d).lower() for d in spec.get("production_dependencies") or []]
    service_items: list[str] = []
    for d in deps:
        service_items += SERVICE_ITEMS[lang].get(d, [f"{d}: {'Produktionszugang eingerichtet und getestet' if lang == 'de' else 'production access set up and tested'}"])
    section(c["services"], service_items)
    section(c["env"], [c["e1"].format(var=f"`{v}`") for v in env_vars(ctx.project)])
    section(c["data"], [c["b1"], c["b2"]])
    legal = [c["l1"], c["l2"], c["l3"], c["l4"]]
    legal += [c["lr"].format(rule=r["rule"], source=r["source"]) for r in spec.get("compliance") or []
              if isinstance(r, dict) and r.get("rule") and r.get("source")]
    section(c["legal"], legal)
    integ = (spec.get("integrations") or {}).get("connectable") or []
    section(c["integrations"], [c["i1"].format(item=i) for i in integ])
    section(c["demo"], [c["dm"].format(field=f.get("field", "?"), value=f.get("value", "?"))
                        for f in spec.get("demo_facts") or [] if isinstance(f, dict)])
    loc = spec.get("locales") if isinstance(spec.get("locales"), dict) else None
    if loc and loc.get("supported"):
        section(c["languages"], [c["g1"].format(langs=", ".join(loc["supported"]))]
                + ([c["g2"]] if loc.get("routing", "prefix") == "prefix" else []))
    scope = (spec.get("blueprint") or {}).get("scope")
    if scope == "website" or isinstance(spec.get("wordpress"), dict):
        web = [c["w1"], c["w2"], c["w3"]]
        budget = spec.get("performance_budget")
        if isinstance(budget, dict) and budget:
            web.append(c["w4"].format(lcp=budget.get("lcp_ms", "—"), cls=budget.get("cls", "—"), kb=budget.get("page_kb", "—")))
        section(c["website"], web)
    section(c["ops"], [c["o1"], c["o2"], c["o3"], c["o4"]])
    lines += ["---", c["footer"]]
    return "\n".join(lines) + "\n"


def build_checklist(ctx: Context) -> tuple[bool, str]:
    ctx.out.mkdir(parents=True, exist_ok=True)
    path = ctx.file("checklist_file", "md")
    text = checklist_md(ctx)
    path.write_text(text, encoding="utf-8")
    return True, f"{path.name}: {text.count('- [ ] ')} items"


# ─── commands ─────────────────────────────────────────────────────────────────

def applicable(ctx: Context) -> bool:
    return ctx.spec.get("app_type") not in ("game", "os") and "web" in (ctx.spec.get("build_targets") or ["web"])


def write_manifest(ctx: Context, results: dict[str, tuple[bool, str]]) -> None:
    manifest_path = ctx.out / "handover.json"
    manifest = load_json(manifest_path, "handover manifest") or {}
    manifest.update({"version": 1, "project": ctx.name, "language": ctx.lang,
                     "tour_finished_at": ctx.report.get("finished_at"),
                     "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    parts = manifest.setdefault("parts", {})
    for part, (ok, message) in results.items():
        parts[part] = {"ok": ok, "message": message}
    manifest["files"] = sorted(p.name for p in ctx.out.iterdir() if p.is_file() and p.name != "handover.json")
    ctx.out.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run_parts(args: argparse.Namespace, parts: list[str]) -> int:
    ctx = Context(Path(args.project_dir).resolve(), args.spec, args.tour_dir, args.out)
    if not applicable(ctx):
        log("not a web build — no handover package (games and OS builds deliver through their agents)")
        return 3
    if ctx.lang_error:
        print(f"  ✗ {ctx.lang_error}")
        return 1
    builders = {"manual": build_manual, "video": build_video, "checklist": build_checklist}
    results: dict[str, tuple[bool, str]] = {}
    for part in parts:
        ok, message = builders[part](ctx)
        results[part] = (ok, message)
        print(f"  {'✓' if ok else '✗'} {part}: {message}")
    write_manifest(ctx, results)
    failed = [p for p, (ok, _) in results.items() if not ok]
    if failed:
        log(f"error: {', '.join(failed)} not built — {ctx.out}")
        return 1
    log(f"handover package ready — {ctx.out}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    ctx = Context(Path(args.project_dir).resolve(), args.spec, args.tour_dir, args.out)
    if not applicable(ctx):
        log("not a web build — not applicable")
        return 3
    if ctx.lang_error:
        print(f"  ✗ {ctx.lang_error}")
        return 1
    problems: list[str] = []
    pdf = ctx.file("manual_file", "pdf")
    if not pdf.exists() or pdf.stat().st_size < 1000:
        problems.append(f"{pdf.name} missing — handover.py manual")
    elif (ctx.tour_dir / "report.json").exists() and pdf.stat().st_mtime < (ctx.tour_dir / "report.json").stat().st_mtime:
        problems.append(f"{pdf.name} is older than the latest UI tour — rebuild it (handover.py manual)")
    video = ctx.out / f"{ctx.t['video_file']}.mp4"
    if args.no_video:
        pass
    elif not video.exists():
        problems.append(f"{video.name} missing — handover.py video")
    elif (ctx.tour_dir / "report.json").exists() and video.stat().st_mtime < (ctx.tour_dir / "report.json").stat().st_mtime:
        problems.append(f"{video.name} is older than the latest UI tour — rebuild it (handover.py video)")
    else:
        with tempfile.TemporaryDirectory(prefix="oc-handover-check-") as tmp:
            # video.py check reads videos.json next to the files
            for f in ctx.out.glob(f"{ctx.t['video_file']}.*"):
                shutil.copy2(f, Path(tmp) / f.name)
            if (ctx.out / "video-manifest.json").exists():
                shutil.copy2(ctx.out / "video-manifest.json", Path(tmp) / "videos.json")
            proc = subprocess.run([sys.executable, str(HERE / "video.py"), "check", tmp], capture_output=True, text=True)
            if proc.returncode != 0:
                problems.append(f"{video.name} fails video.py check: {(proc.stdout + proc.stderr).strip()[-400:]}")
    checklist = ctx.file("checklist_file", "md")
    if not checklist.exists():
        problems.append(f"{checklist.name} missing — handover.py checklist")
    for p in problems:
        print(f"  ✗ {p}")
    if problems:
        log(f"handover package incomplete — {len(problems)} problem(s)")
        return 1
    log(f"handover package complete — {ctx.out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, help_text in (("manual", "user manual as PDF from the tour screenshots"),
                            ("video", "walkthrough video from the tour screenshots"),
                            ("checklist", "go-live checklist"), ("all", "manual, video and checklist"),
                            ("check", "is the handover package complete?")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--project-dir", default=".")
        p.add_argument("--spec", default=".onecommand-spec.json")
        p.add_argument("--tour-dir", help="UI tour output (default <project>/.onecommand/tour)")
        p.add_argument("--out", help="output directory (default <project>/.onecommand/handover)")
        if name == "check":
            p.add_argument("--no-video", action="store_true", help="accept a package without video (no ffmpeg on the host)")
    args = ap.parse_args(argv)
    if args.cmd == "check":
        return cmd_check(args)
    parts = ["manual", "video", "checklist"] if args.cmd == "all" else [args.cmd]
    try:
        return run_parts(args, parts)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
