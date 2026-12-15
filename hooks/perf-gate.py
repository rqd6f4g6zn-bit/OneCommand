#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-UrbanHolding-Proprietary
# Copyright (c) 2026 Urban Holding UG. All rights reserved. No AI training or TDM (Sec. 44b UrhG); see LICENSE.
"""OneCommand performance gate — measured like Google measures a phone visit.

The UI tour checks LCP, CLS and page weight on desktop (10 Mbit/s, 40 ms). Search ranking and most visitors
use a phone: a mid-range CPU and a mobile line. A real website build passed the desktop budget with a
1.1 MB hero image and 600 KB of JavaScript that a phone needs seven seconds for. This gate measures that
visit and says what to fix.

What it does (stage "tour" of quality-gate.sh, and wp-gate.py for WordPress sites):
  1. starts the production build (fresh secrets, NODE_ENV=production) — or uses --base-url,
  2. loads every measured page in a fresh browser context — no cache, a 412×823 phone, 4× slower CPU,
     150 ms round trip and 1.6 Mbit/s (Lighthouse's mobile profile),
  3. measures FCP, LCP, CLS, TBT (long tasks after FCP), requests, and the bytes per type
     (JavaScript, CSS, fonts, images, documents; videos have their own budget in spec.media.videos),
  4. compares them with spec.performance_budget.mobile — a violation fails the gate,
  5. audits what costs time and names the fix: oversized or old-format images, a lazy-loaded LCP image,
     uncompressed text, static files without a long cache, blocking scripts in <head>, third-party hosts,
  6. runs Lighthouse on the first pages when spec.performance_budget.lighthouse sets category minimums,
  7. writes .onecommand/perf/report.json and report.md (the delivery report quotes the table).

Budget (spec.performance_budget; lcp_ms, cls and page_kb at the top level stay the tour's desktop budget):
  "mobile":     {"lcp_ms": 4000, "fcp_ms": 2500, "cls": 0.1, "tbt_ms": 600, "js_kb": 450, "css_kb": 120,
                 "font_kb": 250, "image_kb": 1200, "page_kb": 2000, "requests": 90}
  "lighthouse": {"performance": 80, "accessibility": 90, "best-practices": 90, "seo": 90}
  "pages":      ["/", "/preise"]   (default: the spec's static pages, public first, at most "max_pages")
  "max_pages":  8

Subcommands
-----------
validate   Check spec.performance_budget (Phase 1).
defaults   Print the default budget for a tier and kind (spec-analyzer writes it into the spec).
run        Measure (quality gate stage "tour").

Exit codes: 0 ok · 1 budget violated or problem · 2 usage error · 3 not applicable (no budget / not a web app)
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HOOKS = Path(__file__).resolve().parent

_spec = importlib.util.spec_from_file_location("oc_ui_tour", HOOKS / "ui-tour.py")
tour = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tour)  # type: ignore[union-attr]

# Keys of spec.performance_budget.mobile, with the unit used in messages.
MOBILE_KEYS = {
    "lcp_ms": ("LCP", "ms"), "fcp_ms": ("FCP", "ms"), "cls": ("CLS", ""), "tbt_ms": ("TBT", "ms"),
    "js_kb": ("JavaScript", "KB"), "css_kb": ("CSS", "KB"), "font_kb": ("fonts", "KB"),
    "image_kb": ("images", "KB"), "page_kb": ("page weight", "KB"), "requests": ("requests", ""),
}
LIGHTHOUSE_CATEGORIES = ("performance", "accessibility", "best-practices", "seo")
TOP_KEYS = {"lcp_ms", "cls", "page_kb", "mobile", "lighthouse", "pages", "max_pages"}

# Defaults: "needs improvement" ends at LCP 4 s / CLS 0.25 / TBT 600 ms (web.dev); the website tiers aim at "good".
DEFAULT_MOBILE = {
    "app": {"lcp_ms": 4000, "fcp_ms": 3000, "cls": 0.1, "tbt_ms": 600, "js_kb": 500, "css_kb": 150,
            "font_kb": 250, "image_kb": 1200, "page_kb": 2500, "requests": 100},
    "website": {"lcp_ms": 3000, "fcp_ms": 2000, "cls": 0.1, "tbt_ms": 300, "js_kb": 300, "css_kb": 100,
                "font_kb": 200, "image_kb": 1000, "page_kb": 1800, "requests": 70},
}
TIER_FACTOR = {"mvp": 1.0, "pro": 1.0, "enterprise": 0.8}
DEFAULT_LIGHTHOUSE = {
    "pro": {"performance": 80, "accessibility": 95, "best-practices": 95, "seo": 95},
    "enterprise": {"performance": 90, "accessibility": 95, "best-practices": 95, "seo": 100},
}
DESKTOP_DEFAULT = {"website": {"lcp_ms": 2500, "cls": 0.1, "page_kb": 1500},
                   "app": {"lcp_ms": 2500, "cls": 0.1, "page_kb": 2000}}

# Lighthouse's mobile profile (moto g power, simulated slow 4G).
PHONE = {"width": 412, "height": 823, "dpr": 1.75,
         "ua": "Mozilla/5.0 (Linux; Android 11; moto g power (2022)) AppleWebKit/537.36 (KHTML, like Gecko) "
               "Chrome/130.0.0.0 Mobile Safari/537.36"}
NETWORK = {"latency": 150, "down_kbps": 1638.4, "up_kbps": 750}
CPU_SLOWDOWN = 4

# Fix hints, by finding kind. The report names the fix next to each finding.
FIXES = {
    "oversized-image": "serve the image at the size it is shown (srcset/sizes, next/image, an image CDN step in the build)",
    "image-format": "encode as AVIF or WebP (sharp/squoosh in the build, <picture> with a JPEG fallback)",
    "lazy-lcp": "the LCP image must not be lazy: remove loading=\"lazy\", add fetchpriority=\"high\" (next/image: priority)",
    "uncompressed": "turn on gzip/brotli for HTML, CSS, JS, JSON and SVG (Next.js does it by default; nginx: gzip on / brotli on)",
    "no-cache": "hashed static files get Cache-Control: public, max-age=31536000, immutable",
    "blocking-script": "add defer or type=module, or move the script to the end of <body>",
    "third-party": "self-host the file (fonts, scripts) — every third-party host costs a connection and sends the visitor's IP",
    "big-js": "split the bundle: dynamic import() for heavy components (charts, editors, 3D, maps), drop unused libraries",
    "big-font": "subset the font (latin), use WOFF2, at most 2 families and 4 weights, font-display: swap",
    "slow-lcp": "make the LCP element part of the first HTML (no client-only rendering), preload its image, shrink it",
    "layout-shift": "give images, videos, embeds and ad slots width/height or aspect-ratio; reserve space for late content",
    "long-tasks": "less JavaScript on load: defer non-critical widgets, avoid hydration of static sections, move work to a worker",
}


def log(msg: str) -> None:
    print(f"[perf] {msg}", flush=True)


def load_spec(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"[perf] spec not found: {path}") from None
    except ValueError as exc:
        raise SystemExit(f"[perf] spec is not valid JSON ({path}): {exc}") from None


def is_website(spec: dict[str, Any]) -> bool:
    bp = spec.get("blueprint") if isinstance(spec.get("blueprint"), dict) else {}
    return (isinstance(spec.get("wordpress"), dict) or bp.get("id") == "website"
            or str(spec.get("app_type", "")).lower() in ("website", "landing-page", "marketing-site"))


def defaults(tier: str, kind: str) -> dict[str, Any]:
    """The budget spec-analyzer writes when the prompt names none."""
    factor = TIER_FACTOR.get(tier, 1.0)
    mobile = {}
    for key, value in DEFAULT_MOBILE[kind].items():
        if key == "cls":
            mobile[key] = round(value * (0.5 if tier == "enterprise" else 1.0), 3)
        else:
            mobile[key] = int(round(value * factor))
    budget: dict[str, Any] = dict(DESKTOP_DEFAULT[kind])
    if tier == "enterprise":
        budget.update({"lcp_ms": 2000, "cls": 0.05, "page_kb": int(budget["page_kb"] * 0.8)})
    budget["mobile"] = mobile
    if kind == "website" and tier in DEFAULT_LIGHTHOUSE:
        budget["lighthouse"] = dict(DEFAULT_LIGHTHOUSE[tier])
    elif kind == "app" and tier == "enterprise":
        budget["lighthouse"] = {"performance": 80, "accessibility": 95, "best-practices": 95, "seo": 90}
    return budget


def mobile_budget(budget: dict[str, Any], spec: dict[str, Any]) -> dict[str, float]:
    """The budget the phone visit is checked against: spec values over the defaults for its kind."""
    base = dict(DEFAULT_MOBILE["website" if is_website(spec) else "app"])
    base.update({k: v for k, v in (budget.get("mobile") or {}).items() if k in MOBILE_KEYS})
    return base


# ─── validate ─────────────────────────────────────────────────────────────────

def validate(spec: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    budget = spec.get("performance_budget")
    if budget is None:
        return errors
    if not isinstance(budget, dict) or not budget:
        return ["performance_budget must be an object, e.g. " + json.dumps(defaults("pro", "website"))]
    unknown = sorted(set(budget) - TOP_KEYS)
    if unknown:
        errors.append(f"performance_budget: unknown key(s) {', '.join(unknown)} — allowed: {', '.join(sorted(TOP_KEYS))}")
    for key in ("lcp_ms", "cls", "page_kb"):
        if key in budget and (not isinstance(budget[key], (int, float)) or isinstance(budget[key], bool) or budget[key] < 0):
            errors.append(f"performance_budget.{key} must be a non-negative number")
    mobile = budget.get("mobile")
    if mobile is not None:
        if not isinstance(mobile, dict):
            errors.append("performance_budget.mobile must be an object (" + ", ".join(MOBILE_KEYS) + ")")
        else:
            for key, value in mobile.items():
                if key not in MOBILE_KEYS:
                    errors.append(f"performance_budget.mobile.{key} is unknown — allowed: {', '.join(MOBILE_KEYS)}")
                elif not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
                    errors.append(f"performance_budget.mobile.{key} must be a non-negative number")
    lh = budget.get("lighthouse")
    if lh is not None:
        if not isinstance(lh, dict) or not lh:
            errors.append("performance_budget.lighthouse must map categories to minimum scores, e.g. "
                          "{\"performance\": 90, \"seo\": 95}")
        else:
            for key, value in lh.items():
                if key not in LIGHTHOUSE_CATEGORIES:
                    errors.append(f"performance_budget.lighthouse.{key} is unknown — allowed: {', '.join(LIGHTHOUSE_CATEGORIES)}")
                elif not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 <= value <= 100:
                    errors.append(f"performance_budget.lighthouse.{key} must be a score from 0 to 100")
    pages = budget.get("pages")
    if pages is not None:
        if not isinstance(pages, list) or not pages or not all(isinstance(p, str) and p.startswith("/") for p in pages):
            errors.append("performance_budget.pages must be a non-empty list of paths (\"/\", \"/preise\")")
        elif any(tour.is_dynamic(p) for p in pages):
            errors.append("performance_budget.pages must be concrete paths, not patterns like /produkte/[slug] — "
                          "name one real page (\"/produkte/espresso-tasse\")")
    max_pages = budget.get("max_pages")
    if max_pages is not None and (not isinstance(max_pages, int) or isinstance(max_pages, bool) or max_pages < 1):
        errors.append("performance_budget.max_pages must be a positive integer")
    return errors


def cmd_validate(args: argparse.Namespace) -> int:
    spec = load_spec(Path(args.spec))
    if not tour.applicable(spec):
        log("not a web app — no performance gate")
        return 3
    if spec.get("performance_budget") is None:
        log("spec has no performance_budget — not applicable (spec-analyzer writes one for every web build: "
            "perf-gate.py defaults --tier pro --kind app|website)")
        return 3
    errors = validate(spec)
    for e in errors:
        print(f"  ✗ {e}")
    if errors:
        return 1
    log(f"valid — mobile budget {json.dumps(mobile_budget(spec['performance_budget'], spec))}")
    return 0


def cmd_defaults(args: argparse.Namespace) -> int:
    print(json.dumps(defaults(args.tier, args.kind), indent=2))
    return 0


# ─── page plan ────────────────────────────────────────────────────────────────

def plan_pages(spec: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """→ (public pages, pages behind the login, pages left out). Explicit budget.pages are taken as given."""
    budget = spec.get("performance_budget") or {}
    demo = spec.get("demo") if isinstance(spec.get("demo"), dict) else {}
    accounts = [a for a in demo.get("accounts") or [] if isinstance(a, dict)]
    login_path = demo.get("login_path") if accounts else None
    limit = int(budget.get("max_pages") or 8)
    if budget.get("pages"):
        pages = [p for p in budget["pages"] if not tour.LOGOUT.search(p)]
    else:
        pages = [p for p in tour.collect_pages(spec) if not tour.is_dynamic(p) and not tour.LOGOUT.search(p)]
    pages = [p for p in pages if not re.match(r"^/(wp-admin|wp-login\.php)", p)]
    anon, priv = tour.split_pages(pages, login_path, bool(accounts), tour.public_pages(spec, pages))
    public = list(anon["static"])
    private = list(priv["static"])
    if not budget.get("pages"):
        # Auth forms are measured last: a visitor's first page is the home or a landing page.
        public.sort(key=lambda p: (bool(tour.AUTH_PAGES.search(p)), 0 if p == "/" else 1))
    chosen_public = public[:limit]
    chosen_private = private[:max(0, limit - len(chosen_public))]
    left_out = [p for p in public + private if p not in chosen_public + chosen_private]
    return chosen_public, chosen_private, left_out


# ─── browser script ───────────────────────────────────────────────────────────

MEASURE_JS = r"""
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const req = createRequire(path.join(cfg.project_dir, 'package.json'));
let pw;
try { pw = req('@playwright/test'); } catch { pw = req('playwright'); }
const { chromium } = pw;
const origin = new URL(cfg.base_url).origin;
// The demo login comes through the environment, never through config.json (that file stays on disk).
const account = process.env.OC_PERF_ACCOUNT ? JSON.parse(process.env.OC_PERF_ACCOUNT) : null;
const out = { login: null, pages: [], profile: cfg.profile };

// Observers are installed before any page script runs, so nothing is missed.
const OBSERVE = () => {
  window.__oc = { lcp: 0, lcpEl: null, cls: 0, fcp: 0, long: [] };
  const o = window.__oc;
  try {
    new PerformanceObserver((l) => {
      for (const e of l.getEntries()) {
        o.lcp = e.renderTime || e.loadTime || e.startTime;
        const el = e.element;
        if (el) {
          o.lcpEl = { tag: el.tagName.toLowerCase(), id: el.id || null,
                      cls: (typeof el.className === 'string' ? el.className : '').split(/\s+/).slice(0, 3).join('.') || null,
                      src: el.currentSrc || el.src || null, loading: el.getAttribute && el.getAttribute('loading'),
                      fetchpriority: el.getAttribute && el.getAttribute('fetchpriority'),
                      text: (el.innerText || '').trim().slice(0, 60) || null };
        }
      }
    }).observe({ type: 'largest-contentful-paint', buffered: true });
  } catch {}
  try { new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) o.cls += e.value; })
          .observe({ type: 'layout-shift', buffered: true }); } catch {}
  try { new PerformanceObserver((l) => { for (const e of l.getEntries()) if (e.name === 'first-contentful-paint') o.fcp = e.startTime; })
          .observe({ type: 'paint', buffered: true }); } catch {}
  try { new PerformanceObserver((l) => { for (const e of l.getEntries()) o.long.push([e.startTime, e.duration]); })
          .observe({ type: 'longtask', buffered: true }); } catch {}
};

const TYPE = { Document: 'document', Script: 'js', Stylesheet: 'css', Image: 'image', Font: 'font', Media: 'media',
               XHR: 'data', Fetch: 'data', EventSource: 'data', WebSocket: 'data', Manifest: 'other', Other: 'other' };

async function login(browser) {
  const acct = account;
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: cfg.locale, ignoreHTTPSErrors: true });
  const page = await ctx.newPage();
  const rec = { account: acct.email, ok: false };
  try {
    await page.goto(cfg.base_url + cfg.login_path, { waitUntil: 'networkidle', timeout: cfg.nav_timeout_ms });
    await page.locator('input[type=email], input[name=email], input[autocomplete=username], input[autocomplete=email], input[name=username], input[name=log]').first().fill(acct.login || acct.email);
    await page.locator('input[type=password]').first().fill(acct.password);
    const left = page.waitForURL((u) => !new URL(u).pathname.startsWith(cfg.login_path), { timeout: 20000 }).catch(() => null);
    const submit = page.locator('form button[type=submit], button[type=submit]').first();
    if (await submit.count()) await submit.click(); else await page.keyboard.press('Enter');
    await left;
    await page.waitForLoadState('networkidle', { timeout: cfg.nav_timeout_ms }).catch(() => null);
    rec.ok = !new URL(page.url()).pathname.startsWith(cfg.login_path);
    if (rec.ok) await ctx.storageState({ path: path.join(cfg.out_dir, 'storage-state.json') });
    else rec.error = 'still on the login page after submitting the demo login';
  } catch (e) { rec.error = String(e.message || e).split('\n')[0]; }
  await ctx.close();
  out.login = rec;
  return rec.ok;
}

async function measure(browser, target, withLogin) {
  const p = cfg.profile;
  const opts = { viewport: { width: p.width, height: p.height }, deviceScaleFactor: p.dpr, isMobile: true, hasTouch: true,
                 userAgent: p.ua, locale: cfg.locale, ignoreHTTPSErrors: true };
  if (withLogin) opts.storageState = path.join(cfg.out_dir, 'storage-state.json');
  const ctx = await browser.newContext(opts);
  const page = await ctx.newPage();
  const rec = { path: target, login: withLogin, requests: [], issues: [], warnings: [] };
  const reqs = new Map();
  try {
    await page.addInitScript(OBSERVE);
    const cdp = await ctx.newCDPSession(page);
    await cdp.send('Network.enable');
    await cdp.send('Network.setCacheDisabled', { cacheDisabled: true });
    await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: cfg.network.latency,
      downloadThroughput: cfg.network.down_kbps * 1024 / 8, uploadThroughput: cfg.network.up_kbps * 1024 / 8 });
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: cfg.cpu_slowdown });
    cdp.on('Network.requestWillBeSent', (e) => {
      if (!/^https?:/.test(e.request.url)) return;
      reqs.set(e.requestId, { url: e.request.url, type: TYPE[e.type] || 'other', bytes: 0, status: null, headers: {},
                              mime: null, start: e.timestamp });
    });
    cdp.on('Network.responseReceived', (e) => {
      const r = reqs.get(e.requestId);
      if (!r) return;
      r.status = e.response.status; r.mime = e.response.mimeType;
      r.type = TYPE[e.type] || r.type;
      const h = {};
      for (const [k, v] of Object.entries(e.response.headers || {})) h[k.toLowerCase()] = String(v);
      r.headers = { 'content-encoding': h['content-encoding'] || null, 'cache-control': h['cache-control'] || null };
      r.size = Number(h['content-length'] || 0);
    });
    cdp.on('Network.loadingFinished', (e) => { const r = reqs.get(e.requestId); if (r) r.bytes = e.encodedDataLength || 0; });
    let resp = null;
    const t0 = Date.now();
    try { resp = await page.goto(cfg.base_url + target, { waitUntil: 'load', timeout: cfg.nav_timeout_ms }); }
    catch (e) { rec.issues.push(`navigation failed: ${String(e.message || e).split('\n')[0]}`); }
    rec.status = resp ? resp.status() : null;
    rec.load_ms = Date.now() - t0;
    await page.waitForLoadState('networkidle', { timeout: cfg.settle_timeout_ms }).catch(() => null);
    await page.waitForTimeout(cfg.quiet_ms);
    rec.final_path = new URL(page.url()).pathname;
    const m = await page.evaluate(() => {
      const o = window.__oc || { lcp: 0, cls: 0, fcp: 0, long: [], lcpEl: null };
      const fcp = o.fcp || 0;
      let tbt = 0;
      for (const [start, dur] of o.long) if (start + dur > fcp) tbt += Math.max(0, dur - 50);
      const imgs = [...document.images].filter((i) => i.complete && i.naturalWidth > 0).map((i) => {
        const r = i.getBoundingClientRect();
        return { src: i.currentSrc || i.src, natural_w: i.naturalWidth, natural_h: i.naturalHeight,
                 shown_w: Math.round(r.width), shown_h: Math.round(r.height), loading: i.getAttribute('loading') };
      });
      const blocking = [...document.head.querySelectorAll('script[src]')]
        .filter((s) => !s.async && !s.defer && s.type !== 'module').map((s) => s.src);
      return { fcp_ms: Math.round(fcp), lcp_ms: Math.round(o.lcp || 0), cls: Math.round(o.cls * 1000) / 1000,
               tbt_ms: Math.round(tbt), lcp_element: o.lcpEl, images: imgs, blocking_scripts: blocking,
               dpr: window.devicePixelRatio };
    });
    Object.assign(rec, m);
  } catch (e) {
    rec.issues.push(`measurement failed: ${String(e.message || e).split('\n')[0]}`);
  } finally {
    rec.requests = [...reqs.values()].map((r) => {
      let host = null, same = false;
      try { const u = new URL(r.url); host = u.hostname; same = u.origin === origin; } catch {}
      return { url: r.url, type: r.type, bytes: r.bytes, status: r.status, mime: r.mime, host, same_origin: same,
               encoding: r.headers['content-encoding'] || null, cache_control: r.headers['cache-control'] || null };
    });
    await ctx.close();
  }
  out.pages.push(rec);
}

const browser = await chromium.launch({ args: [`--lang=${cfg.locale}`] });
try {
  for (const p of cfg.public) await measure(browser, p, false);
  if (cfg.private.length && account) {
    if (await login(browser)) for (const p of cfg.private) await measure(browser, p, true);
  }
} finally {
  await browser.close();
  // storage-state.json (the session) is removed by perf-gate.py after Lighthouse has used it.
  fs.writeFileSync(path.join(cfg.out_dir, 'measure.json'), JSON.stringify(out, null, 2));
}
"""


# ─── evaluation ───────────────────────────────────────────────────────────────

def kb(n: float) -> int:
    return int(round(n / 1024))


def totals(page: dict[str, Any]) -> dict[str, int]:
    """Bytes per budget type in KB, and the request count. Media (video, audio) has its own budget."""
    sums = {"js": 0, "css": 0, "font": 0, "image": 0, "page": 0}
    count = 0
    for r in page.get("requests") or []:
        if r.get("type") == "media":
            continue
        count += 1
        b = int(r.get("bytes") or 0)
        sums["page"] += b
        if r.get("type") in sums:
            sums[r["type"]] += b
    return {"js_kb": kb(sums["js"]), "css_kb": kb(sums["css"]), "font_kb": kb(sums["font"]),
            "image_kb": kb(sums["image"]), "page_kb": kb(sums["page"]), "requests": count}


def short(url: str, limit: int = 70) -> str:
    u = re.sub(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?", "", url)
    return u if len(u) <= limit else u[: limit - 1] + "…"


def audit(page: dict[str, Any], allowed_hosts: list[str]) -> list[dict[str, str]]:
    """What costs time on this page, each with its fix. Findings are warnings; the budget is the verdict."""
    found: list[dict[str, str]] = []
    reqs = page.get("requests") or []
    by_url = {r["url"]: r for r in reqs}
    dpr = float(page.get("dpr") or PHONE["dpr"])
    for img in page.get("images") or []:
        r = by_url.get(img.get("src") or "")
        size = int((r or {}).get("bytes") or 0)
        need_w = max(1, int(img.get("shown_w") or 0) * dpr)
        if img.get("shown_w") and img["natural_w"] > 2 * need_w and size > 50 * 1024:
            found.append({"kind": "oversized-image",
                          "msg": f"{short(img['src'])}: {img['natural_w']}px wide, shown at {img['shown_w']}px "
                                 f"({kb(size)} KB) — about {int(need_w)}px is enough on this phone"})
    for r in reqs:
        size = int(r.get("bytes") or 0)
        mime = str(r.get("mime") or "")
        if r.get("type") == "image" and mime in ("image/jpeg", "image/png", "image/gif") and size > 100 * 1024:
            found.append({"kind": "image-format", "msg": f"{short(r['url'])}: {kb(size)} KB {mime.split('/')[1].upper()}"})
        textual = r.get("type") in ("document", "js", "css", "data") or mime in ("image/svg+xml", "application/json")
        if r.get("same_origin") and textual and size > 10 * 1024 and not r.get("encoding") and (r.get("status") or 0) < 300:
            found.append({"kind": "uncompressed", "msg": f"{short(r['url'])}: {kb(size)} KB sent without gzip/brotli"})
        cache = str(r.get("cache_control") or "").lower()
        static = r.get("type") in ("js", "css", "font", "image")
        if r.get("same_origin") and static and (r.get("status") or 0) == 200:
            m = re.search(r"max-age=(\d+)", cache)
            if "no-store" in cache or "no-cache" in cache or not m or int(m.group(1)) < 86400:
                found.append({"kind": "no-cache", "msg": f"{short(r['url'])}: Cache-Control \"{r.get('cache_control') or '—'}\""})
    for src in page.get("blocking_scripts") or []:
        found.append({"kind": "blocking-script", "msg": f"<script src=\"{short(src)}\"> in <head> blocks the first paint"})
    hosts = sorted({r["host"] for r in reqs if r.get("host") and not r.get("same_origin")
                    and r["host"] not in allowed_hosts})
    if hosts:
        found.append({"kind": "third-party", "msg": f"requests to {', '.join(hosts)}"})
    el = page.get("lcp_element") or {}
    if el.get("tag") == "img" and el.get("loading") == "lazy":
        found.append({"kind": "lazy-lcp", "msg": f"the largest element is a lazy image ({short(el.get('src') or '')})"})
    # One line per kind and asset is enough; repeated cache findings for ten images are one finding with a count.
    merged: dict[str, list[str]] = {}
    for f in found:
        merged.setdefault(f["kind"], []).append(f["msg"])
    result = []
    for kind, msgs in merged.items():
        extra = f" (+{len(msgs) - 3} more)" if len(msgs) > 3 else ""
        result.append({"kind": kind, "msg": "; ".join(msgs[:3]) + extra, "fix": FIXES[kind]})
    return result


def violations(page: dict[str, Any], budget: dict[str, float]) -> list[dict[str, Any]]:
    values = {**totals(page), **{k: page.get(k) for k in ("lcp_ms", "fcp_ms", "cls", "tbt_ms")}}
    hint = {"lcp_ms": "slow-lcp", "fcp_ms": "slow-lcp", "cls": "layout-shift", "tbt_ms": "long-tasks",
            "js_kb": "big-js", "font_kb": "big-font", "image_kb": "image-format", "page_kb": "image-format",
            "css_kb": "big-js", "requests": "big-js"}
    result = []
    for key, limit in budget.items():
        value = values.get(key)
        if value is None or limit is None:
            continue
        if key in ("lcp_ms", "fcp_ms") and not value:
            continue   # not measured (no paint) — reported as an issue elsewhere
        if value > limit:
            name, unit = MOBILE_KEYS[key]
            result.append({"metric": key, "value": value, "limit": limit,
                           "msg": f"{name} {value}{(' ' + unit) if unit else ''} > {limit}{(' ' + unit) if unit else ''}",
                           "fix": FIXES[hint[key]]})
    return result


def biggest(page: dict[str, Any], n: int = 5) -> list[dict[str, Any]]:
    reqs = sorted((r for r in page.get("requests") or [] if r.get("type") != "media"),
                  key=lambda r: -(r.get("bytes") or 0))
    return [{"url": short(r["url"]), "type": r.get("type"), "kb": kb(r.get("bytes") or 0)} for r in reqs[:n]]


# ─── Lighthouse ───────────────────────────────────────────────────────────────

def lighthouse_bin(project: Path) -> str | None:
    local = project / "node_modules" / ".bin" / "lighthouse"
    if local.exists():
        return str(local)
    return shutil.which("lighthouse")


def chrome_path(project: Path) -> str | None:
    """The Chromium that Playwright uses — Lighthouse needs a Chrome and the project already has one."""
    if os.environ.get("CHROME_PATH"):
        return os.environ["CHROME_PATH"]
    script = ("const {createRequire}=require('module');const r=createRequire(process.argv[1]);"
              "let pw;try{pw=r('@playwright/test')}catch{pw=r('playwright')}console.log(pw.chromium.executablePath())")
    try:
        out = subprocess.run(["node", "-e", script, str(project / "package.json")], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    path = out.stdout.strip().splitlines()[-1] if out.returncode == 0 and out.stdout.strip() else ""
    return path if path and Path(path).exists() else None


def lighthouse_pages(public: list[str], private: list[str], n: int) -> list[str]:
    """Up to n pages, shared between public pages and pages behind the login, so both are scored."""
    if n <= 0:
        return []
    half = (n + 1) // 2 if private else n
    chosen = public[:half]
    chosen += private[: n - len(chosen)]
    chosen += [p for p in public if p not in chosen][: n - len(chosen)]
    return chosen


def session_cookie(storage: Path, base_url: str) -> str | None:
    """Cookie header for the app's host from Playwright's storage state (the demo login's session)."""
    try:
        state = json.loads(storage.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    host = re.sub(r"^https?://", "", base_url).split("/")[0].split(":")[0]
    pairs = [f"{c['name']}={c['value']}" for c in state.get("cookies") or []
             if str(c.get("domain", "")).lstrip(".") in (host, "localhost", "127.0.0.1")]
    return "; ".join(pairs) or None


def run_lighthouse(project: Path, out_dir: Path, base_url: str, pages: list[str], minimums: dict[str, float],
                   timeout: int, cookie: str | None = None,
                   private: set[str] | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """→ (per-page scores, problems). Problems are blocking: the spec asked for these scores."""
    binary = lighthouse_bin(project)
    if not binary:
        return [], ["performance_budget.lighthouse is set but Lighthouse is not installed — add it to the project: "
                    "npm install --save-dev lighthouse"]
    chrome = chrome_path(project)
    if not chrome:
        return [], ["no Chrome for Lighthouse — Playwright's Chromium was not found (npx playwright install chromium) "
                    "and CHROME_PATH is not set"]
    results, problems = [], []
    categories = ",".join(c for c in LIGHTHOUSE_CATEGORIES if c in minimums)
    for target in pages:
        slug = re.sub(r"[^a-zA-Z0-9]+", "-", target).strip("-") or "root"
        report = out_dir / f"lighthouse-{slug}.json"
        report.unlink(missing_ok=True)
        cmd = [binary, base_url + target, "--quiet", "--output=json", f"--output-path={report}",
               f"--only-categories={categories}", "--chrome-flags=--headless=new --no-sandbox --disable-gpu"]
        if cookie and target in (private or set()):
            cmd.append("--extra-headers=" + json.dumps({"Cookie": cookie}))   # scored as the demo login sees it
        try:
            proc = subprocess.run(cmd, cwd=project, capture_output=True, text=True, timeout=timeout,
                                  env={**os.environ, "CHROME_PATH": chrome})
        except subprocess.TimeoutExpired:
            problems.append(f"Lighthouse on {target} timed out after {timeout}s")
            continue
        if proc.returncode != 0 or not report.exists():
            problems.append(f"Lighthouse on {target} failed (exit {proc.returncode}): {(proc.stderr or proc.stdout).strip()[-400:]}")
            continue
        data = json.loads(report.read_text(encoding="utf-8"))
        scores = {}
        for cat in categories.split(","):
            score = ((data.get("categories") or {}).get(cat) or {}).get("score")
            scores[cat] = None if score is None else int(round(score * 100))
        results.append({"path": target, "scores": scores, "report": report.name,
                        "login": bool(cookie and target in (private or set()))})
        for cat, minimum in minimums.items():
            got = scores.get(cat)
            if got is None:
                problems.append(f"Lighthouse {cat} on {target}: no score (see {report.name})")
            elif got < minimum:
                failing = [a.get("title") for a in (data.get("audits") or {}).values()
                           if isinstance(a, dict) and a.get("score") is not None and a.get("score") < 0.9
                           and a.get("scoreDisplayMode") in ("binary", "numeric", "metricSavings")][:4]
                problems.append(f"Lighthouse {cat} on {target}: {got} < {minimum}"
                                + (f" — weakest audits: {'; '.join(t for t in failing if t)}" if failing else ""))
    return results, problems


# ─── report ───────────────────────────────────────────────────────────────────

def write_report(out_dir: Path, data: dict[str, Any]) -> None:
    (out_dir / "report.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    b = data["budget"]
    lines = [
        "# Performance — phone visit",
        "",
        f"Measured {data['measured_at']} · {PHONE['width']}×{PHONE['height']} phone · CPU {CPU_SLOWDOWN}× slower · "
        f"{NETWORK['latency']} ms RTT, {NETWORK['down_kbps'] / 1024:.1f} Mbit/s · no cache.",
        "",
        "Budget: " + ", ".join(f"{MOBILE_KEYS[k][0]} ≤ {v}{(' ' + MOBILE_KEYS[k][1]) if MOBILE_KEYS[k][1] else ''}"
                               for k, v in b.items()),
        "",
        "| Page | LCP ms | FCP ms | CLS | TBT ms | JS KB | CSS KB | Fonts KB | Images KB | Total KB | Requests | Verdict |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for p in data["pages"]:
        t = p["totals"]
        verdict = "✗ " + "; ".join(v["msg"] for v in p["violations"]) if p["violations"] or p["issues"] else "✓"
        if p["issues"]:
            verdict = "✗ " + "; ".join(p["issues"] + [v["msg"] for v in p["violations"]])
        lines.append(f"| {p['path']}{' (login)' if p.get('login') else ''} | {p.get('lcp_ms', '—')} | {p.get('fcp_ms', '—')} | "
                     f"{p.get('cls', '—')} | {p.get('tbt_ms', '—')} | {t['js_kb']} | {t['css_kb']} | {t['font_kb']} | "
                     f"{t['image_kb']} | {t['page_kb']} | {t['requests']} | {verdict} |")
    if data.get("left_out"):
        lines += ["", f"Not measured (max_pages {data['max_pages']}): {', '.join(data['left_out'])}"]
    if data.get("lighthouse"):
        lines += ["", "## Lighthouse (mobile)", "", "| Page | " + " | ".join(data["lighthouse_minimums"]) + " |",
                  "|---|" + "---|" * len(data["lighthouse_minimums"])]
        for r in data["lighthouse"]:
            lines.append(f"| {r['path']} | " + " | ".join(str(r["scores"].get(c, "—")) for c in data["lighthouse_minimums"]) + " |")
    lines += ["", "## What to fix", ""]
    any_fix = False
    for p in data["pages"]:
        items = [(v["msg"], v["fix"], "✗") for v in p["violations"]] + [(f["msg"], f["fix"], "⚠") for f in p["findings"]]
        if not items:
            continue
        any_fix = True
        lines.append(f"### {p['path']}")
        el = p.get("lcp_element") or {}
        if el:
            what = el.get("src") and short(el["src"]) or el.get("text") or ""
            lines.append(f"- LCP element: `<{el.get('tag')}>` {what}")
        for msg, fix, mark in items:
            lines.append(f"- {mark} {msg} → {fix}")
        top = ", ".join(f"{r['url']} ({r['type']}, {r['kb']} KB)" for r in p["biggest"])
        if top:
            lines.append(f"- Biggest files: {top}")
        lines.append("")
    if not any_fix:
        lines.append("Nothing to fix — every page is within budget and the audit found nothing.")
    for problem in data.get("problems") or []:
        lines.append(f"- ✗ {problem}")
    (out_dir / "report.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


# ─── run ──────────────────────────────────────────────────────────────────────

def cmd_run(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    spec_path = Path(args.spec) if os.path.isabs(args.spec) else project / args.spec
    spec = load_spec(spec_path)
    if not tour.applicable(spec):
        log("not a web app — not applicable")
        return 3
    budget_spec = spec.get("performance_budget")
    if budget_spec is None:
        log("spec has no performance_budget — not applicable")
        return 3
    errors = validate(spec)
    if errors:
        for e in errors:
            print(f"  ✗ {e}")
        return 1
    if not tour.has_playwright(project):
        print("  ✗ neither @playwright/test nor playwright is installed in the project")
        return 1
    if not shutil.which("node"):
        print("  ✗ node is not on PATH")
        return 1
    public, private, left_out = plan_pages(spec)
    if not public and not private:
        print("  ✗ no page to measure — spec.pages lists no static page (or set performance_budget.pages)")
        return 1

    out_dir = Path(args.out).resolve() if args.out else project / ".onecommand" / "perf"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in list(out_dir.glob("lighthouse-*.json")) + [out_dir / n for n in ("measure.json", "report.json", "report.md")]:
        old.unlink(missing_ok=True)

    demo = spec.get("demo") if isinstance(spec.get("demo"), dict) else {}
    accounts = [a for a in demo.get("accounts") or [] if isinstance(a, dict)]
    budget = mobile_budget(budget_spec, spec)
    server = None
    base_url = args.base_url
    lh_results: list[dict[str, Any]] = []
    problems: list[str] = []
    try:
        if not base_url:
            port = tour.free_port(args.port)
            server = tour.Server(project, port, out_dir / "server.log", {})
            log(f"▶ production server on port {port} (fresh secrets, NODE_ENV=production)")
            problem = server.start(args.start_timeout)
            if problem:
                print(f"  ✗ {problem}")
                return 1
            base_url = server.base_url
        base_url = base_url.rstrip("/")
        cfg = {
            "base_url": base_url, "out_dir": str(out_dir), "project_dir": str(project),
            "public": public, "private": private if accounts else [],
            "account": {"email": accounts[0].get("email"), "role": accounts[0].get("role")} if accounts else None,
            "login_path": demo.get("login_path"),
            "profile": PHONE, "network": NETWORK, "cpu_slowdown": CPU_SLOWDOWN,
            "locale": tour.locale_for(spec.get("ui_language")),
            "nav_timeout_ms": args.nav_timeout * 1000, "settle_timeout_ms": 10000, "quiet_ms": 1500,
        }
        (out_dir / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        script = out_dir / "measure.mjs"
        script.write_text(MEASURE_JS, encoding="utf-8")
        log(f"▶ phone visit of {len(public) + len(cfg['private'])} page(s): CPU {CPU_SLOWDOWN}× slower, "
            f"{NETWORK['latency']} ms, {NETWORK['down_kbps'] / 1024:.1f} Mbit/s, no cache")
        try:
            env = tour.browser_env(cfg["locale"])
            if accounts and cfg["private"]:
                env["OC_PERF_ACCOUNT"] = json.dumps(accounts[0])
            proc = subprocess.run(["node", str(script), str(out_dir / "config.json")], cwd=project, capture_output=True,
                                  text=True, timeout=args.timeout, env=env)
        except subprocess.TimeoutExpired:
            print(f"  ✗ measurement timed out after {args.timeout}s")
            return 1
        if args.verbose and proc.stdout.strip():
            print(proc.stdout)
        if proc.returncode != 0 or not (out_dir / "measure.json").exists():
            print(f"  ✗ browser crashed (exit {proc.returncode}): {(proc.stderr or proc.stdout).strip()[-1500:]}")
            return 1
        minimums = budget_spec.get("lighthouse") or {}
        if minimums and not args.no_lighthouse:
            cookie = session_cookie(out_dir / "storage-state.json", base_url)
            lh_pages = lighthouse_pages(public, cfg["private"] if cookie else [], args.lighthouse_pages)
            log(f"▶ Lighthouse on {', '.join(lh_pages)}")
            lh_results, problems = run_lighthouse(project, out_dir, base_url, lh_pages, minimums, args.lighthouse_timeout,
                                                  cookie=cookie, private=set(cfg["private"]))
    finally:
        if server:
            server.stop()
        (out_dir / "storage-state.json").unlink(missing_ok=True)

    measured = json.loads((out_dir / "measure.json").read_text(encoding="utf-8"))
    if cfg["private"] and measured.get("login") and not measured["login"].get("ok"):
        problems.append(f"demo login {measured['login'].get('account')} failed — pages behind the login not measured: "
                        f"{measured['login'].get('error', '')}")
    allowed = [str(h) for h in spec.get("allowed_third_parties") or []]
    pages = []
    for page in measured.get("pages") or []:
        issues = list(page.get("issues") or [])
        if page.get("status") is not None and page["status"] >= 400:
            issues.append(f"HTTP {page['status']}")
        if page.get("login") and cfg["login_path"] and str(page.get("final_path", "")).startswith(cfg["login_path"]):
            issues.append(f"redirected to {cfg['login_path']} — the measured page was the login form")
        if not issues and not page.get("lcp_ms"):
            issues.append("no largest contentful paint — the page rendered nothing visible within the wait")
        pages.append({
            "path": page["path"], "login": page.get("login", False), "status": page.get("status"),
            "lcp_ms": page.get("lcp_ms"), "fcp_ms": page.get("fcp_ms"), "cls": page.get("cls"), "tbt_ms": page.get("tbt_ms"),
            "totals": totals(page), "lcp_element": page.get("lcp_element"),
            "issues": issues, "violations": violations(page, budget), "findings": audit(page, allowed),
            "biggest": biggest(page),
        })
    passed = not problems and all(not p["issues"] and not p["violations"] for p in pages)
    data = {
        "version": 1, "passed": passed, "measured_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "profile": {**PHONE, "cpu_slowdown": CPU_SLOWDOWN, **NETWORK}, "budget": budget,
        "max_pages": int(budget_spec.get("max_pages") or 8), "left_out": left_out, "pages": pages,
        "lighthouse": lh_results, "lighthouse_minimums": budget_spec.get("lighthouse") or {}, "problems": problems,
    }
    write_report(out_dir, data)

    for p in pages:
        t = p["totals"]
        mark = "✗" if p["issues"] or p["violations"] else "✓"
        print(f"  {mark} {p['path']}{' (login)' if p['login'] else ''}: LCP {p['lcp_ms']} ms · CLS {p['cls']} · "
              f"TBT {p['tbt_ms']} ms · JS {t['js_kb']} KB · {t['page_kb']} KB in {t['requests']} requests")
        for issue in p["issues"]:
            print(f"    ✗ {issue}")
        for v in p["violations"]:
            print(f"    ✗ {v['msg']} → {v['fix']}")
        for f in p["findings"]:
            print(f"    ⚠ {f['kind']}: {f['msg']} → {f['fix']}")
    for r in lh_results:
        print(f"  ○ Lighthouse {r['path']}: " + ", ".join(f"{k} {v}" for k, v in r["scores"].items()))
    for problem in problems:
        print(f"  ✗ {problem}")
    if not passed:
        log(f"error: performance budget not met — {out_dir / 'report.md'}")
        return 1
    log(f"{len(pages)} page(s) within the phone budget — {out_dir / 'report.md'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("validate", help="check spec.performance_budget")
    p.add_argument("--spec", default=".onecommand-spec.json")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("defaults", help="print the default budget for a tier and kind")
    p.add_argument("--tier", choices=("mvp", "pro", "enterprise"), default="pro")
    p.add_argument("--kind", choices=("app", "website"), default="app")
    p.set_defaults(func=cmd_defaults)

    p = sub.add_parser("run", help="measure every page as a phone visit")
    p.add_argument("--project-dir", default=".")
    p.add_argument("--spec", default=".onecommand-spec.json")
    p.add_argument("--out", help="output directory (default <project>/.onecommand/perf)")
    p.add_argument("--base-url", help="use an already running app instead of starting `npm run start`")
    p.add_argument("--port", type=int, default=3260)
    p.add_argument("--start-timeout", type=int, default=120)
    p.add_argument("--nav-timeout", type=int, default=60, help="seconds per page load (throttled)")
    p.add_argument("--timeout", type=int, default=900, help="seconds for all browser measurements")
    p.add_argument("--no-lighthouse", action="store_true", help="skip Lighthouse even when the budget sets scores")
    p.add_argument("--lighthouse-pages", type=int, default=3)
    p.add_argument("--lighthouse-timeout", type=int, default=240, help="seconds per Lighthouse run")
    p.add_argument("--verbose", action="store_true")
    p.set_defaults(func=cmd_run)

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
