#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-UrbanHolding-Proprietary
# Copyright (c) 2026 Urban Holding UG. All rights reserved. No AI training or TDM (Sec. 44b UrhG); see LICENSE.
"""OneCommand redesign — an existing website becomes a new site with admin software.

The old site is read completely, public business information about its operator is researched, and both turn
into facts that carry their source. The plan always combines the website with administration software (CRM at
least, plus the industry's software when a blueprint matches). Facts the old site or the research already give
are never invented as demo facts.

Subcommands
-----------
crawl URL            read the site (same host, robots.txt, sitemap, PDFs, images) → <out>/site.json;
                     a Google link (share.google, maps.app.goo.gl, google.com/maps) is read as a profile
photos ACTION        collect|add|consent|exclude|download|show — the business's own photos (consent required) and
                     fitting free stock photos (Unsplash/Pexels, license + credit) → <out>/photos.json with page slots
profile LINK         Google business profile → <out>/profile.json + site.json (Places API, rendered page or
                     copied text); a website named in the profile is crawled too, without one the profile is the source
facts                site.json → <out>/facts.json — every fact with the page it comes from
research             print the research.json template and the searches to run (public business info only)
validate-research    check research.json: sources, dates, allowed categories, no private data
plan                 facts + research → <out>/plan.json, <out>/brief.md and the draft spec (blueprint-spec.json)
check --spec         the spec covers the redesign: sources, CRM, redirects, no needless demo facts;
                     with --project-dir also: every shown fact appears in the built code

Exit codes: 0 ok · 1 problems found · 2 usage error · 3 not applicable (spec has no redesign section)
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import zlib
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blueprint  # noqa: E402  (hooks/blueprint.py)

DEFAULT_OUT = ".onecommand/redesign"
USER_AGENT = "OneCommandRedesign/1.0"
TIMEOUT = 15
MAX_HTML_BYTES = 4 * 1024 * 1024
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_DOC_BYTES = 15 * 1024 * 1024
THIN_TEXT = 200          # a page with less visible text than this was probably rendered by JavaScript

SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "iframe", "canvas", "head"}
BLOCK_TAGS = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th", "dd", "dt", "address", "blockquote",
              "figcaption", "section", "article", "header", "footer", "nav", "main", "aside", "br", "tr", "ul", "ol",
              "table", "form", "label", "button", "summary", "details", "caption", "pre", "hr"}
INLINE_GAP = {"a", "span", "button", "label", "small", "strong", "b", "em", "img"}
REGIONS = ("nav", "header", "footer", "main", "aside")
DOC_EXT = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx")
IMG_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif", ".svg")
SKIP_EXT = (*IMG_EXT, ".css", ".js", ".mp4", ".webm", ".mov", ".mp3", ".zip", ".ico", ".woff", ".woff2", ".ttf",
            ".xml", ".json", ".rss", ".txt", ".ics", ".vcf")
# Pages that hold the facts — fetched first, whatever the page limit.
PRIORITY = ("impressum", "imprint", "kontakt", "contact", "datenschutz", "privacy", "ueber-uns", "uber-uns", "about",
            "team", "leistungen", "leistung", "angebot", "service", "speisekarte", "karte", "menu", "preise",
            "oeffnungszeiten", "anfahrt", "praxis", "kanzlei", "verein", "vorstand", "mitglied", "termin")
SOCIAL = {"facebook.com": "Facebook", "instagram.com": "Instagram", "linkedin.com": "LinkedIn", "xing.com": "XING",
          "youtube.com": "YouTube", "youtu.be": "YouTube", "tiktok.com": "TikTok", "twitter.com": "X", "x.com": "X",
          "pinterest.": "Pinterest", "threads.net": "Threads", "wa.me": "WhatsApp", "api.whatsapp.com": "WhatsApp"}
GENERATORS = (("wp-content", "WordPress"), ("wp-includes", "WordPress"), ("wix.com", "Wix"), ("wixstatic", "Wix"),
              ("jimdo", "Jimdo"), ("squarespace", "Squarespace"), ("typo3", "TYPO3"), ("joomla", "Joomla"),
              ("shopify", "Shopify"), ("webflow", "Webflow"), ("strato", "STRATO Homepage-Baukasten"),
              ("ionos", "IONOS MyWebsite"), ("weebly", "Weebly"), ("drupal", "Drupal"), ("contao", "Contao"),
              ("_next/static", "Next.js"), ("gatsby", "Gatsby"))
# schema.org types → blueprint ids (the old site's structured data names its industry reliably).
SCHEMA_TYPES = {"restaurant": "restaurant", "foodestablishment": "restaurant", "cafeorcoffeeshop": "restaurant",
                "barorpub": "restaurant", "bakery": "restaurant", "dentist": "medical-practice",
                "physician": "medical-practice", "medicalclinic": "medical-practice", "medicalbusiness": "medical-practice",
                "physiotherapy": "medical-practice", "attorney": "law-firm", "legalservice": "law-firm",
                "notary": "notary", "accountingservice": "tax-advisor", "realestateagent": "real-estate-agency",
                "plumber": "trades", "electrician": "trades", "roofingcontractor": "trades", "hvacbusiness": "trades",
                "generalcontractor": "trades", "homeandconstructionbusiness": "trades", "housepainter": "trades",
                "locksmith": "trades", "hairsalon": "booking", "beautysalon": "booking", "dayspa": "booking",
                "healthandbeautybusiness": "booking", "store": "shop", "onlinestore": "shop"}

# ─── research rules (GDPR: public business information only) ─────────────────

RESEARCH_CATEGORIES = {
    "register": "Handels-, Vereins-, Partnerschafts- oder Genossenschaftsregister: Firma, Rechtsform, Nummer, Gericht, Sitz",
    "contact": "geschäftliche Telefonnummer, E-Mail, Fax",
    "location": "Geschäftsanschrift, Standorte, Anfahrt",
    "opening_hours": "Öffnungs- oder Sprechzeiten",
    "services": "Leistungen, Angebot, Produkte, Spezialisierungen",
    "prices": "veröffentlichte Preise",
    "team_role": "Personen nur in ihrer öffentlichen geschäftlichen Rolle (Geschäftsführung, Inhaber, Vorstand, "
                 "Ansprechpartner laut eigener Webseite oder Register) — Name + Rolle, sonst nichts",
    "social_profile": "Firmenprofile in sozialen Netzwerken (keine Privatprofile)",
    "listing": "Einträge in Branchenverzeichnissen, Kammern, Verbänden, Plattformen",
    "review_summary": "Bewertungen nur zusammengefasst: Plattform, Durchschnitt, Anzahl, wiederkehrende Themen",
    "press": "Presseberichte über das Unternehmen",
    "award": "Auszeichnungen und Siegel mit nachprüfbarer Quelle",
    "certification": "Zertifikate, Zulassungen, Meisterbrief, Kammerzugehörigkeit",
    "association": "Mitgliedschaften in Verbänden, Innungen, Dachverbänden",
    "history": "Gründungsjahr, Geschichte, Meilensteine",
    "brand": "Logo, Farben, Slogan",
    "offer": "Aktionen, Veranstaltungen, Kurse, Termine",
    "competitor": "Wettbewerber in der Region (nur für die Analyse, nie auf der Seite)",
}
RESEARCH_USES = ("site", "admin", "analysis", "impressum")
# Never collected: data about private lives (Art. 5 (1) c, Art. 9 GDPR). The register's birth dates of managing
# directors are part of the record — they still stay out.
FORBIDDEN = re.compile(
    r"geburtsdatum|geburtstag|geboren|\bgeb\.\s*\d|date of birth|\bbirth|privatadresse|privatanschrift|wohnadresse|"
    r"wohnort|wohnhaft|private?s? (?:telefon|handy|e-?mail|nummer|profil|konto)|privat(?:nummer|handy)|ehefrau|ehemann|"
    r"ehepartner|kinder|familienstand|religion|konfession|partei|gewerkschaft|gesundheit|krankheit|diagnose|"
    r"vorstrafe|strafverfahren|insolvenz(?:verfahren)? (?:von|des) herrn|gehalt|einkommen|vermögen|schulden|"
    r"sexuell|ethnisch|herkunft", re.I)
DATE_LIKE = re.compile(r"\b\d{1,2}\.\s?\d{1,2}\.\s?(?:19|20)\d{2}\b")
REVIEW_PERSON_KEYS = {"author", "reviewer", "user", "username", "name_of_reviewer", "verfasser", "autor"}

# Queries per industry: where reviews and listings of that trade live.
PORTALS = {
    "restaurant": ["Tripadvisor", "Yelp", "TheFork", "Falstaff/Guide Michelin (falls gelistet)"],
    "medical-practice": ["Jameda", "Doctolib", "Ärztekammer-Arztsuche", "KV-Arztsuche"],
    "law-firm": ["anwalt.de", "Rechtsanwaltskammer (bundesweites Anwaltsverzeichnis)", "ProvenExpert"],
    "notary": ["Bundesnotarkammer Notarverzeichnis"],
    "tax-advisor": ["Steuerberaterkammer (Steuerberaterverzeichnis)", "DATEV-Steuerberatersuche", "ProvenExpert"],
    "trades": ["Handwerkskammer (Handwerksrolle / Betriebsbörse)", "MyHammer", "ProvenExpert", "Innung"],
    "real-estate-agency": ["ImmoScout24 (Anbieterprofil)", "Immowelt", "IVD-Maklersuche"],
    "property-management": ["VDIV-Verwaltersuche", "ProvenExpert"],
    "booking": ["Treatwell", "Yelp"],
    "beauty-salon": ["Treatwell", "Planity", "Yelp", "Friseur-Innung / Handwerkskammer (Handwerksrolle)"],
    "shop": ["Trusted Shops", "Trustpilot"],
}
DEFAULT_PORTALS = ["ProvenExpert", "Trustpilot", "Yelp"]


# ─── helpers ──────────────────────────────────────────────────────────────────

def today() -> str:
    return dt.date.today().isoformat()


def log(msg: str, verbose: bool = True) -> None:
    if verbose:
        print(msg, file=sys.stderr)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"[redesign] {path} not found — run the previous step first") from None
    except ValueError as exc:
        raise SystemExit(f"[redesign] {path} is not valid JSON: {exc}") from None


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(text or "")).strip()


def host_key(netloc: str) -> str:
    host = netloc.lower().split("@")[-1].split(":")[0]
    return host[4:] if host.startswith("www.") else host


def normalize_url(url: str, base: str | None = None) -> str | None:
    if base:
        url = urllib.parse.urljoin(base, url)
    parts = urllib.parse.urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    query = "&".join(q for q in parts.query.split("&")
                     if q and not re.match(r"(utm_|fbclid|gclid|mc_|ref=|sessionid|phpsessid)", q, re.I))
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc.lower(), path, query, ""))


def url_path(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def digits(text: str) -> str:
    d = re.sub(r"\D", "", text)
    return "49" + d[1:] if d.startswith("0") and not d.startswith("00") else d.lstrip("0")


def public_host(host: str) -> bool:
    """True when every address the host resolves to is public (no loopback, private, link-local, metadata)."""
    host = host.lower().split("@")[-1].split(":")[0].strip("[]")
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError, OSError):
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0].split("%")[0])
        except ValueError:
            return False
        if not ip.is_global:
            return False
    return bool(infos)


def gunzip(body: bytes, limit: int) -> bytes:
    """Decompress at most limit + 1 bytes — a small gzip bomb must not expand to gigabytes."""
    try:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        return d.decompress(body, limit + 1)
    except zlib.error:
        return body


class Fetcher:
    """Polite HTTP client: one User-Agent, robots.txt, a delay between requests, size limits.

    Only the requested site and public hosts are reached — also after a redirect — so a crawled page cannot make
    the crawler fetch services on the local network (SSRF)."""

    def __init__(self, delay: float, verbose: bool, respect_robots: bool = True, site: str = ""):
        self.site = site
        self._public: dict[str, bool] = {}
        self.delay = delay
        self.verbose = verbose
        self.respect_robots = respect_robots
        self.robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.last = 0.0
        self.requests = 0
        fetcher = self

        class SafeRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                if not fetcher.reachable(newurl):
                    raise urllib.error.HTTPError(newurl, 403, "redirect to a non-public host refused", headers, fp)
                return super().redirect_request(req, fp, code, msg, headers, newurl)

        # Built now so it reads the proxy settings of this process, not those at import time.
        self.opener = urllib.request.build_opener(SafeRedirect)

    def reachable(self, url: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return False
        host = host_key(parts.netloc)
        if self.site and host == self.site:
            return True                       # the site the user asked for, even on a local address
        if host not in self._public:
            self._public[host] = public_host(parts.netloc)
        return self._public[host]

    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parts = urllib.parse.urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self.robots:
            rp = urllib.robotparser.RobotFileParser()
            status, body, _, _ = self.get(origin + "/robots.txt", limit=512 * 1024, check_robots=False)
            if status == 200 and body:
                rp.parse(body.decode("utf-8", "replace").splitlines())
                self.robots[origin] = rp
            else:
                self.robots[origin] = None
        rp = self.robots[origin]
        return True if rp is None else rp.can_fetch(USER_AGENT, url)

    def sitemaps(self, origin: str) -> list[str]:
        rp = self.robots.get(origin)
        found = [urllib.parse.urljoin(origin + "/", u) for u in ((rp.site_maps() or []) if rp else [])]
        return found or [origin + "/sitemap.xml", origin + "/sitemap_index.xml", origin + "/wp-sitemap.xml"]

    def get(self, url: str, limit: int = MAX_HTML_BYTES, check_robots: bool = True
            ) -> tuple[int, bytes, str, str]:
        """→ (status, body, content type, final url). Status 0 = network error, -1 = blocked by robots.txt."""
        if not self.reachable(url):
            log(f"  ! {url}: not the requested site and not a public host — skipped", self.verbose)
            return -2, b"", "", url
        if check_robots and not self.allowed(url):
            return -1, b"", "", url
        wait = self.delay - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.monotonic()
        self.requests += 1
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip",
                                                       "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
                                                       "Accept-Language": "de,en;q=0.7"})
            with self.opener.open(req, timeout=TIMEOUT) as resp:
                body = resp.read(limit + 1)
                if resp.headers.get("Content-Encoding") == "gzip":
                    body = gunzip(body, limit)
                ctype = resp.headers.get("Content-Type", "")
                return resp.status, body[:limit] if len(body) > limit else body, ctype, resp.geturl()
        except urllib.error.HTTPError as exc:
            return exc.code, b"", exc.headers.get("Content-Type", "") if exc.headers else "", url
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError) as exc:
            log(f"  ! {url}: {exc}", self.verbose)
            return 0, b"", "", url


def decode(body: bytes, ctype: str) -> str:
    m = re.search(r"charset=([\w-]+)", ctype or "", re.I) or re.search(rb'<meta[^>]+charset=["\']?([\w-]+)', body[:4096], re.I)
    enc = m.group(1) if m else "utf-8"
    enc = enc.decode() if isinstance(enc, bytes) else enc
    try:
        return body.decode(enc, "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


# ─── HTML extraction ──────────────────────────────────────────────────────────

class PageParser(HTMLParser):
    """Collects what a redesign needs from one HTML page, without third-party libraries."""

    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.title = ""
        self.lang = ""
        self.meta: dict[str, str] = {}
        self.canonical = ""
        self.headings: list[dict[str, Any]] = []
        self.blocks: list[dict[str, str]] = []
        self.links: list[dict[str, str]] = []
        self.images: list[dict[str, str]] = []
        self.forms: list[dict[str, Any]] = []
        self.jsonld: list[str] = []
        self.css_inline: list[str] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []
        self.viewport = False
        self._stack: list[str] = []
        self._skip = 0
        self._buf: list[str] = []
        self._heading: list[str] | None = None
        self._heading_level = 0
        self._link: dict[str, str] | None = None
        self._script_type = ""
        self._script_buf: list[str] = []
        self._in_title = False
        self._in_style = False
        self._form: dict[str, Any] | None = None

    def region(self) -> str:
        for tag in reversed(self._stack):
            if tag in REGIONS:
                return tag
        return "main"

    def flush(self) -> None:
        text = clean("".join(self._buf))
        self._buf = []
        if text and len(text) > 1:
            self.blocks.append({"text": text, "region": self.region()})

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "")
        if tag in ("meta",):
            key = (a.get("name") or a.get("property") or a.get("itemprop") or "").lower()
            if key:
                self.meta[key] = clean(a.get("content", ""))
            if key == "viewport":
                self.viewport = True
            return
        if tag == "link":
            rel = a.get("rel", "").lower()
            href = normalize_url(a.get("href", ""), self.base) if a.get("href") else None
            if "canonical" in rel and href:
                self.canonical = href
            if "stylesheet" in rel and href:
                self.stylesheets.append(href)
            if "icon" in rel and href:
                self.meta.setdefault("icon", href)
            return
        if tag == "script":
            self._script_type = a.get("type", "").lower()
            self._script_buf = []
            if a.get("src"):
                src = normalize_url(a["src"], self.base)
                if src:
                    self.scripts.append(src)
        if tag == "style":
            self._in_style = True
        if tag == "title":
            self._in_title = True
        if tag in SKIP_TAGS:
            self._skip += 1
        if a.get("style"):
            self.css_inline.append(a["style"])
        if self._skip:
            if tag not in ("br", "img", "meta", "link", "input", "hr", "source"):
                self._stack.append(tag)
            return
        if tag in BLOCK_TAGS:
            self.flush()
        elif tag in INLINE_GAP:
            self._buf.append(" ")
            if self._heading is not None:
                self._heading.append(" ")
        if re.fullmatch(r"h[1-6]", tag):
            self._heading, self._heading_level = [], int(tag[1])
        if tag == "a":
            href = a.get("href", "").strip()
            self._link = {"href": href, "text": "", "title": a.get("title", "")}
        if tag in ("img", "source"):
            src = a.get("src") or a.get("data-src") or a.get("data-lazy-src") or ""
            srcset = a.get("srcset") or a.get("data-srcset") or ""
            if not src and srcset:
                src = srcset.split(",")[-1].strip().split(" ")[0]
            full = normalize_url(src, self.base) if src and not src.startswith("data:") else None
            if full:
                self.images.append({"src": full, "alt": clean(a.get("alt", "")), "region": self.region(),
                                    "hint": clean(" ".join([a.get("class", ""), a.get("id", "")]))})
        if tag == "form":
            self._form = {"action": a.get("action", ""), "method": a.get("method", "get").lower(), "fields": []}
        if tag in ("input", "textarea", "select") and self._form is not None:
            if a.get("type", "").lower() not in ("hidden", "submit", "button"):
                self._form["fields"].append({"name": a.get("name", ""), "type": a.get("type", tag),
                                             "required": "required" in a, "label": a.get("placeholder", "")})
        if tag not in ("br", "img", "meta", "link", "input", "hr", "source"):
            self._stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            if "ld+json" in self._script_type:
                self.jsonld.append("".join(self._script_buf))
            self._script_type = ""
        if tag == "style":
            self._in_style = False
        if tag == "title":
            self._in_title = False
        if tag in SKIP_TAGS and self._skip:
            self._skip -= 1
        if tag in self._stack:
            while self._stack:
                if self._stack.pop() == tag:
                    break
        if self._skip:
            return
        if re.fullmatch(r"h[1-6]", tag) and self._heading is not None:
            text = clean("".join(self._heading))
            if text:
                self.headings.append({"level": self._heading_level, "text": text})
            self._heading = None
        if tag == "a" and self._link is not None:
            self._link["text"] = clean(self._link["text"])
            self.links.append(self._link)
            self._link = None
        if tag == "form" and self._form is not None:
            self.forms.append(self._form)
            self._form = None
        if tag in BLOCK_TAGS:
            self.flush()

    def handle_data(self, data: str) -> None:
        if self._script_type:
            self._script_buf.append(data)
            return
        if self._in_style:
            self.css_inline.append(data)
            return
        if self._in_title:
            self.title += data
            return
        if self._skip:
            return
        self._buf.append(data)
        if self._heading is not None:
            self._heading.append(data)
        if self._link is not None:
            self._link["text"] += data

    def close(self) -> None:
        super().close()
        self.flush()


def parse_jsonld(raw: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for n in node:
                walk(n)
        elif isinstance(node, dict):
            if "@graph" in node:
                walk(node["@graph"])
            if "@type" in node:
                out.append(node)

    for chunk in raw:
        try:
            walk(json.loads(chunk.strip()))
        except ValueError:
            continue
    return out


def page_record(url: str, status: int, text_html: str) -> tuple[dict[str, Any], PageParser]:
    p = PageParser(url)
    try:
        p.feed(text_html)
        p.close()
    except Exception as exc:  # malformed HTML must never stop the crawl
        log(f"  ! parse error {url}: {exc}")
    visible = " ".join(b["text"] for b in p.blocks)
    rec = {
        "url": url,
        "path": url_path(url),
        "status": status,
        "title": clean(p.title),
        "lang": p.lang,
        "description": p.meta.get("description", ""),
        "og": {k: v for k, v in p.meta.items() if k.startswith("og:")},
        "canonical": p.canonical,
        "headings": p.headings,
        "blocks": p.blocks,
        "text_chars": len(visible),
        "js_rendered": len(visible) < THIN_TEXT,
        "images": p.images,
        "forms": p.forms,
        "jsonld": parse_jsonld(p.jsonld),
        "viewport": p.viewport,
        "generator": p.meta.get("generator", ""),
    }
    return rec, p


# ─── crawl ────────────────────────────────────────────────────────────────────

def priority_of(url: str) -> int:
    path = urllib.parse.urlsplit(url).path.lower()
    if path in ("", "/"):
        return 0
    for i, word in enumerate(PRIORITY):
        if word in path:
            return 1 + i
    return 100 + path.count("/")


def sitemap_urls(fetcher: Fetcher, origin: str, site: str, limit: int = 500) -> list[str]:
    found: list[str] = []
    queue = fetcher.sitemaps(origin)
    seen: set[str] = set()
    while queue and len(found) < limit and len(seen) < 12:
        sm = queue.pop(0)
        if sm in seen:
            continue
        seen.add(sm)
        status, body, ctype, _ = fetcher.get(sm, limit=8 * 1024 * 1024)
        if status != 200 or not body:
            continue
        if sm.endswith(".gz"):
            body = gunzip(body, 8 * 1024 * 1024)
        text = body.decode("utf-8", "replace")
        locs = [html.unescape(x.strip()) for x in re.findall(r"<loc>\s*([^<]+?)\s*</loc>", text)]
        if "<sitemapindex" in text:
            queue.extend(locs)
            continue
        for loc in locs:
            u = normalize_url(loc)
            if u and host_key(urllib.parse.urlsplit(u).netloc) == site:
                found.append(u)
    return found


def colors_and_fonts(css: str) -> tuple[list[str], list[str]]:
    colors = Counter()
    for m in re.finditer(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b", css):
        h = m.group(1).lower()
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        if max(r, g, b) - min(r, g, b) < 18:      # greys, black and white say nothing about the brand
            continue
        colors[f"#{h}"] += 1
    for m in re.finditer(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", css):
        r, g, b = (int(x) for x in m.groups())
        if max(r, g, b) <= 255 and max(r, g, b) - min(r, g, b) >= 18:
            colors[f"#{r:02x}{g:02x}{b:02x}"] += 1
    fonts = Counter()
    generic = {"sans-serif", "serif", "monospace", "inherit", "initial", "system-ui", "cursive", "-apple-system",
               "blinkmacsystemfont", "segoe ui", "arial", "helvetica", "helvetica neue", "roboto", "times new roman",
               "fontawesome", "font awesome", "dashicons", "icomoon", "var(", "unset", "ui-sans-serif"}
    for m in re.finditer(r"font-family\s*:\s*([^;}{]+)", css, re.I):
        first = m.group(1).split(",")[0].strip().strip("'\"").strip()
        if first and first.lower() not in generic and not first.lower().startswith(("var(", "font awesome")):
            fonts[first] += 1
    return [c for c, _ in colors.most_common(8)], [f for f, _ in fonts.most_common(4)]


def render_pages(urls: list[str], verbose: bool) -> dict[str, str]:
    """HTML after JavaScript, via Node + Playwright when both are available (Wix, Jimdo, SPA sites)."""
    node = shutil.which("node")
    if not node or not urls:
        return {}
    script = r"""
const req = require; let pw;
try { pw = req('playwright'); } catch (e) { try { pw = req('@playwright/test'); } catch (e2) { process.exit(3); } }
(async () => {
  const urls = JSON.parse(process.argv[2]); const out = {};
  const browser = await pw.chromium.launch(process.env.OC_CHROMIUM ? {executablePath: process.env.OC_CHROMIUM} : {});
  const page = await browser.newPage({userAgent: 'OneCommandRedesign/1.0'});
  for (const u of urls) {
    try { await page.goto(u, {waitUntil: 'networkidle', timeout: 30000}); out[u] = await page.content(); }
    catch (e) { out[u] = null; }
  }
  await browser.close(); process.stdout.write(JSON.stringify(out));
})().catch(() => process.exit(4));
"""
    if not os.environ.get("OC_CHROMIUM") and Path("/opt/pw-browsers/chromium").exists():
        os.environ["OC_CHROMIUM"] = "/opt/pw-browsers/chromium"
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "render.cjs"
        path.write_text(script, encoding="utf-8")
        try:
            res = subprocess.run([node, str(path), json.dumps(urls)], capture_output=True, text=True,
                                 timeout=60 + 35 * len(urls), env=os.environ.copy())
        except (subprocess.TimeoutExpired, OSError) as exc:
            log(f"  ! rendering failed: {exc}", verbose)
            return {}
    if res.returncode != 0:
        log("  ○ JavaScript pages not rendered (node + playwright not available) — read them with a browser",
            verbose)
        return {}
    try:
        return {u: h for u, h in json.loads(res.stdout).items() if h}
    except ValueError:
        return {}


def download(fetcher: Fetcher, url: str, dest_dir: Path, limit: int) -> dict[str, Any] | None:
    status, body, ctype, _ = fetcher.get(url, limit=limit)
    if status != 200 or not body or len(body) >= limit:
        return None
    if len(body) < 1500 and not url.lower().endswith(".svg"):       # tracking pixels, spacers
        return None
    name = Path(urllib.parse.urlsplit(url).path).name or "file"
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name)[-80:]
    digest = hashlib.sha1(url.encode()).hexdigest()[:8]
    dest = dest_dir / f"{digest}-{name}"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(body)
    return {"file": str(dest), "bytes": len(body), "content_type": ctype.split(";")[0]}


def crawl(start: str, out_dir: Path, max_pages: int, delay: float, images: bool, max_images: int,
          docs: bool, render: bool, respect_robots: bool, verbose: bool) -> dict[str, Any]:
    start_url = normalize_url(start if "://" in start else f"https://{start}")
    if not start_url:
        raise SystemExit(f"[redesign] not a web address: {start}")
    fetcher = Fetcher(delay, verbose, respect_robots, site=host_key(urllib.parse.urlsplit(start_url).netloc))
    findings: list[dict[str, str]] = []
    status, body, ctype, final = fetcher.get(start_url)
    if status == 0 and start_url.startswith("https://"):
        http_url = "http://" + start_url[len("https://"):]
        status, body, ctype, final = fetcher.get(http_url)
        if status == 200:
            findings.append({"severity": "high", "topic": "security",
                             "finding": "Die Seite ist nicht per HTTPS erreichbar."})
    if status == -1:
        raise SystemExit(f"[redesign] robots.txt forbids reading {start_url} — ask the operator for the content")
    if status != 200:
        raise SystemExit(f"[redesign] {start_url} answered {status or 'no connection'} — check the address")
    final = normalize_url(final) or start_url
    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(final))
    site = host_key(urllib.parse.urlsplit(final).netloc)
    fetcher.site = site
    if final.startswith("http://"):
        findings.append({"severity": "high", "topic": "security", "finding": "Kein HTTPS — die Seite lädt unverschlüsselt."})

    queue: list[str] = [final]
    queued: set[str] = {final}
    for u in sitemap_urls(fetcher, origin, site):
        if u not in queued:
            queue.append(u)
            queued.add(u)
    pages: list[dict[str, Any]] = []
    broken: list[dict[str, Any]] = []
    blocked: list[str] = []
    documents: dict[str, dict[str, Any]] = {}
    external_hosts: Counter = Counter()
    social: dict[str, str] = {}
    css_text: list[str] = []
    stylesheets: list[str] = []
    all_scripts: set[str] = set()
    image_refs: dict[str, dict[str, Any]] = {}
    generator = ""
    prefetched = {final: (status, body, ctype)}
    while queue and len(pages) < max_pages:
        queue.sort(key=priority_of)
        url = queue.pop(0)
        if url in prefetched:
            st, data, ct = prefetched.pop(url)
        else:
            st, data, ct, real = fetcher.get(url)
            if st == -1:
                blocked.append(url)
                continue
            real_n = normalize_url(real)
            if real_n and real_n != url and host_key(urllib.parse.urlsplit(real_n).netloc) != site:
                continue
        if st != 200:
            if st in (404, 410, 500, 502, 503):
                broken.append({"url": url, "status": st})
            continue
        if "html" not in (ct or "text/html").lower():
            continue
        rec, parser = page_record(url, st, decode(data, ct))
        log(f"  · {rec['path']}  ({rec['text_chars']} Zeichen)", verbose)
        pages.append(rec)
        css_text.extend(parser.css_inline)
        stylesheets.extend(parser.stylesheets)
        all_scripts.update(parser.scripts)
        if not generator:
            generator = rec["generator"]
        for img in rec["images"]:
            image_refs.setdefault(img["src"], {**img, "pages": []})["pages"].append(rec["path"])
        for link in parser.links:
            href = link["href"]
            if href.lower().startswith(("mailto:", "tel:", "javascript:", "#", "whatsapp:", "sms:")):
                continue
            target = normalize_url(href, url)
            if not target:
                continue
            thost = urllib.parse.urlsplit(target).netloc
            for key, name in SOCIAL.items():
                if key in thost.lower() and name not in social:
                    social[name] = target
            if host_key(thost) != site:
                external_hosts[host_key(thost)] += 1
                continue
            low = urllib.parse.urlsplit(target).path.lower()
            if low.endswith(DOC_EXT):
                documents.setdefault(target, {"url": target, "text": link["text"], "found_on": rec["path"]})
                continue
            if low.endswith(SKIP_EXT) or "/wp-json/" in low or "/feed" in low or "/wp-admin" in low:
                continue
            if target not in queued:
                queued.add(target)
                queue.append(target)

    if render:
        thin = [p["url"] for p in pages if p["js_rendered"]][:20]
        rendered = render_pages(thin, verbose)
        for i, p in enumerate(pages):
            if p["url"] in rendered:
                rec, parser = page_record(p["url"], 200, rendered[p["url"]])
                rec["rendered"] = True
                pages[i] = rec
                css_text.extend(parser.css_inline)
                for img in rec["images"]:
                    image_refs.setdefault(img["src"], {**img, "pages": []})["pages"].append(rec["path"])

    for sheet in list(dict.fromkeys(stylesheets))[:8]:
        shost = host_key(urllib.parse.urlsplit(sheet).netloc)
        if "fonts.googleapis.com" in sheet:
            continue
        if shost == site:
            st, data, ct, _ = fetcher.get(sheet, limit=2 * 1024 * 1024)
            if st == 200:
                css_text.append(decode(data, ct))
    colors, fonts = colors_and_fonts("\n".join(css_text))

    # Global blocks (header, footer, cookie banner) appear on most pages — kept once, not per page.
    counts = Counter(b["text"] for p in pages for b in {x["text"]: x for x in p["blocks"]}.values())
    threshold = max(2, int(len(pages) * 0.6))
    global_blocks = sorted({t for t, n in counts.items() if n >= threshold and len(pages) > 2})
    for p in pages:
        p["blocks"] = [b for b in p["blocks"] if b["text"] not in global_blocks]

    raw_html_hint = " ".join([*all_scripts, *stylesheets, *(i for i in image_refs)]).lower()
    platform = generator
    if not platform:
        platform = next((name for marker, name in GENERATORS if marker in raw_html_hint), "")

    image_list = sorted(image_refs.values(), key=lambda i: (i["region"] != "main", -len(i["pages"])))
    saved_images: list[dict[str, Any]] = []
    if images:
        for img in image_list[:max_images]:
            info = download(fetcher, img["src"], out_dir / "images", MAX_IMAGE_BYTES)
            if info:
                saved_images.append({**img, **info})
                if info["bytes"] > 500 * 1024 and not img["src"].lower().endswith(".svg"):
                    findings.append({"severity": "medium", "topic": "performance",
                                     "finding": f"Bild {Path(img['src']).name} ist {info['bytes'] // 1024} KB groß."})
    saved_docs: list[dict[str, Any]] = []
    for doc in list(documents.values())[:15]:
        if docs:
            info = download(fetcher, doc["url"], out_dir / "documents", MAX_DOC_BYTES)
            saved_docs.append({**doc, **(info or {"file": None})})
        else:
            saved_docs.append({**doc, "file": None})

    paths = [p["path"].lower() for p in pages]
    if not any(re.search(r"impressum|imprint", p) for p in paths):
        findings.append({"severity": "high", "topic": "legal",
                         "finding": "Kein Impressum gefunden (§ 5 DDG verlangt es für geschäftliche Seiten)."})
    if not any(re.search(r"datenschutz|privacy", p) for p in paths):
        findings.append({"severity": "high", "topic": "legal", "finding": "Keine Datenschutzerklärung gefunden (Art. 13 DSGVO)."})
    if any("fonts.googleapis.com" in s for s in stylesheets):
        findings.append({"severity": "high", "topic": "privacy",
                         "finding": "Google Fonts werden von Google-Servern geladen (Übermittlung der IP-Adresse, "
                                    "LG München I, 20.01.2022, 3 O 17493/20) — im Neubau lokal ausliefern."})
    trackers = [h for h in {host_key(urllib.parse.urlsplit(s).netloc) for s in all_scripts}
                if h and h != site]
    if trackers:
        findings.append({"severity": "medium", "topic": "privacy",
                         "finding": "Skripte von Drittanbietern: " + ", ".join(sorted(trackers)[:10])})
    missing_desc = [p["path"] for p in pages if not p["description"]]
    if missing_desc:
        findings.append({"severity": "medium", "topic": "seo",
                         "finding": f"{len(missing_desc)} von {len(pages)} Seiten ohne Meta-Beschreibung."})
    titles = Counter(p["title"] for p in pages if p["title"])
    dup = [t for t, n in titles.items() if n > 1]
    if dup:
        findings.append({"severity": "low", "topic": "seo", "finding": f"{len(dup)} Seitentitel kommen mehrfach vor."})
    no_h1 = [p["path"] for p in pages if not any(h["level"] == 1 for h in p["headings"])]
    if no_h1:
        findings.append({"severity": "low", "topic": "seo", "finding": f"{len(no_h1)} Seiten ohne H1-Überschrift."})
    if pages and not all(p["viewport"] for p in pages):
        findings.append({"severity": "high", "topic": "mobile",
                         "finding": "Mindestens eine Seite hat kein Viewport-Meta-Tag — nicht für Handys gebaut."})
    no_alt = [i for i in image_list if not i["alt"]]
    if image_list and len(no_alt) / len(image_list) > 0.2:
        findings.append({"severity": "medium", "topic": "accessibility",
                         "finding": f"{len(no_alt)} von {len(image_list)} Bildern ohne Alternativtext."})
    if broken:
        findings.append({"severity": "medium", "topic": "quality", "finding": f"{len(broken)} kaputte interne Links."})
    js = [p["path"] for p in pages if p["js_rendered"] and not p.get("rendered")]
    if js:
        findings.append({"severity": "info", "topic": "crawl",
                         "finding": f"{len(js)} Seiten liefern ohne JavaScript kaum Text — mit dem Browser lesen und "
                                    f"per 'redesign.py add-page' ergänzen: {', '.join(js[:8])}"})
    if blocked:
        findings.append({"severity": "info", "topic": "crawl",
                         "finding": f"robots.txt sperrt {len(blocked)} Seiten — nicht gelesen."})

    return {
        "source_url": final,
        "site": site,
        "crawled_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "platform": platform,
        "lang": next((p["lang"] for p in pages if p["lang"]), ""),
        "pages": pages,
        "global_blocks": global_blocks,
        "documents": saved_docs,
        "images": saved_images if images else [{**i, "file": None} for i in image_list[:max_images]],
        "social": social,
        "external_hosts": dict(external_hosts.most_common(30)),
        "brand": {"colors": colors, "fonts": fonts,
                  "google_fonts": any("fonts.googleapis.com" in s for s in stylesheets)},
        "broken_links": broken,
        "blocked_by_robots": blocked,
        "findings": findings,
        "requests": fetcher.requests,
        "queued_not_read": max(0, len(queue)),
    }


def cmd_crawl(args: argparse.Namespace) -> int:
    if is_google_link(args.url):
        return run_profile(args)
    out = Path(args.out_dir)
    log(f"[redesign] reading {args.url} (max {args.max_pages} pages)", not args.quiet)
    data = crawl(args.url, out, args.max_pages, args.delay, not args.no_images, args.max_images,
                 not args.no_documents, not args.no_render, not args.ignore_robots, not args.quiet)
    write_json(out / "site.json", data)
    js = sum(1 for p in data["pages"] if p["js_rendered"] and not p.get("rendered"))
    print(f"[redesign] {len(data['pages'])} pages, {len(data['images'])} images, {len(data['documents'])} documents, "
          f"{len(data['findings'])} findings{f', {js} pages need a browser' if js else ''} → {out / 'site.json'}")
    return 0


def cmd_add_page(args: argparse.Namespace) -> int:
    """Add a page read with a browser (JavaScript sites) or a document's text (PDF menu) to site.json."""
    out = Path(args.out_dir)
    data = read_json(out / "site.json")
    text = Path(args.text_file).read_text(encoding="utf-8")
    url = normalize_url(args.url) or args.url
    blocks = [{"text": clean(t), "region": "main"} for t in re.split(r"\n\s*\n|\n", text) if clean(t)]
    headings = [{"level": 2, "text": clean(t.lstrip("# "))} for t in text.splitlines() if t.startswith("#")]
    rec = {"url": url, "path": url_path(url), "status": 200, "title": args.title or "", "lang": data.get("lang", ""),
           "description": "", "og": {}, "canonical": "", "headings": headings, "blocks": blocks,
           "text_chars": sum(len(b["text"]) for b in blocks), "js_rendered": False, "rendered": True,
           "added_by": args.via, "images": [], "forms": [], "jsonld": [], "viewport": True, "generator": ""}
    data["pages"] = [p for p in data["pages"] if p["url"] != url] + [rec]
    write_json(out / "site.json", data)
    print(f"[redesign] added {rec['path']} ({rec['text_chars']} characters, via {args.via})")
    return 0


# ─── Google business profile (share.google, Maps links) ───────────────────────
#
# Many small businesses have no website of their own — only a Google business profile. A share.google link, a
# maps.app.goo.gl link or a google.com/maps/place URL is read as the "old site": name, address, phone, opening
# hours, category, website, rating (aggregate only), photos. Three ways, best first:
#   1. Places API (New) when GOOGLE_MAPS_API_KEY is set — Google's own interface for this data;
#   2. the profile page rendered once with Playwright (one page, no crawling of Google);
#   3. the profile text copied with a browser (--from-text) when neither works (consent wall, no Node).
# Single reviews and reviewer names are never read or stored.

# Places API types → industry blueprint (the profile's category text goes through blueprint.detect as well).
GOOGLE_TYPES = {"hair_salon": "beauty-salon", "hair_care": "beauty-salon", "beauty_salon": "beauty-salon",
                "barber_shop": "beauty-salon", "nail_salon": "beauty-salon", "spa": "beauty-salon",
                "restaurant": "restaurant", "cafe": "restaurant", "bar": "restaurant", "meal_takeaway": "restaurant",
                "lawyer": "law-firm", "dentist": "medical-practice", "doctor": "medical-practice",
                "physiotherapist": "medical-practice", "accounting": "tax-advisor",
                "real_estate_agency": "real-estate-agency", "gym": "fitness-studio", "fitness_center": "fitness-studio",
                "lodging": "hotel", "hotel": "hotel", "plumber": "trades", "electrician": "trades",
                "roofing_contractor": "trades", "painter": "trades", "general_contractor": "trades"}
GOOGLE_SHORT_HOSTS = {"share.google", "maps.app.goo.gl", "goo.gl", "g.page", "g.co"}
RE_GOOGLE_HOST = re.compile(r"^(?:[a-z0-9-]+\.)*google\.(?:[a-z]{2,3}|co\.[a-z]{2}|com\.[a-z]{2})$")
WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
WEEKDAYS_EN = {"monday": "Montag", "tuesday": "Dienstag", "wednesday": "Mittwoch", "thursday": "Donnerstag",
               "friday": "Freitag", "saturday": "Samstag", "sunday": "Sonntag"}
RE_RATING = (re.compile(r"(?<![\d:.,])([1-5][,.]\d)\s*(?:★+|☆+|Sterne?)?\s*\(\s*(\d{1,3}(?:[.,]\d{3})*|\d+)\s*\)"),
             re.compile(r"(?<![\d:.,])([1-5][,.]\d)\b[^\n\d]{0,30}?(\d{1,3}(?:[.,]\d{3})*|\d+)\s*"
                        r"(?:Google-)?(?:Rezensionen|Rezension|Bewertungen|Bewertung|reviews?)", re.I))
RE_WEBSITE = re.compile(r"(?<![@\w.])((?:https?://)?(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24}"
                        r"(?:/[^\s,;]*)?)(?![\w@])", re.I)
NOT_WEBSITE_SUFFIX = re.compile(r"\.(?:jpe?g|png|gif|webp|svg|pdf|docx?|xlsx?|html?|php|js|css)(?:/|$)", re.I)
PROFILE_UI_WORDS = re.compile(r"^(?:Route|Speichern|Teilen|In der Nähe|An Smartphone senden|Übersicht|Rezensionen|"
                              r"Info|Fotos|Website|Webseite|Anrufen|Termin|Termin vereinbaren|Online-Termin|"
                              r"Öffnungszeiten|Geöffnet|Geschlossen|Schließt|Öffnet|Plus Code|Directions|Save|"
                              r"Share|Nearby|Overview|Reviews|About|Photos|Call|Mehr|Weniger)\b", re.I)

RENDER_PROFILE_JS = r"""
const req = require; let pw;
try { pw = req('playwright'); } catch (e) { try { pw = req('@playwright/test'); } catch (e2) { process.exit(3); } }
(async () => {
  const url = process.argv[2];
  const browser = await pw.chromium.launch(process.env.OC_CHROMIUM ? {executablePath: process.env.OC_CHROMIUM} : {});
  const ctx = await browser.newContext({locale: 'de-DE', viewport: {width: 1280, height: 900}});
  // Google's own "reject all" consent choice, so the profile opens without tracking consent.
  await ctx.addCookies([{name: 'SOCS', value: 'CAESEwgDEgk0ODE3Nzk3MjQaAmRlIAEaBgiA_LyaBg', domain: '.google.com',
                         path: '/', secure: true, sameSite: 'Lax'}]);
  const page = await ctx.newPage();
  await page.goto(url, {waitUntil: 'domcontentloaded', timeout: 45000});
  for (const label of ['Alle ablehnen', 'Reject all']) {
    const b = page.getByRole('button', {name: label});
    if (await b.count()) { await b.first().click().catch(() => {}); await page.waitForTimeout(1500); break; }
  }
  await page.waitForSelector('h1', {timeout: 20000}).catch(() => {});
  await page.waitForTimeout(2500);
  const data = await page.evaluate(() => {
    const q = (s) => document.querySelector(s);
    const attr = (s, a) => { const el = q(s); return el ? el.getAttribute(a) : null; };
    const labels = [...document.querySelectorAll('[aria-label]')].map(e => e.getAttribute('aria-label'))
      .filter(t => t && t.length < 400);
    const rows = [...document.querySelectorAll('table tr')].map(r => r.innerText.replace(/\s+/g, ' ').trim())
      .filter(Boolean);
    const main = q('[role="main"]') || document.body;
    return {
      url: location.href, title: document.title,
      name: q('h1') ? q('h1').innerText : null,
      address: attr('button[data-item-id="address"]', 'aria-label'),
      phone: attr('button[data-item-id^="phone:tel:"]', 'data-item-id'),
      website: attr('a[data-item-id="authority"]', 'href'),
      category: q('button[jsaction*="category"]') ? q('button[jsaction*="category"]').innerText : null,
      labels, rows,
      text: main.innerText.slice(0, 20000),
      images: [...new Set([...document.querySelectorAll('img')].map(i => i.src)
        .filter(s => /googleusercontent\.com\/(p|gps-cs-s|gps-proxy)\//.test(s)))].slice(0, 40),
    };
  });
  await browser.close();
  process.stdout.write(JSON.stringify(data));
})().catch((e) => { process.stderr.write(String(e)); process.exit(4); });
"""


def is_google_link(url: str) -> bool:
    """A Google share link, a Maps link or a Google search result for a business — not a normal website."""
    parts = urllib.parse.urlsplit(url if "://" in url else f"https://{url}")
    host = parts.netloc.lower().split("@")[-1].split(":")[0]
    if host in GOOGLE_SHORT_HOSTS:
        return True
    if host.startswith("maps.google."):
        return True
    if RE_GOOGLE_HOST.match(host):
        path = parts.path.lower()
        query = urllib.parse.parse_qs(parts.query)
        return path.startswith(("/maps", "/share.google", "/search", "/url")) and (
            path.startswith(("/maps", "/share.google")) or "kgmid" in query or "q" in query or "cid" in query)
    return False


def resolve_google_link(url: str, verbose: bool, check_public: bool = True, max_hops: int = 8) -> tuple[str, list[str]]:
    """Follows a short link hop by hop (no automatic redirects) → (final URL, hops).

    Every hop must be a public host (SSRF guard). Google's consent page carries the real target in `continue`;
    a page that answers 200 with a meta/JavaScript redirect is followed too. Network errors end the walk — the
    caller then works with the last URL reached."""

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(NoRedirect)
    current = url if "://" in url else f"https://{url}"
    hops = [current]
    for _ in range(max_hops):
        parts = urllib.parse.urlsplit(current)
        if parts.netloc.lower().startswith("consent.google."):
            target = (urllib.parse.parse_qs(parts.query).get("continue") or [""])[0]
            if not target:
                break
            current = target
            hops.append(current)
            continue
        if parts.scheme not in ("http", "https") or (check_public and not public_host(parts.netloc)):
            log(f"  ! {current}: not a public host — stopped", verbose)
            break
        if not (parts.netloc.lower().split(":")[0] in GOOGLE_SHORT_HOSTS) and is_google_link(current) \
                and "/share.google" not in parts.path and "/url" != parts.path:
            break                                        # a Maps or search URL — the profile itself
        req = urllib.request.Request(current, headers={"User-Agent": "Mozilla/5.0 (compatible; " + USER_AGENT + ")",
                                                       "Accept-Language": "de,en;q=0.7"})
        try:
            with opener.open(req, timeout=TIMEOUT) as resp:
                body = resp.read(256 * 1024).decode("utf-8", "replace")
                nxt = ""
                m = re.search(r'http-equiv=["\']?refresh["\']?[^>]*url=([^"\'>]+)', body, re.I) \
                    or re.search(r'(?:window\.)?location(?:\.href)?\s*=\s*["\']([^"\']+)', body) \
                    or re.search(r'<a [^>]*href=["\'](https?://[^"\']*google\.[^"\']+)', body)
                if m:
                    nxt = html.unescape(m.group(1))
        except urllib.error.HTTPError as exc:
            nxt = exc.headers.get("Location", "") if exc.headers and 300 <= exc.code < 400 else ""
            if not nxt:
                log(f"  ! {current}: HTTP {exc.code}", verbose)
                break
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError) as exc:
            log(f"  ! {current}: {exc}", verbose)
            break
        if not nxt:
            break
        nxt = urllib.parse.urljoin(current, nxt)
        if nxt in hops:
            break
        current = nxt
        hops.append(current)
    # google.com/url?q=… wraps the target
    parts = urllib.parse.urlsplit(current)
    if parts.path == "/url":
        target = (urllib.parse.parse_qs(parts.query).get("q") or urllib.parse.parse_qs(parts.query).get("url") or [""])[0]
        if target:
            current = target
            hops.append(current)
    return current, hops


def parse_google_url(url: str) -> dict[str, Any]:
    """What a Maps / search URL itself says: name, coordinates, place ids."""
    parts = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qs(parts.query)
    path = urllib.parse.unquote(parts.path)
    info: dict[str, Any] = {}
    m = re.search(r"/maps/place/([^/@]+)", path)
    if m:
        info["name"] = clean(m.group(1).replace("+", " "))
    elif query.get("q") and not query["q"][0].startswith("place_id:"):
        info["name"] = clean(query["q"][0])
    elif query.get("query"):
        info["name"] = clean(query["query"][0])
    m = re.search(r"@(-?\d+\.\d+),(-?\d+\.\d+)", path) or re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", url)
    if m:
        info["lat"], info["lng"] = float(m.group(1)), float(m.group(2))
    if query.get("cid"):
        info["cid"] = query["cid"][0]
    elif query.get("ludocid"):
        info["cid"] = query["ludocid"][0]
    else:
        m = re.search(r"0x[0-9a-f]+:(0x[0-9a-f]+)", url)
        if m:
            info["cid"] = str(int(m.group(1), 16))
    if query.get("query_place_id"):
        info["place_id"] = query["query_place_id"][0]
    elif query.get("q") and query["q"][0].startswith("place_id:"):
        info["place_id"] = query["q"][0].split(":", 1)[1]
    else:
        m = re.search(r"!1s(ChI[\w-]+)", url)
        if m:
            info["place_id"] = m.group(1)
    if query.get("kgmid"):
        info["kgmid"] = query["kgmid"][0]
    return info


def normalize_hours(entries: list[str]) -> list[str]:
    """'Dienstag, 08:00 bis 18:00, Uhrzeiten kopieren' / 'Tuesday: 8:00 AM – 6:00 PM' → 'Dienstag: 08:00–18:00'."""
    by_day: dict[str, str] = {}
    for raw in entries:
        text = clean(str(raw)).replace(" ", " ").replace(" ", " ")
        for chunk in re.split(r";\s*|\n", text):
            m = re.match(r"\s*([A-Za-zäöüÄÖÜ]+)\s*[,:]?\s*(.+)$", chunk)
            if not m:
                continue
            day = m.group(1)
            day = WEEKDAYS_EN.get(day.lower(), day[:1].upper() + day[1:].lower())
            if day not in WEEKDAYS or day in by_day:
                continue
            value = re.sub(r",?\s*(Uhrzeiten kopieren|Copy open hours).*$", "", m.group(2), flags=re.I).strip(" ,.")
            value = re.sub(r"\s+bis\s+|\s*[-–—]\s*|\s+to\s+", "–", value)
            value = re.sub(r"\b(\d{1,2})\.(\d{2})\b", r"\1:\2", value)
            if re.search(r"geschlossen|closed", value, re.I):
                value = "geschlossen"
            elif re.search(r"24 Stunden|Open 24 hours", value, re.I):
                value = "24 Stunden geöffnet"
            if value and (re.search(r"\d", value) or value in ("geschlossen", "24 Stunden geöffnet")):
                by_day[day] = re.sub(r"\b(\d):", r"0\1:", value)
    return [f"{d}: {by_day[d]}" for d in WEEKDAYS if d in by_day]


def hours_from_text(lines: list[str]) -> list[str]:
    """Weekday lines of a copied profile: 'Dienstag 08:00–18:00' or 'Dienstag' followed by the times."""
    found = []
    for i, line in enumerate(lines):
        word = line.split()[0].strip(",:") if line.split() else ""
        day = WEEKDAYS_EN.get(word.lower(), word)
        if day in WEEKDAYS:
            rest = line[len(word):].strip(" ,:")
            if not rest and i + 1 < len(lines):
                rest = lines[i + 1]
            found.append(f"{day}: {rest}")
    return normalize_hours(found)


def rating_from(text: str) -> tuple[float | None, int | None]:
    for rx in RE_RATING:
        m = rx.search(text)
        if m:
            return float(m.group(1).replace(",", ".")), int(re.sub(r"\D", "", m.group(2)))
    return None, None


def phone_from(value: str) -> str:
    m = RE_PHONE.search(value or "")
    return m.group(0).strip() if m and len(re.sub(r"\D", "", m.group(0))) >= 6 else ""


def tel_href(phone: str) -> str:
    """'0621 524324' → 'tel:+49621524324' (German numbers; international ones keep their prefix)."""
    d = re.sub(r"[^\d+]", "", re.sub(r"\(\s*0\s*\)", "", phone or ""))
    if not d:
        return ""
    if d.startswith("00"):
        d = "+" + d[2:]
    elif d.startswith("0"):
        d = "+49" + d[1:]
    elif not d.startswith("+"):
        d = "+49" + d
    d = re.sub(r"^(\+\d{2})0(?=[1-9])", r"\1", d) if d.startswith("+49") else d   # +490621… → +49621…
    return f"tel:{d}"


def website_from(value: str | None) -> str:
    """A website named in the profile — Google's /url?q= wrapper removed, Google's own hosts skipped."""
    if not value:
        return ""
    value = value.strip()
    parts = urllib.parse.urlsplit(value if "://" in value else f"https://{value}")
    if RE_GOOGLE_HOST.match(parts.netloc.lower().split(":")[0]) and parts.path == "/url":
        value = (urllib.parse.parse_qs(parts.query).get("q") or [""])[0]
        parts = urllib.parse.urlsplit(value)
    host = parts.netloc.lower()
    if not host or is_google_link(value) or RE_GOOGLE_HOST.match(host.split(":")[0]) or "gstatic" in host:
        return ""
    return normalize_url(value if "://" in value else f"https://{value}") or ""


def profile_from_text(text: str, name: str = "") -> dict[str, Any]:
    """The visible text of a profile (rendered page or copied by hand) → profile fields."""
    lines = [clean(x) for x in text.splitlines() if clean(x)]
    prof: dict[str, Any] = {}
    def looks_like_data(x: str) -> bool:
        return bool(rating_from(x)[0] is not None or RE_ADDRESS.search(x) or re.search(r"\b\d{1,2}[:.]\d{2}\b", x)
                    or (phone_from(x) and len(re.sub(r"\D", "", x)) >= 7) or re.fullmatch(r"[\d\s,.()]+", x))
    prof["name"] = name or next((x for x in lines if not PROFILE_UI_WORDS.match(x) and not looks_like_data(x)
                                 and 2 < len(x) < 90), "")
    prof["rating"], prof["review_count"] = rating_from(text)
    joined = "\n".join(lines)
    m = RE_ADDRESS.search(joined)
    prof["address"] = f"{m.group(1).strip()}, {m.group(2)} {m.group(3).strip()}" if m else ""
    prof["phone"] = ""
    for line in lines:
        if RE_ADDRESS.search(line) or re.search(r"\b\d{1,2}[:.]\d{2}\b", line) or DATE_LIKE.search(line):
            continue
        ph = phone_from(line)
        if ph and len(re.sub(r"\D", "", ph)) >= 7:
            prof["phone"] = ph
            break
    prof["website"] = ""
    for m in RE_WEBSITE.finditer(joined):
        cand = m.group(1)
        if not re.match(r"(?:https?://|www\.)", cand, re.I) and cand.split("/")[0] != cand.split("/")[0].lower():
            continue                                   # "St.Ingbert" is a town, not a domain
        if NOT_WEBSITE_SUFFIX.search(m.group(1)) or not re.search(r"[a-z]{2,}$", m.group(1).split("/")[0].split(".")[-1], re.I):
            continue
        site = website_from(m.group(1))
        if site and not any(k in site for k in SOCIAL):
            prof["website"] = site
            break
    prof["hours"] = hours_from_text(lines)
    prof["category"] = ""
    for i, line in enumerate(lines):
        if rating_from(line)[0] is not None:
            for nxt in lines[i + 1:i + 4]:
                if 2 < len(nxt) < 45 and not re.search(r"\d|€", nxt) and not PROFILE_UI_WORDS.match(nxt) \
                        and nxt != prof["name"]:
                    prof["category"] = nxt.split("·")[0].strip()
                    break
            break
    m = re.search(r"(?:^|\s)(€{1,4})(?:\s|$|·)|Preis(?:niveau|e)?:?\s*([\d€\s–-]+€)", joined)
    prof["price_level"] = (m.group(1) or m.group(2) or "").strip() if m else ""
    social = {}
    for m in re.finditer(r"https?://[^\s]+", joined):
        for key, label in SOCIAL.items():
            if key in m.group(0).lower() and label not in social:
                social[label] = m.group(0).rstrip(".,)")
    prof["social"] = social
    services = []
    for i, line in enumerate(lines):
        if re.match(r"^(Leistungen|Dienstleistungen|Services|Angebote)$", line, re.I):
            for nxt in lines[i + 1:i + 25]:
                if PROFILE_UI_WORDS.match(nxt) or len(nxt) > 80 or re.match(r"^(Info|Rezensionen|Fotos)$", nxt):
                    break
                services.append(nxt)
            break
    prof["services"] = services
    return prof


def profile_from_rendered(data: dict[str, Any]) -> dict[str, Any]:
    """The Playwright result → profile fields; the structured attributes win, the page text fills gaps."""
    text = str(data.get("text") or "")
    prof = profile_from_text(text, clean(str(data.get("name") or "")))
    address = clean(re.sub(r"^(Adresse|Address)\s*:\s*", "", str(data.get("address") or ""), flags=re.I))
    if address:
        prof["address"] = address
    phone = str(data.get("phone") or "")
    if phone.startswith("phone:tel:"):
        tel = phone.split("phone:tel:", 1)[1]
        # the number as the profile writes it ("0621 524324") when it is the same number
        if digits(prof.get("phone") or "") != digits(tel):
            prof["phone"] = tel
    site = website_from(data.get("website"))
    if site:
        prof["website"] = site
    if data.get("category"):
        prof["category"] = clean(str(data["category"]))
    hours = normalize_hours([*(data.get("labels") or []), *(data.get("rows") or [])])
    if hours:
        prof["hours"] = hours
    if prof.get("rating") is None:
        for label in data.get("labels") or []:
            r, n = rating_from(label)
            if r is not None:
                prof["rating"], prof["review_count"] = r, n
                break
            m = re.match(r"([1-5][,.]\d)\s*Sterne", label)
            if m:
                prof["rating"] = float(m.group(1).replace(",", "."))
    prof["photos"] = [{"src": u} for u in data.get("images") or []]
    return prof


def places_api_profile(query: str, place: dict[str, Any], key: str, verbose: bool) -> dict[str, Any] | None:
    """Places API (New) Text Search — Google's own interface for business data. The key never appears in logs."""
    fields = ("places.id,places.displayName,places.formattedAddress,places.nationalPhoneNumber,"
              "places.internationalPhoneNumber,places.regularOpeningHours,places.websiteUri,places.rating,"
              "places.userRatingCount,places.googleMapsUri,places.primaryTypeDisplayName,places.types,"
              "places.priceLevel,places.photos,places.businessStatus")
    if place.get("place_id"):
        # The link names the place exactly — Place Details instead of a text search.
        req = urllib.request.Request(
            f"https://places.googleapis.com/v1/places/{urllib.parse.quote(place['place_id'])}?languageCode=de",
            headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": fields.replace("places.", "")})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                found = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8"))
            return place_from_api(found)
        except urllib.error.HTTPError as exc:
            log(f"  ! Places API (details) answered {exc.code} — falling back to the text search", verbose)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            log(f"  ! Places API: {str(exc).replace(key, '***')}", verbose)
    body: dict[str, Any] = {"textQuery": query, "languageCode": "de", "regionCode": "DE", "pageSize": 1}
    if "lat" in place:
        body["locationBias"] = {"circle": {"center": {"latitude": place["lat"], "longitude": place["lng"]},
                                           "radius": 500.0}}
    req = urllib.request.Request("https://places.googleapis.com/v1/places:searchText",
                                 data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-Goog-Api-Key": key,
                                          "X-Goog-FieldMask": fields})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        log(f"  ! Places API answered {exc.code} — check the key and that 'Places API (New)' is enabled", verbose)
        return None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        log(f"  ! Places API: {str(exc).replace(key, '***')}", verbose)
        return None
    places = data.get("places") or []
    return place_from_api(places[0]) if places else None


def place_from_api(p: dict[str, Any]) -> dict[str, Any]:
    hours = normalize_hours((p.get("regularOpeningHours") or {}).get("weekdayDescriptions") or [])
    return {
        "name": (p.get("displayName") or {}).get("text", ""),
        "address": p.get("formattedAddress", "").replace(", Deutschland", "").replace(", Germany", ""),
        "phone": p.get("nationalPhoneNumber") or p.get("internationalPhoneNumber") or "",
        "website": website_from(p.get("websiteUri")),
        "hours": hours,
        "rating": p.get("rating"),
        "review_count": p.get("userRatingCount"),
        "category": (p.get("primaryTypeDisplayName") or {}).get("text", ""),
        "types": p.get("types") or [],
        "price_level": p.get("priceLevel", ""),
        "business_status": p.get("businessStatus", ""),
        "maps_url": p.get("googleMapsUri", ""),
        "place_id": p.get("id", ""),
        # Photo references only — the author attributions (people's names) are not kept.
        "photos": [{"ref": ph.get("name"), "width": ph.get("widthPx")} for ph in (p.get("photos") or [])[:20]
                   if ph.get("name")],
        "services": [],
        "social": {},
    }


def renderable(url: str) -> bool:
    """Only Google's own pages are opened in the browser — an unwrapped redirect to a local host never is."""
    parts = urllib.parse.urlsplit(url)
    host = parts.netloc.lower().split("@")[-1].split(":")[0]
    return parts.scheme in ("http", "https") and is_google_link(url) and (
        host in GOOGLE_SHORT_HOSTS or bool(RE_GOOGLE_HOST.match(host)) or host.startswith("maps.google.")) \
        and public_host(parts.netloc)


def render_profile(url: str, verbose: bool) -> dict[str, Any] | None:
    node = shutil.which("node")
    if not node:
        log("  ○ node not found — the profile cannot be rendered here", verbose)
        return None
    if not os.environ.get("OC_CHROMIUM") and Path("/opt/pw-browsers/chromium").exists():
        os.environ["OC_CHROMIUM"] = "/opt/pw-browsers/chromium"
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "profile.cjs"
        path.write_text(RENDER_PROFILE_JS, encoding="utf-8")
        try:
            res = subprocess.run([node, str(path), url], capture_output=True, text=True, timeout=120,
                                 env=os.environ.copy())
        except (subprocess.TimeoutExpired, OSError) as exc:
            log(f"  ! rendering the profile failed: {exc}", verbose)
            return None
    if res.returncode == 3:
        log("  ○ playwright not installed — the profile cannot be rendered here", verbose)
        return None
    if res.returncode != 0:
        log(f"  ! rendering the profile failed: {res.stderr.strip()[:200]}", verbose)
        return None
    try:
        return json.loads(res.stdout)
    except ValueError:
        return None


def profile_link(profile: dict[str, Any]) -> str:
    """The link the new site shows for the profile: stable ids first, then the user's share link."""
    place = profile.get("place") or {}
    if place.get("cid"):
        return f"https://maps.google.com/?cid={place['cid']}"
    if place.get("place_id"):
        return f"https://www.google.com/maps/place/?q=place_id:{place['place_id']}"
    inp = profile.get("input_url", "")
    if urllib.parse.urlsplit(inp).netloc.lower() in GOOGLE_SHORT_HOSTS:
        return inp
    return profile.get("maps_url") or inp


def profile_findings(profile: dict[str, Any]) -> list[dict[str, str]]:
    findings = []
    if not profile.get("website"):
        findings.append({"severity": "high", "topic": "presence",
                         "finding": "Keine eigene Webseite — Kunden finden nur das Google-Profil. Nach dem Go-live die "
                                    "neue Adresse im Profil eintragen."})
        findings.append({"severity": "high", "topic": "legal",
                         "finding": "Kein Impressum und keine Datenschutzerklärung vorhanden — die neue Seite braucht "
                                    "beides (§ 5 DDG, Art. 13 DSGVO); Angaben beim Betreiber erfragen."})
    for field, label in (("hours", "Öffnungszeiten"), ("phone", "Telefonnummer"), ("address", "Anschrift")):
        if not profile.get(field):
            findings.append({"severity": "medium", "topic": "profile",
                             "finding": f"{label} im Google-Profil nicht gefunden — im Profil nachtragen oder erfragen."})
    if len(profile.get("photos") or []) < 5:
        findings.append({"severity": "low", "topic": "profile",
                         "finding": "Kaum Fotos im Profil — für die neue Seite eigene Fotos (Salon, Team, Arbeiten) "
                                    "einplanen."})
    if profile.get("business_status") and profile["business_status"] != "OPERATIONAL":
        findings.append({"severity": "high", "topic": "profile",
                         "finding": f"Google führt den Betrieb als {profile['business_status']} — vor dem Bau klären."})
    return findings


def read_profile(link: str, out_dir: Path, verbose: bool, render: bool = True, text_file: str | None = None,
                 json_file: str | None = None, name: str = "", images: bool = True, max_images: int = 12,
                 api_key: str = "", resolve: bool = True) -> dict[str, Any]:
    """A Google link → profile.json: resolved target, place ids, every field with where it came from."""
    hops = [link]
    final = link
    if resolve and not json_file:
        final, hops = resolve_google_link(link, verbose)
    place = parse_google_url(final)
    profile: dict[str, Any] = {}
    via = ""
    if json_file:
        rendered = read_json(Path(json_file))
        final = rendered.get("url") or final
        place = {**parse_google_url(final), **place}
        profile, via = profile_from_rendered(rendered), "browser (JSON)"
    elif text_file:
        profile, via = profile_from_text(Path(text_file).read_text(encoding="utf-8"), name), "browser (Text)"
    else:
        if api_key:
            query = " ".join(x for x in [place.get("name") or name] if x) or final
            api = places_api_profile(query, place, api_key, verbose)
            if api:
                profile, via = api, "Places API"
                if api.get("place_id"):
                    place["place_id"] = api["place_id"]
        if not profile and render and not renderable(final):
            log(f"  ! {final} is neither a Google Maps page nor a public host — not opened in the browser", verbose)
        elif not profile and render:
            rendered = render_profile(final, verbose)
            if rendered and (rendered.get("name") or rendered.get("text")):
                final = rendered.get("url") or final
                place = {**place, **{k: v for k, v in parse_google_url(final).items() if k not in place}}
                profile, via = profile_from_rendered(rendered), "browser (Playwright)"
    if not profile:
        raise SystemExit(
            "[redesign] the Google profile could not be read here (no network to Google, consent wall or no "
            "Playwright). Open the link in a browser, copy the whole profile panel (name, rating, address, hours, "
            f"phone, website) into profile.txt and run: redesign.py profile \"{link}\" --from-text profile.txt")
    if name:
        profile["name"] = name
    if not profile.get("name") and place.get("name"):
        profile["name"] = place["name"]
    profile.setdefault("maps_url", "")
    profile["maps_url"] = profile.get("maps_url") or final
    profile.update({"input_url": link, "resolved_url": final, "hops": hops, "place": place, "via": via,
                    "retrieved": today()})
    for key in ("hours", "services", "photos"):
        profile.setdefault(key, [])
    profile.setdefault("social", {})
    profile["link"] = profile_link(profile)
    profile.pop("place_id", None)
    # Photos: Google profile pictures may come from customers — downloaded for the review, rights stay to_verify.
    saved = []
    if images and profile["photos"]:
        fetcher = Fetcher(0.3, verbose, respect_robots=False)
        for ph in profile["photos"][:max_images]:
            src = ph.get("src")
            if not src and ph.get("ref") and api_key:
                src = f"https://places.googleapis.com/v1/{ph['ref']}/media?maxWidthPx=1600&key={api_key}"
            if not src:
                continue
            if "googleusercontent.com" in src:
                src = re.sub(r"=[swh]\d+[^/]*$", "=s1600", src)
            info = download(fetcher, src, out_dir / "images", MAX_IMAGE_BYTES)
            if info:
                saved.append({"src": ph.get("src") or f"places-photo:{ph.get('ref')}", "alt": "", "region": "profile",
                              "pages": [], "rights": "to_verify", **info})
    profile["photos_saved"] = saved
    profile["findings"] = profile_findings(profile)
    return profile


def site_from_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """site.json for a business without a website: no pages, the profile is the source."""
    return {
        "source_url": profile["link"] if is_url(profile["link"]) else profile["maps_url"],
        "source_kind": "google_profile",
        "site": "google-profile",
        "crawled_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "platform": "Google-Unternehmensprofil (keine eigene Webseite)",
        "lang": "de",
        "pages": [],
        "global_blocks": [],
        "documents": [],
        "images": [{"src": p["src"], "alt": "", "region": "profile", "pages": [], "file": p.get("file"),
                    "rights": "to_verify"} for p in profile.get("photos_saved") or []],
        "social": dict(profile.get("social") or {}),
        "external_hosts": {},
        "brand": {"colors": [], "fonts": [], "google_fonts": False},
        "broken_links": [],
        "blocked_by_robots": [],
        "findings": list(profile.get("findings") or []),
        "requests": 0,
        "queued_not_read": 0,
        "profile": profile,
    }


def run_profile(args: argparse.Namespace) -> int:
    out = Path(args.out_dir)
    verbose = not getattr(args, "quiet", False)
    link = args.url.strip()
    log(f"[redesign] reading the Google business profile {link}", verbose)
    profile = read_profile(link, out, verbose, render=not getattr(args, "no_render", False),
                           text_file=getattr(args, "from_text", None), json_file=getattr(args, "from_json", None),
                           name=getattr(args, "name", "") or "", images=not getattr(args, "no_images", False),
                           max_images=min(getattr(args, "max_images", 12), 20),
                           api_key=os.environ.get(getattr(args, "api_key_env", "GOOGLE_MAPS_API_KEY") or "", ""),
                           resolve=not getattr(args, "no_resolve", False))
    write_json(out / "profile.json", profile)
    site = None
    website = profile.get("website")
    if website and not getattr(args, "profile_only", False):
        log(f"[redesign] the profile names a website — reading {website} too", verbose)
        try:
            site = crawl(website, out, getattr(args, "max_pages", 60), getattr(args, "delay", 0.4),
                         not getattr(args, "no_images", False), getattr(args, "max_images", 60),
                         not getattr(args, "no_documents", False), not getattr(args, "no_render", False),
                         not getattr(args, "ignore_robots", False), verbose)
            site["source_kind"] = "website+google_profile"
            site["profile"] = profile
            site["images"] = [*site["images"], *site_from_profile(profile)["images"]]
            site["findings"] = [*site["findings"], *[f for f in profile["findings"] if f["topic"] == "profile"]]
        except SystemExit as exc:
            log(f"  ! {exc} — planning from the profile alone", verbose)
            profile["findings"].append({"severity": "high", "topic": "presence",
                                        "finding": f"Die im Profil genannte Webseite {website} ist nicht lesbar."})
            site = None
    if site is None:
        site = site_from_profile(profile)
    write_json(out / "site.json", site)
    got = [k for k in ("name", "address", "phone", "hours", "website", "category") if profile.get(k)]
    missing = [k for k in ("name", "address", "phone", "hours") if not profile.get(k)]
    rating = f", Google {profile['rating']} ({profile.get('review_count')} Bewertungen)" if profile.get("rating") else ""
    print(f"[redesign] profile via {profile['via']}: {profile.get('name') or '?'} — {', '.join(got)}{rating}; "
          f"{len(profile.get('photos_saved') or [])} photos → {out / 'profile.json'}, {out / 'site.json'}")
    if not website:
        print("  ○ no website of its own — the plan is built from the profile")
    if missing:
        print(f"  ○ missing in the profile: {', '.join(missing)} — open the link in a browser, copy the panel text "
              f"and add it: redesign.py profile \"{link}\" --from-text profile.txt")
    return 0


def cmd_profile(args: argparse.Namespace) -> int:
    return run_profile(args)


# ─── photos: the business's own pictures + fitting free stock photos ─────────
#
# Two sources, each with its origin and rights:
#   business — pictures of the business itself (Google profile, old site, directories, its social profiles). Shown
#              only with the operator's consent: rights "consent_required" until `photos consent` records it.
#   stock    — free photos that fit the trade, the place and the style (Unsplash, Pexels), license documented,
#              photographer credited. Found via their APIs when UNSPLASH_ACCESS_KEY / PEXELS_API_KEY are set,
#              otherwise added by hand (`photos add --stock`) after searching the listed queries.
# `photos select` fills the page slots (hero, intro, services, team, gallery) — the business's own pictures first
# where the operator agreed, stock where nothing of its own fits.

PHOTO_SLOTS = {"hero": {"orientation": "landscape", "min_width": 1800, "count": 1},
               "intro": {"orientation": "any", "min_width": 1200, "count": 1},
               "services": {"orientation": "any", "min_width": 1000, "count": 3},
               "team": {"orientation": "any", "min_width": 1000, "count": 1},
               "gallery": {"orientation": "any", "min_width": 1000, "count": 6}}
# English search terms per industry and slot — stock libraries are tagged in English.
STOCK_SUBJECTS = {
    "beauty-salon": {"hero": ["hair salon interior", "hairdresser styling hair"],
                     "intro": ["hairdresser cutting hair", "hair salon chair mirror"],
                     "services": ["hair coloring", "haircut scissors comb", "blow dry hair styling"],
                     "team": ["hairdresser portrait salon"],
                     "gallery": ["hair salon tools", "hair styling products", "barber chair", "hair wash salon"]},
    "restaurant": {"hero": ["restaurant interior evening", "chef plating dish"], "intro": ["restaurant table setting"],
                   "services": ["fresh pasta", "wine glasses dinner", "dessert plate"], "team": ["chef kitchen"],
                   "gallery": ["restaurant food", "cocktail bar", "restaurant terrace"]},
    "medical-practice": {"hero": ["modern medical practice reception"], "intro": ["doctor consultation"],
                         "services": ["medical examination", "stethoscope desk", "physiotherapy"],
                         "team": ["doctor portrait"], "gallery": ["clinic interior", "medical equipment"]},
    "law-firm": {"hero": ["law office interior"], "intro": ["lawyer meeting client"],
                 "services": ["contract signing", "law books", "business meeting"], "team": ["lawyer portrait"],
                 "gallery": ["office meeting room", "documents desk"]},
    "tax-advisor": {"hero": ["modern office desk"], "intro": ["financial advisor meeting"],
                    "services": ["calculator documents", "laptop spreadsheet", "business consultation"],
                    "team": ["advisor portrait office"], "gallery": ["office interior", "paperwork desk"]},
    "trades": {"hero": ["craftsman workshop"], "intro": ["carpenter working"],
               "services": ["electrician work", "plumber tools", "painter wall"], "team": ["craftsman portrait"],
               "gallery": ["tools workbench", "construction site", "renovation"]},
    "fitness-studio": {"hero": ["gym interior"], "intro": ["personal trainer"],
                       "services": ["weight training", "yoga class", "group fitness"], "team": ["fitness coach portrait"],
                       "gallery": ["gym equipment", "workout", "stretching"]},
    "hotel": {"hero": ["boutique hotel room"], "intro": ["hotel lobby"],
              "services": ["hotel breakfast", "hotel bathroom", "hotel reception"], "team": ["hotel staff"],
              "gallery": ["hotel bed", "hotel terrace", "city view hotel"]},
}
DEFAULT_SUBJECTS = {"hero": ["small business storefront"], "intro": ["shop owner"],
                    "services": ["customer service", "craft detail", "workspace"], "team": ["team portrait"],
                    "gallery": ["local business", "workspace detail"]}
STOCK_LICENSES = {"unsplash": ("Unsplash License", "https://unsplash.com/license"),
                  "pexels": ("Pexels License", "https://www.pexels.com/license/")}
STYLE_WORDS = {"modern": "modern", "hell": "bright", "minimal": "minimal", "elegant": "elegant", "premium": "luxury",
               "luxus": "luxury", "warm": "warm", "natürlich": "natural", "jung": "young", "klassisch": "classic",
               "vintage": "vintage", "urban": "urban", "gemütlich": "cozy", "familiär": "friendly"}


def stock_queries(industry: str | None, wishes: str, city: str, extra: list[str]) -> dict[str, list[str]]:
    """Per slot: the trade's subjects, sharpened by the wished style; the place adds a local query to the gallery."""
    subjects = STOCK_SUBJECTS.get(industry or "", DEFAULT_SUBJECTS)
    low = blueprint.norm(wishes) if wishes else ""
    style = next((en for de, en in STYLE_WORDS.items() if de in low), "")
    out = {}
    for slot, terms in subjects.items():
        out[slot] = [f"{style} {t}".strip() if slot in ("hero", "intro") and style else t for t in terms]
    if city:
        out["gallery"] = [*out["gallery"], city]
    if extra:
        out["gallery"] = [*out["gallery"], *extra]
    return out


def _api_json(url: str, headers: dict[str, str], secret: str, verbose: bool) -> dict[str, Any] | None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **headers})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read(4 * 1024 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        log(f"  ! {urllib.parse.urlsplit(url).netloc} answered {exc.code} — check the API key", verbose)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        log(f"  ! {urllib.parse.urlsplit(url).netloc}: {str(exc).replace(secret, '***') if secret else exc}", verbose)
    return None


def unsplash_search(query: str, key: str, orientation: str, verbose: bool) -> list[dict[str, Any]]:
    params = {"query": query, "per_page": 20, "content_filter": "high"}
    if orientation != "any":
        params["orientation"] = orientation
    data = _api_json("https://api.unsplash.com/search/photos?" + urllib.parse.urlencode(params),
                     {"Authorization": f"Client-ID {key}", "Accept-Version": "v1"}, key, verbose) or {}
    out = []
    for r in data.get("results") or []:
        out.append({"provider": "unsplash", "id": f"unsplash-{r.get('id')}", "query": query,
                    "width": r.get("width") or 0, "height": r.get("height") or 0,
                    "description": clean(" ".join(x for x in [r.get("description") or "", r.get("alt_description") or ""] if x)),
                    "download": (r.get("urls") or {}).get("full") or (r.get("urls") or {}).get("regular"),
                    "download_location": (r.get("links") or {}).get("download_location"),
                    "source_url": (r.get("links") or {}).get("html"),
                    "credit": {"photographer": (r.get("user") or {}).get("name"),
                               "profile": ((r.get("user") or {}).get("links") or {}).get("html")}})
    return out


def pexels_search(query: str, key: str, orientation: str, verbose: bool) -> list[dict[str, Any]]:
    params = {"query": query, "per_page": 20, "locale": "de-DE"}
    if orientation != "any":
        params["orientation"] = orientation
    data = _api_json("https://api.pexels.com/v1/search?" + urllib.parse.urlencode(params),
                     {"Authorization": key}, key, verbose) or {}
    out = []
    for r in data.get("photos") or []:
        out.append({"provider": "pexels", "id": f"pexels-{r.get('id')}", "query": query,
                    "width": r.get("width") or 0, "height": r.get("height") or 0,
                    "description": clean(r.get("alt") or ""),
                    "download": (r.get("src") or {}).get("large2x") or (r.get("src") or {}).get("original"),
                    "source_url": r.get("url"),
                    "credit": {"photographer": r.get("photographer"), "profile": r.get("photographer_url")}})
    return out


def photo_score(photo: dict[str, Any], slot: str, terms: list[str]) -> float:
    """How well a photo fits a slot: its words against the slot's terms, size and orientation."""
    spec = PHOTO_SLOTS[slot]
    words = set(re.findall(r"[a-zäöüß]{3,}", f"{photo.get('description', '')} {photo.get('query', '')}".lower()))
    wanted = set(re.findall(r"[a-zäöüß]{3,}", " ".join(terms).lower()))
    score = 3.0 * len(words & wanted) / max(1, len(wanted) ** 0.5)
    w, h = photo.get("width") or 0, photo.get("height") or 0
    if w and w < spec["min_width"]:
        score -= 2
    if spec["orientation"] == "landscape" and w and h:
        score += 1.5 if w / h >= 1.3 else -2
    if photo.get("query") in terms:
        score += 2
    if photo.get("kind") == "business":
        score += 10 if photo.get("rights") == "consent_given" else 0.5  # own photos first, once agreed
    return round(score, 2)


def select_photos(manifest: dict[str, Any]) -> dict[str, list[str]]:
    """Fill every slot once, best fit first; a photo is used in one slot only."""
    pool = [*manifest.get("business", []), *manifest.get("stock", [])]
    used: set[str] = set()
    selection: dict[str, list[str]] = {}
    queries = manifest.get("queries") or {}
    for slot, spec in PHOTO_SLOTS.items():
        terms = queries.get(slot) or []
        ranked = sorted((p for p in pool if p["id"] not in used and p.get("rights") != "excluded"),
                        key=lambda p: -photo_score(p, slot, terms))
        chosen = [p["id"] for p in ranked[:spec["count"]]]
        used.update(chosen)
        selection[slot] = chosen
    return selection


def business_photos_from(site: dict[str, Any]) -> list[dict[str, Any]]:
    """The business's own pictures already read: Google profile photos and images of the old website."""
    out = []
    seen = set()
    for img in site.get("images") or []:
        src = img.get("src")
        if not src or src in seen or re.search(r"logo|icon|favicon|sprite", f"{src} {img.get('alt', '')}", re.I):
            continue
        seen.add(src)
        origin = "Google-Profil" if img.get("region") == "profile" else "alte Webseite"
        out.append({"kind": "business", "id": f"business-{hashlib.sha1(src.encode()).hexdigest()[:10]}",
                    "origin": origin, "src": src, "file": img.get("file"),
                    "source_url": ((site.get("profile") or {}).get("link") if origin == "Google-Profil" else "")
                    or site.get("source_url"),
                    "description": img.get("alt", ""), "width": 0, "height": 0,
                    "rights": "consent_required",
                    "note": "Profilfotos stammen teils von Kunden — nur Fotos des Betriebs mit dessen Einwilligung"
                            if origin == "Google-Profil" else "Bild der alten Seite — gehört es dem Betreiber?"})
    return out


def photos_manifest_path(out: Path) -> Path:
    return out / "photos.json"


def load_manifest(out: Path) -> dict[str, Any]:
    path = photos_manifest_path(out)
    return read_json(path) if path.exists() else {"business": [], "stock": [], "queries": {}, "selection": {}}


def save_manifest(out: Path, manifest: dict[str, Any]) -> None:
    manifest["selection"] = select_photos(manifest)
    manifest["rules"] = [
        "Fotos des Betriebs (Google-Profil, alte Seite, Verzeichnisse, Social Media) nur mit Einwilligung des Betreibers "
        "zeigen; Fotos von Kunden aus dem Google-Profil nie ohne deren Erlaubnis.",
        "Erkennbare Personen nur mit deren Einwilligung (KUG § 22, Art. 6 DSGVO).",
        "Stockfotos nur aus Quellen mit freier Lizenz (Unsplash License, Pexels License), Fotograf wird genannt.",
        "Keine Fotos aus Bewertungen, keine Wasserzeichen, keine Bilder anderer Betriebe.",
    ]
    write_json(photos_manifest_path(out), manifest)


def cmd_photos(args: argparse.Namespace) -> int:
    out = Path(args.out_dir)
    verbose = not args.quiet
    manifest = load_manifest(out)
    site = read_json(out / "site.json") if (out / "site.json").exists() else {}
    facts = read_json(out / "facts.json") if (out / "facts.json").exists() else {"facts": []}

    if args.action == "collect":
        known = {p["id"] for p in manifest["business"]}
        manifest["business"] += [p for p in business_photos_from(site) if p["id"] not in known]
        industry = args.industry or (choose_blueprints(site, facts, None, args.wishes, None)["industry"] if site else None)
        address = first(facts.get("facts") or [], "Anschrift")
        city = re.sub(r"^\d{5}\s+", "", address.split(",")[-1].strip()) if address else ""
        manifest["queries"] = stock_queries(industry, args.wishes, city, args.query or [])
        manifest["industry"] = industry
        keys = {"unsplash": os.environ.get("UNSPLASH_ACCESS_KEY", ""), "pexels": os.environ.get("PEXELS_API_KEY", "")}
        have = {p["id"] for p in manifest["stock"]}
        found = 0
        for slot, terms in manifest["queries"].items():
            orient = PHOTO_SLOTS[slot]["orientation"]
            for term in terms:
                results: list[dict[str, Any]] = []
                if keys["unsplash"]:
                    results += unsplash_search(term, keys["unsplash"], orient, verbose)[:args.per_query]
                if keys["pexels"]:
                    results += pexels_search(term, keys["pexels"], orient, verbose)[:args.per_query]
                for r in results:
                    if r["id"] in have or not r.get("download"):
                        continue
                    have.add(r["id"])
                    name, link = STOCK_LICENSES[r["provider"]]
                    manifest["stock"].append({"kind": "stock", **r, "slot_hint": slot,
                                              "license": {"name": name, "url": link}, "rights": "free_license"})
                    found += 1
        manifest["searches"] = {
            "business": [
                "Google-Profil (Fotos des Inhabers, nicht die von Kunden)",
                "Branchenverzeichnisse: Gelbe Seiten, Das Örtliche, 11880, golocal, Treatwell/Planity (Firmenfotos)",
                "Social-Media-Profile des Betriebs (Instagram, Facebook) aus facts.json",
            ],
            "stock": [f"https://unsplash.com/s/photos/{urllib.parse.quote(t.replace(' ', '-'))}" for ts in
                      manifest["queries"].values() for t in ts][:12]
            + [f"https://www.pexels.com/de-de/suche/{urllib.parse.quote(t)}/" for t in
               (manifest["queries"].get("hero") or [])[:2]],
        }
        save_manifest(out, manifest)
        print(f"[redesign] photos: {len(manifest['business'])} of the business (consent required), {found} new stock "
              f"photos ({', '.join(k for k, v in keys.items() if v) or 'no API key — add them by hand'}) → "
              f"{photos_manifest_path(out)}")
        if not any(keys.values()):
            print("  ○ set UNSPLASH_ACCESS_KEY or PEXELS_API_KEY for automatic stock search, or open the listed "
                  "searches and add photos: redesign.py photos add --stock --url … --source-url … --license unsplash")
        print("  ○ search the business's own photos in directories and its social profiles and add them: "
              "redesign.py photos add --url … --source-url … --origin \"Instagram\"")
        return 0

    if args.action == "add":
        if not args.url or not is_url(args.source_url or ""):
            print("[redesign] photos add needs --url (the image) and --source-url (the page it is shown on)",
                  file=sys.stderr)
            return 2
        pid = f"{'stock' if args.stock else 'business'}-{hashlib.sha1(args.url.encode()).hexdigest()[:10]}"
        entry: dict[str, Any] = {"id": pid, "src": args.url, "download": args.url, "source_url": args.source_url,
                                 "description": args.description or "", "width": args.width or 0,
                                 "height": args.height or 0, "query": args.slot_query or ""}
        if args.stock:
            if args.license not in STOCK_LICENSES:
                print(f"[redesign] --license must be one of {', '.join(STOCK_LICENSES)} for stock photos",
                      file=sys.stderr)
                return 2
            name, link = STOCK_LICENSES[args.license]
            entry.update({"kind": "stock", "provider": args.license, "license": {"name": name, "url": link},
                          "rights": "free_license", "credit": {"photographer": args.credit or "", "profile": ""}})
            bucket = "stock"
        else:
            entry.update({"kind": "business", "origin": args.origin or "Verzeichnis/Social Media",
                          "rights": "consent_required",
                          "note": "Foto des Betriebs — nur mit Einwilligung des Betreibers zeigen"})
            bucket = "business"
        manifest[bucket] = [p for p in manifest[bucket] if p["id"] != pid] + [entry]
        save_manifest(out, manifest)
        print(f"[redesign] added {pid} ({entry['rights']})")
        return 0

    if args.action == "consent":
        ids = set(args.ids or [])
        if not args.note:
            print("[redesign] photos consent needs --note (who agreed, when)", file=sys.stderr)
            return 2
        hit = 0
        for p in manifest["business"]:
            if not ids or p["id"] in ids:
                p["rights"] = "consent_given"
                p["consent"] = {"note": args.note, "recorded": today()}
                hit += 1
        save_manifest(out, manifest)
        print(f"[redesign] consent recorded for {hit} photo(s)")
        return 0

    if args.action == "exclude":
        for p in [*manifest["business"], *manifest["stock"]]:
            if p["id"] in set(args.ids or []):
                p["rights"] = "excluded"
        save_manifest(out, manifest)
        print("[redesign] excluded")
        return 0

    if args.action == "download":
        fetcher = Fetcher(0.2, verbose, respect_robots=False)
        n = 0
        chosen = {i for ids in load_manifest(out).get("selection", {}).values() for i in ids}
        for p in manifest["stock"]:
            if p["id"] in chosen and not p.get("file") and p.get("download"):
                if p.get("download_location") and os.environ.get("UNSPLASH_ACCESS_KEY"):
                    # Unsplash's API guidelines: report each download.
                    _api_json(p["download_location"], {"Authorization": f"Client-ID {os.environ['UNSPLASH_ACCESS_KEY']}"},
                              os.environ["UNSPLASH_ACCESS_KEY"], False)
                info = download(fetcher, p["download"], out / "images" / "stock", MAX_IMAGE_BYTES)
                if info:
                    p["file"] = info["file"]
                    n += 1
        save_manifest(out, manifest)
        print(f"[redesign] {n} stock photos downloaded to {out / 'images' / 'stock'}")
        return 0

    # show
    sel = manifest.get("selection") or select_photos(manifest)
    by_id = {p["id"]: p for p in [*manifest["business"], *manifest["stock"]]}
    for slot, ids in sel.items():
        for i in ids:
            p = by_id.get(i, {})
            print(f"{slot:9} {i:22} {p.get('rights', ''):17} {p.get('source_url', '')}")
    return 0


def check_photos(manifest: dict[str, Any]) -> list[str]:
    """Every photo has its origin; stock has a free license and a credit; the business's own need consent."""
    errors = []
    for p in manifest.get("stock") or []:
        if (p.get("license") or {}).get("name") not in {n for n, _ in STOCK_LICENSES.values()}:
            errors.append(f"photo {p.get('id')}: stock photo without a free license (Unsplash/Pexels)")
        if not is_url(p.get("source_url")):
            errors.append(f"photo {p.get('id')}: source_url missing")
    for p in manifest.get("business") or []:
        if not p.get("source_url"):
            errors.append(f"photo {p.get('id')}: where was the business's photo found? (source_url)")
        if p.get("rights") == "consent_given" and not (p.get("consent") or {}).get("note"):
            errors.append(f"photo {p.get('id')}: consent without a note (who agreed, when)")
    return errors


# ─── direct connection to the Google business profile (admin module) ──────────
#
# Without the operator's approval only reading works (Places API with our key). Writing — opening hours, posts,
# review replies, photos — needs the operator to grant access via OAuth (scope business.manage) and Google to
# approve the Cloud project for the Business Profile APIs (quota is 0 until then).

GBP_FEATURE = "google-profile"
GBP_SCOPE = "https://www.googleapis.com/auth/business.manage"
RE_GOOGLE_SECRET = re.compile(r"GOCSPX-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{35}")


def google_profile_module(link: str, known: bool) -> dict[str, Any]:
    """The spec parts of the Google profile connection: feature, its features, criteria, integration notes."""
    profile_link = link or "<Link zum Google-Profil>"
    return {
        "feature": GBP_FEATURE,
        "module_features": [
            "Öffentliche Seite: Öffnungszeiten, Bewertungsschnitt und -anzahl aus dem Google-Profil (Places API, "
            "serverseitig mit GOOGLE_MAPS_API_KEY, höchstens 30 Tage zwischengespeichert, Google als Quelle "
            "genannt); ohne Schlüssel oder bei Ausfall die eigenen Daten aus der Verwaltung",
            "Link „Auf Google ansehen / bewerten“ zum Profil, keine Bewertungstexte auf der Seite",
            "Verwaltung › Google-Profil: Verbindungsstatus, Button „Mit Google verbinden“ (OAuth, Scope "
            "business.manage, Einwilligung des Inhabers), Trennen jederzeit",
            "Mit Freigabe: Öffnungszeiten und Sonderöffnungszeiten (Feiertage, Urlaub) in der Verwaltung pflegen und "
            "an Google übertragen (Business Information API, locations.patch)",
            "Mit Freigabe: Beiträge und Angebote veröffentlichen (Local Posts), neue Bewertungen anzeigen und "
            "beantworten (Reviews), Fotos hochladen, Kennzahlen (Aufrufe, Anrufe, Routen) anzeigen",
            "Änderungen werden als Aufträge gespeichert (ausstehend/übertragen/fehlgeschlagen mit Grund) und erneut "
            "versucht; Google-Limit 10 Änderungen pro Minute und Profil",
            "OAuth-Token verschlüsselt in der Datenbank, Client-ID/Secret nur aus der Umgebung, Protokoll jeder "
            "Übertragung im Audit-Log",
        ],
        "criteria": [
            {"priority": "must", "title": "Opening hours on the website match the business data and link the Google profile",
             "verification": "e2e", "start": "/", "requires_auth": False,
             "steps": ["Open the front page", "Scroll to the opening hours"],
             "expected": ["Every weekday from the business data is listed with its hours",
                          f"A link 'Auf Google ansehen' points to {profile_link}"]},
            {"priority": "must", "title": "Admin shows the Google profile connection and starts the owner's consent",
             "verification": "e2e", "start": "/admin/google-profil", "requires_auth": True,
             "steps": ["Log in as the owner", "Open 'Google-Profil' in the admin navigation"],
             "expected": ["Text 'Nicht verbunden' is visible",
                          "Button 'Mit Google verbinden' links to accounts.google.com with scope business.manage"]},
            {"priority": "must", "title": "Changed opening hours are queued for transfer to Google",
             "verification": "api", "requires_auth": True,
             "steps": ["As the owner, PUT /api/admin/opening-hours with Saturday 08:00–14:00",
                       "GET /api/admin/google-profile/sync-jobs"],
             "expected": ["Status 200 for the change",
                          "A sync job for the opening hours with status 'pending' or 'not_connected' is listed"]},
            {"priority": "should", "title": "Rating summary shows Google's average and count without review texts",
             "verification": "e2e", "start": "/", "requires_auth": False,
             "steps": ["Open the front page with cached Places data (rating 4.7, 38 reviews)"],
             "expected": ["Text '4,7' and '38 Google-Bewertungen' is visible",
                          "No reviewer name and no review text is shown"]},
        ],
        "integration": {
            "connectable": [
                "Google-Unternehmensprofil lesend (Places API): Öffnungszeiten, Bewertungsschnitt, Fotos — nur ein "
                "API-Schlüssel, keine Freigabe des Inhabers nötig",
                "Google-Unternehmensprofil schreibend (Business Profile APIs, OAuth business.manage): Öffnungszeiten, "
                "Beiträge, Antworten auf Bewertungen, Fotos, Kennzahlen — nach Freigabe des Inhabers und Zulassung des "
                "Google-Cloud-Projekts",
            ],
            "not_possible": [
                "Bewertungen löschen oder bearbeiten — nur antworten oder bei Google melden",
                "Profil ohne Freigabe des Inhabers ändern",
            ],
        },
        "section": {
            "profile_link": link or None,
            "profile_known": known,
            "read_without_consent": ["Öffnungszeiten", "Bewertungsschnitt und Anzahl", "Fotos", "Anschrift, Telefon",
                                     "Kategorie"],
            "after_owner_consent": ["Öffnungszeiten und Sonderöffnungszeiten ändern", "Beiträge/Angebote veröffentlichen",
                                    "Bewertungen lesen und beantworten", "Fotos hochladen",
                                    "Kennzahlen (Aufrufe, Anrufe, Routen, Webseiten-Klicks)"],
            "apis": {"read": "Places API (New) — Place Details mit place_id",
                     "write": "Business Profile APIs: Account Management, Business Information (locations.patch), "
                              "v4 localPosts / reviews / media, Performance"},
            "oauth_scope": GBP_SCOPE,
            "env": ["GOOGLE_MAPS_API_KEY", "GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET"],
            "operator_steps": [
                "Google-Cloud-Projekt anlegen, Places API (New) aktivieren, API-Schlüssel auf die Server-IP beschränken",
                "Zugang zu den Business Profile APIs beantragen (Prüfung bis 14 Tage, vorher Kontingent 0)",
                "OAuth-Zustimmungsbildschirm einrichten (sensibler Scope business.manage)",
                "Inhaber meldet sich in der Verwaltung mit dem Google-Konto an, das das Profil verwaltet",
            ],
            "rules": "Keine Bewertungstexte oder Namen von Bewertenden auf der Seite; Places-Daten höchstens 30 Tage "
                     "zwischenspeichern und Google als Quelle nennen; Schlüssel und Secrets nie im Code.",
        },
    }


def add_google_profile(draft: dict[str, Any], module: dict[str, Any]) -> None:
    """Adds the module to a draft spec: feature, its features, criteria with continuing ids, integrations."""
    if module["feature"] not in draft["features"]:
        draft["features"].append(module["feature"])
    draft.setdefault("module_features", {})[module["feature"]] = module["module_features"]
    crits = draft.setdefault("acceptance_criteria", [])
    used = [int(c["id"][3:]) for c in crits if re.fullmatch(r"AC-\d+", str(c.get("id", "")))]
    nxt = max(used, default=0) + 1
    for i, c in enumerate(module["criteria"]):
        crits.append({"id": f"AC-{nxt + i:03d}", "feature": module["feature"],
                      "source": f"redesign:{module['feature']}/{i}", **c})
    integ = draft.setdefault("integrations", {"connectable": [], "export_only": [], "not_possible": []})
    for key, items in module["integration"].items():
        integ.setdefault(key, [])
        integ[key] += [x for x in items if x not in integ[key]]
    deps = draft.setdefault("production_dependencies", [])
    for dep in ("google-places", "oauth-google-business-profile"):
        if dep not in deps:
            deps.append(dep)



# ─── facts ────────────────────────────────────────────────────────────────────

LEGAL_FORMS = (r"GmbH\s*&\s*Co\.\s*KG|UG\s*\(haftungsbeschränkt\)|gGmbH|GmbH|AG|KGaA|KG|OHG|GbR|PartG(?:\s*mbB)?|"
               r"e\.\s?K\.|e\.\s?Kfr\.|e\.\s?Kfm\.|e\.\s?V\.|eG|SE|Ltd\.?|Stiftung|Inh(?:\.|aber(?:in)?)")
STREET = (r"(?:straße|strasse|str\.|weg|platz|allee|gasse|ring|damm|ufer|markt|chaussee|steig|pfad|hof|berg|"
          r"graben|wall|tor|kamp|feld|stieg|park|brücke|zeile|promenade|garten|anger|höhe|grund)")
RE_ADDRESS = re.compile(
    rf"((?:[A-ZÄÖÜ][\wäöüß.\-]*[ ]){{0,3}}[A-ZÄÖÜ]?[\wäöüß.\-]*{STREET}\s*\d+\s?[a-zA-Z]?(?:\s?[-–/]\s?\d+[a-zA-Z]?)?|"
    rf"(?:Am|An der|Auf der|Im|In der|Zum|Zur|Hinter der|Unter den)\s[A-ZÄÖÜ][\wäöüß\-]+\s\d+\s?[a-zA-Z]?)"
    rf"\s*[,|·•]?\s*(?:D-)?(\d{{5}})\s+([A-ZÄÖÜ][\wäöüß\-]+(?:[ /][A-ZÄÖÜa-zäöüß.\-()]+)?)")
RE_PHONE = re.compile(r"(?<![\d])(?:\+\s?49|0049|\(?0)[\d\s/().–-]{6,18}\d(?![\d])")
RE_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+\s?(?:@|\[at\]|\(at\)|\s+at\s+)\s?[A-Za-z0-9.-]+\s?(?:\.|\[dot\]|\(dot\))\s?[A-Za-z]{2,}")
RE_VAT = re.compile(r"\bDE\s?\d{3}\s?\d{3}\s?\d{3}\b")
RE_TAXNO = re.compile(r"(?:Steuernummer|St\.-?Nr\.?)\s*:?\s*(\d{2,3}\s?/\s?\d{3,4}\s?/\s?\d{4,5})", re.I)
RE_REGISTER = re.compile(r"\b(HRB|HRA|VR|GnR|PR)\s?(\d{2,7}\s?[A-Z]{0,2})\b")
RE_COURT = re.compile(r"(?:Amtsgericht|Registergericht\s*:?\s*(?:Amtsgericht)?|AG)\s+([A-ZÄÖÜ][\wäöüß\-]+(?:\s(?:am|an der|im|i\.\s?)?\s?[A-ZÄÖÜ][\wäöüß.\-]+)?)")
ROLE_WORDS = (r"Geschäftsführer(?:in|innen)?|Geschäftsführung|Inhaber(?:in)?|Vorstand|Vorstandsvorsitzende[r]?|"
              r"1\.\s?Vorsitzende[r]?|Vorsitzende[r]?|Vertretungsberechtigte[r]?|vertreten durch|Praxisinhaber(?:in)?|"
              r"Verantwortlich(?:e[r]?)?(?: für den Inhalt| i\.\s?S\.\s?d\.[^:]{0,30})?|Partner(?:in)?|Kanzleiinhaber(?:in)?")
RE_ROLE = re.compile(rf"({ROLE_WORDS})\s*:?\s*((?:(?:Dr|Prof|Dipl|med|dent|jur|rer|nat|Ing|Kfm)\.?\s?(?:-\s?)?)*"
                     rf"[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?(?:[ ](?:von[ ]|van[ ]|de[ ])?[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?){{1,2}})")
DAYS = r"(?:Mo(?:ntag)?|Di(?:enstag)?|Mi(?:ttwoch)?|Do(?:nnerstag)?|Fr(?:eitag)?|Sa(?:mstag)?|So(?:nntag)?|Feiertag[es]?|Werktag[es]?|täglich)"
RE_HOURS = re.compile(rf"{DAYS}\.?(?:\s*(?:[-–]|bis|&|,|und)\s*{DAYS}\.?)*\s*:?\s*(?:\d{{1,2}}(?:[:.]\d{{2}})?\s*(?:Uhr)?\s*"
                      rf"(?:[-–]|bis)\s*\d{{1,2}}(?:[:.]\d{{2}})?\s*(?:Uhr)?(?:\s*(?:,|und|&|/)\s*\d{{1,2}}(?:[:.]\d{{2}})?\s*"
                      rf"(?:Uhr)?\s*(?:[-–]|bis)\s*\d{{1,2}}(?:[:.]\d{{2}})?\s*(?:Uhr)?)*|geschlossen|Ruhetag|nach Vereinbarung)",
                      re.I)
SERVICE_PATHS = re.compile(r"leistung|angebot|service|speisekarte|karte|menu|behandlung|produkt|portfolio|"
                           r"schwerpunkt|rechtsgebiet|taetigkeit|tätigkeit|kurse|sortiment|preise|therapie", re.I)
TEAM_PATHS = re.compile(r"team|ueber-uns|uber-uns|about|mitarbeiter|vorstand|wir|praxis|kanzlei|ansprechpartner", re.I)
NOT_NAMES = {"Unser", "Unsere", "Das", "Die", "Der", "Ihr", "Ihre", "Über", "Willkommen", "Team", "Kontakt", "Wir",
             "Herzlich", "Mehr", "Neue", "Neues", "Aktuelle", "Aktuelles", "Termine", "Leistungen", "Praxis", "Kanzlei"}
FACT_ORDER = ("Firma", "Rechtsform", "Anschrift", "Telefon", "Fax", "E-Mail", "Vertretungsberechtigt", "Registergericht",
              "Registernummer", "USt-IdNr.", "Steuernummer", "Öffnungszeiten", "Social Media", "Kategorie (Google)",
              "Webseite (laut Profil)", "Logo", "Leistung",
              "Team (laut Webseite)", "Dokument", "Markenfarben", "Schriften")


class FactBook:
    def __init__(self, crawled: str):
        self.facts: list[dict[str, Any]] = []
        self.keys: set[tuple[str, str]] = set()
        self.retrieved = crawled[:10] if crawled else today()

    def add(self, field: str, value: str, url: str, how: str, show: bool = True, verify: str = "",
            kind: str = "site", category: str = "") -> None:
        value = clean(value).strip(" ,;|·")
        if not value:
            return
        key = (field, digits(value) if field in ("Telefon", "Fax") else value.lower())
        if key in self.keys:
            return
        self.keys.add(key)
        fact = {"field": field, "value": value, "show": show,
                "source": {"type": kind, "url": url, "retrieved": self.retrieved, "how": how}}
        if category:
            fact["category"] = category
        if verify:
            fact["to_verify"] = verify
        self.facts.append(fact)

    def numbered(self) -> list[dict[str, Any]]:
        order = {f: i for i, f in enumerate(FACT_ORDER)}
        facts = sorted(self.facts, key=lambda f: order.get(f["field"], len(order)))
        return [{"id": f"F-{i + 1:03d}", **f} for i, f in enumerate(facts)]


def page_text(page: dict[str, Any], global_blocks: list[str]) -> list[str]:
    return [b["text"] for b in page["blocks"]] + list(global_blocks)


def extract_jsonld(book: FactBook, page: dict[str, Any]) -> list[str]:
    types: list[str] = []
    for node in page.get("jsonld") or []:
        t = node.get("@type")
        tlist = t if isinstance(t, list) else [t]
        types += [str(x) for x in tlist if x]
        url = page["url"]
        if not any(str(x).lower() in SCHEMA_TYPES or str(x) in ("Organization", "LocalBusiness", "Corporation",
                                                                "ProfessionalService", "NGO", "SportsClub",
                                                                "SportsOrganization") for x in tlist):
            continue
        if node.get("name"):
            book.add("Firma", str(node["name"]), url, "JSON-LD name")
        if node.get("telephone"):
            book.add("Telefon", str(node["telephone"]), url, "JSON-LD telephone")
        if node.get("email"):
            book.add("E-Mail", str(node["email"]).replace("mailto:", ""), url, "JSON-LD email")
        addr = node.get("address")
        if isinstance(addr, dict):
            line = ", ".join(x for x in [addr.get("streetAddress"), " ".join(
                y for y in [addr.get("postalCode"), addr.get("addressLocality")] if y)] if x)
            book.add("Anschrift", line, url, "JSON-LD address")
        hours = node.get("openingHours")
        # schema.org notation ("Tu-Su 17:30-23:00") is a cross-check, the page's own wording is what is shown.
        if isinstance(hours, str):
            book.add("Öffnungszeiten", hours, url, "JSON-LD openingHours", show=False)
        elif isinstance(hours, list):
            book.add("Öffnungszeiten", "; ".join(str(h) for h in hours), url, "JSON-LD openingHours", show=False)
        spec = node.get("openingHoursSpecification")
        if isinstance(spec, list):
            parts = []
            for s in spec:
                if isinstance(s, dict):
                    days = s.get("dayOfWeek")
                    days = ", ".join(str(d).split("/")[-1] for d in (days if isinstance(days, list) else [days]) if d)
                    parts.append(f"{days} {s.get('opens', '')}–{s.get('closes', '')}")
            book.add("Öffnungszeiten", "; ".join(parts), url, "JSON-LD openingHoursSpecification", show=False)
        logo = node.get("logo")
        if isinstance(logo, dict):
            logo = logo.get("url")
        if isinstance(logo, str):
            book.add("Logo", logo, url, "JSON-LD logo")
        for same in node.get("sameAs") or []:
            if isinstance(same, str):
                book.add("Social Media", same, url, "JSON-LD sameAs")
    return types


def extract_profile(book: FactBook, profile: dict[str, Any]) -> None:
    """Facts from a Google business profile — source type 'profile', the profile link as URL."""
    url = profile.get("link") or profile.get("maps_url") or profile.get("input_url", "")
    how = f"Google-Unternehmensprofil ({profile.get('via', '')})"
    if profile.get("name"):
        book.add("Firma", profile["name"], url, how, kind="profile")
    if profile.get("address"):
        book.add("Anschrift", profile["address"], url, how, kind="profile")
    if profile.get("phone"):
        book.add("Telefon", profile["phone"], url, how, kind="profile")
    if profile.get("hours"):
        book.add("Öffnungszeiten", "; ".join(profile["hours"]), url, how, kind="profile",
                 verify="Öffnungszeiten aus dem Google-Profil beim Betreiber bestätigen (Feiertage, Urlaub)")
    for service in profile.get("services") or []:
        book.add("Leistung", service, url, how, kind="profile")
    for label, link in (profile.get("social") or {}).items():
        book.add("Social Media", f"{label}: {link}", url, how, kind="profile")
    if url:
        book.add("Social Media", f"Google-Profil: {url}", url, how, kind="profile")
    if profile.get("category"):
        book.add("Kategorie (Google)", profile["category"], url, how, show=False, kind="profile")
    if profile.get("website"):
        book.add("Webseite (laut Profil)", profile["website"], url, how, show=False, kind="profile")
    if profile.get("price_level"):
        book.add("Preisniveau (Google)", str(profile["price_level"]), url, how, show=False, kind="profile")
    if profile.get("rating") is not None:
        book.add("Bewertungen", f"Google: {profile['rating']} ({profile.get('review_count')} Bewertungen)", url, how,
                 show=False, kind="profile", category="review_summary",
                 verify="Nur für die Analyse; Bewertungen auf der Seite nur verlinken")
    if profile.get("photos_saved"):
        book.add("Fotos (Profil)", f"{len(profile['photos_saved'])} Fotos aus dem Google-Profil", url, how,
                 show=False, kind="profile",
                 verify="Fotos im Google-Profil stammen teils von Kunden — nur eigene oder freigegebene übernehmen")


def extract_facts(site: dict[str, Any]) -> dict[str, Any]:
    book = FactBook(site.get("crawled_at", ""))
    global_blocks = site.get("global_blocks") or []
    schema_types: list[str] = []
    pages = sorted(site["pages"], key=lambda p: priority_of(p["url"]))
    legal_pages = [p for p in pages if re.search(r"impressum|imprint|kontakt|contact|datenschutz", p["path"], re.I)]
    profile = site.get("profile")
    if profile:
        extract_profile(book, profile)
    for page in pages:
        schema_types += extract_jsonld(book, page)
    for page in legal_pages + [p for p in pages if p not in legal_pages]:
        url = page["url"]
        legal = page in legal_pages
        lines = page_text(page, global_blocks)
        joined = "\n".join(lines)
        for m in RE_ADDRESS.finditer(joined):
            book.add("Anschrift", f"{m.group(1).strip()}, {m.group(2)} {m.group(3).strip()}", url, "Text")
        for line in lines:
            if re.search(r"\b(fax|telefax)\b", line, re.I):
                for m in RE_PHONE.finditer(line.split(":", 1)[-1] if ":" in line else line):
                    book.add("Fax", m.group(0), url, "Text (Fax)")
            elif re.search(r"\b(tel|telefon|fon|phone|mobil|handy|ruf)\b", line, re.I) or legal:
                for m in RE_PHONE.finditer(line):
                    raw = m.group(0)
                    if len(re.sub(r"\D", "", raw)) >= 7 and not RE_VAT.search(raw) and not DATE_LIKE.search(raw):
                        book.add("Telefon", raw, url, "Text")
        for m in RE_EMAIL.finditer(joined):
            mail = re.sub(r"\s*(\[at\]|\(at\)|\s+at\s+)\s*", "@", m.group(0))
            mail = re.sub(r"\s*(\[dot\]|\(dot\))\s*", ".", mail).replace(" ", "")
            if not re.search(r"\.(png|jpe?g|gif|webp|svg)$", mail, re.I):
                book.add("E-Mail", mail, url, "Text")
        if legal or page is pages[0]:
            for m in RE_VAT.finditer(joined):
                book.add("USt-IdNr.", m.group(0).replace(" ", ""), url, "Text")
            for m in RE_TAXNO.finditer(joined):
                book.add("Steuernummer", m.group(1), url, "Text", show=False)
            for m in RE_REGISTER.finditer(joined):
                book.add("Registernummer", f"{m.group(1)} {m.group(2).strip()}", url, "Text")
            for m in RE_COURT.finditer(joined):
                if re.search(r"amtsgericht|register", m.group(0), re.I):
                    book.add("Registergericht", f"Amtsgericht {m.group(1).strip()}", url, "Text")
            for m in RE_ROLE.finditer(joined):
                role = re.sub(r"\s+", " ", m.group(1)).strip()
                book.add("Vertretungsberechtigt", f"{m.group(2).strip()} ({role})", url, "Text")
            for line in lines[:80]:
                fm = re.match(rf"\s*([A-ZÄÖÜ0-9][\w&'’.\- ]{{1,60}}?\s(?:{LEGAL_FORMS}))(?![\w])", line)
                if fm and len(line) < 140 and len(fm.group(1)) >= 0.6 * len(line.strip()) \
                        and not re.search(r"\b(ist|sind|wird|durch|bei|für|vertreten|betrieben|von der|von)\b", fm.group(1)):
                    name = fm.group(1).strip()
                    book.add("Firma", name, url, "Text (Rechtsform)")
                    form = re.search(LEGAL_FORMS, name)
                    if form:
                        book.add("Rechtsform", form.group(0), url, "Text")
        for line in lines:
            for m in RE_HOURS.finditer(line):
                if re.search(r"\d|geschlossen|ruhetag|vereinbarung", m.group(0), re.I) and len(m.group(0)) > 6:
                    book.add("Öffnungszeiten", m.group(0), url, "Text")
        if SERVICE_PATHS.search(page["path"]):
            for h in page["headings"]:
                if h["level"] in (2, 3) and 2 < len(h["text"]) < 90:
                    book.add("Leistung", h["text"], url, f"Überschrift H{h['level']}")
        if TEAM_PATHS.search(page["path"]):
            for h in page["headings"]:
                if h["level"] >= 2 and h["text"].split(" ")[0] not in NOT_NAMES and re.fullmatch(r"(?:(?:Dr|Prof)\.\s?)*[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)?\s[A-ZÄÖÜ][a-zäöüß]+"
                                r"(?:-[A-ZÄÖÜ][a-zäöüß]+)?", h["text"]):
                    book.add("Team (laut Webseite)", h["text"], url, f"Überschrift H{h['level']}", show=False,
                             verify="Name und Foto nur mit Einwilligung der Person übernehmen; arbeitet sie noch dort?")
    for name, link in (site.get("social") or {}).items():
        book.add("Social Media", f"{name}: {link}", site["source_url"], "Link")
    logo = next((i for i in site.get("images") or [] if re.search(r"logo", f"{i['src']} {i['alt']} {i.get('hint', '')}", re.I)),
                None)
    if logo:
        book.add("Logo", logo["src"], site["source_url"], "Bild mit 'logo'", verify="Logo als Vektordatei beim Betreiber anfragen")
    for doc in site.get("documents") or []:
        book.add("Dokument", f"{doc.get('text') or Path(doc['url']).name}: {doc['url']}", doc["url"], "Link", show=False,
                 verify="Inhalt lesen (z. B. Speisekarte, Preisliste) und in die Verwaltung übernehmen")
    brand = site.get("brand") or {}
    if brand.get("colors"):
        book.add("Markenfarben", ", ".join(brand["colors"][:5]), site["source_url"], "CSS", show=False)
    if brand.get("fonts"):
        book.add("Schriften", ", ".join(brand["fonts"]), site["source_url"], "CSS", show=False)
    og_name = next((p["og"].get("og:site_name") for p in pages if p["og"].get("og:site_name")), "")
    if og_name:
        book.add("Firma", og_name, pages[0]["url"], "og:site_name")
    out = {"source_url": site["source_url"], "extracted_at": today(), "facts": book.numbered(),
           "schema_types": sorted(set(schema_types)), "source_kind": site.get("source_kind", "website")}
    if profile:
        out["profile_link"] = profile.get("link", "")
        out["profile_category"] = profile.get("category", "")
        out["profile_types"] = list(profile.get("types") or [])
    return out


def cmd_facts(args: argparse.Namespace) -> int:
    out = Path(args.out_dir)
    site = read_json(out / "site.json")
    facts = extract_facts(site)
    write_json(out / "facts.json", facts)
    fields = Counter(f["field"] for f in facts["facts"])
    print(f"[redesign] {len(facts['facts'])} facts with source: "
          + ", ".join(f"{k} {v}" for k, v in fields.items()) + f" → {out / 'facts.json'}")
    missing = [f for f in ("Firma", "Anschrift", "Telefon", "E-Mail") if f not in fields]
    if missing:
        print(f"  ○ not on the site: {', '.join(missing)} — research them (redesign.py research)")
    return 0


# ─── research ─────────────────────────────────────────────────────────────────

def first(facts: list[dict[str, Any]], field: str) -> str:
    return next((f["value"] for f in facts if f["field"] == field), "")


def research_template(facts: dict[str, Any], industry: str | None) -> dict[str, Any]:
    fl = facts.get("facts") or []
    name = first(fl, "Firma") or host_key(urllib.parse.urlsplit(facts.get("source_url", "")).netloc)
    address = first(fl, "Anschrift")
    city = address.split(" ")[-1] if address else ""
    register = first(fl, "Registernummer")
    is_club = bool(re.search(r"\be\.\s?V\.|verein", name, re.I)) or register.startswith("VR")
    from_profile = str(facts.get("source_kind", "")).endswith("google_profile") and facts.get("profile_link")
    website = "" if facts.get("source_kind") == "google_profile" else facts.get("source_url", "")
    queries = [
        {"where": "Vereinsregister" if is_club else "Handelsregister / Unternehmensregister",
         "query": f"{name} {register}".strip(), "url": "https://www.handelsregister.de/ · https://www.unternehmensregister.de/",
         "collect": "Firma/Name, Rechtsform, Registernummer, Gericht, Sitz, vertretungsberechtigte Personen (Name + Rolle, "
                    "KEIN Geburtsdatum, KEIN Wohnort)", "result": ""},
        {"where": "Google Maps / Unternehmensprofil", "query": f"{name} {city}".strip(),
         "collect": "Anschrift, Telefon, Öffnungszeiten, Bewertungsschnitt und Anzahl, Kategorien",
         **({"result": "found", "url": facts["profile_link"], "note": "per redesign.py profile gelesen"}
            if from_profile else {"result": ""})},
        *({"where": p, "query": f"{name} {city}".strip(), "collect": "Profil, Bewertungen (zusammengefasst), Leistungen",
           "result": ""} for p in PORTALS.get(industry or "", DEFAULT_PORTALS)),
        {"where": "Branchenverzeichnisse (Gelbe Seiten, Das Örtliche, 11880)", "query": f"{name} {city}".strip(),
         "collect": "abweichende Kontaktdaten, Kategorien, Zusatzinfos", "result": ""},
        {"where": "Soziale Netzwerke (Firmenprofile)", "query": name,
         "collect": "Instagram, Facebook, LinkedIn, XING, YouTube, TikTok — nur Profile des Unternehmens", "result": ""},
        {"where": "Presse und lokale Medien", "query": f"\"{name}\" {city}".strip(),
         "collect": "Berichte, Auszeichnungen, Jubiläen, Veranstaltungen", "result": ""},
        *([{"where": "Web-Archiv (web.archive.org)", "query": website,
            "collect": "frühere Leistungen, Geschichte, Gründungsjahr", "result": ""}] if website else
          [{"where": "Eigene Webseite (Suche nach Name + Ort)", "query": f"\"{name}\" {city}".strip(),
            "collect": "gibt es doch eine Webseite oder eine alte Domain? Sonst 'nothing' — dann ist das Google-"
                       "Profil die einzige Quelle", "result": ""}]),
        {"where": "Kammer / Verband / Dachverband", "query": name,
         "collect": "Mitgliedschaft, Zulassung, Meisterbetrieb, Fachgebiete", "result": ""},
    ]
    return {
        "subject": {"name": name, "kind": "verein" if is_club else "unternehmen", "city": city,
                    "website": website, **({"google_profile": facts["profile_link"]} if from_profile else {})},
        "searched_at": today(),
        "rules": [
            "Nur öffentlich zugängliche Informationen über das Unternehmen bzw. den Verein (Art. 6 Abs. 1 f DSGVO, "
            "Datenminimierung Art. 5 Abs. 1 c).",
            "Personen nur mit Name und geschäftlicher Rolle, wie sie selbst oder ein Register sie veröffentlicht.",
            "Nie erheben: Geburtsdaten (auch nicht aus dem Handelsregister), Privatanschriften, private Telefonnummern "
            "oder Profile, Familie, Gesundheit, Religion, Politik, Finanzen von Personen.",
            "Bewertungen nur zusammengefasst (Plattform, Schnitt, Anzahl, Themen) — keine Namen von Bewertenden, keine "
            "Zitate auf der neuen Seite ohne Erlaubnis der Plattform und des Betreibers.",
            "Jede Angabe mit Quelle (URL) und Abrufdatum. Was nicht gefunden wurde, als 'nothing' vermerken.",
        ],
        "queries": queries,
        "findings": [{"category": "register", "field": "Registernummer", "value": "", "source_url": "",
                      "retrieved": today(), "use": "impressum"}],
        "reviews": {"platforms": [{"name": "", "url": "", "rating": None, "count": None, "retrieved": today()}],
                    "themes": {"praised": [], "criticized": []}},
        "competitors": [{"name": "", "url": "", "note": "für die Analyse — nie auf der neuen Seite"}],
        "not_collected": ["Geburtsdaten, Privatanschriften und private Profile der genannten Personen"],
        "categories": RESEARCH_CATEGORIES,
    }


def cmd_research(args: argparse.Namespace) -> int:
    out = Path(args.out_dir)
    facts = read_json(out / "facts.json")
    target = out / "research.json"
    if target.exists() and not args.force:
        print(f"[redesign] {target} exists — fill it in; --force writes a fresh template")
        return 0
    industry = args.industry
    if not industry and (out / "site.json").exists():
        industry = choose_blueprints(read_json(out / "site.json"), facts, None, "", None)["industry"]
    write_json(target, research_template(facts, industry))
    print(f"[redesign] research template → {target}. Run every query, fill 'result' (found|nothing|blocked) and "
          f"'findings', then: redesign.py validate-research")
    return 0


def is_url(value: Any) -> bool:
    return isinstance(value, str) and bool(re.match(r"https?://[^\s/]+\.[^\s]+", value))


def is_date(value: Any) -> bool:
    try:
        dt.date.fromisoformat(str(value)[:10])
        return True
    except ValueError:
        return False


def validate_research(data: Any) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    notes: list[str] = []
    if not isinstance(data, dict):
        return ["research.json must be an object"], notes
    subject = data.get("subject") or {}
    if not subject.get("name"):
        errors.append("subject.name is empty — whom was researched?")
    queries = [q for q in data.get("queries") or [] if isinstance(q, dict)]
    done = [q for q in queries if q.get("result") in ("found", "nothing", "blocked")]
    if len(done) < 3:
        errors.append(f"only {len(done)} searches have a result (found|nothing|blocked) — run at least the register, "
                      f"a review platform and a business directory")
    if not any(re.search(r"register", str(q.get("where", "")), re.I) and q in done for q in queries):
        errors.append("the register search (Handels-/Vereinsregister) has no result — record found, nothing or blocked")
    for i, q in enumerate(queries):
        if q.get("result") == "":
            notes.append(f"query {i + 1} ({q.get('where')}) not run")
    findings = data.get("findings") or []
    real = [f for f in findings if isinstance(f, dict) and str(f.get("value", "")).strip()]
    for i, f in enumerate(real):
        where = f"finding {i + 1} ({f.get('field') or f.get('category')})"
        if f.get("category") not in RESEARCH_CATEGORIES:
            errors.append(f"{where}: category '{f.get('category')}' is not allowed — use one of "
                          f"{', '.join(RESEARCH_CATEGORIES)}")
        if not is_url(f.get("source_url")):
            errors.append(f"{where}: source_url missing — every fact needs the page it comes from")
        if not is_date(f.get("retrieved")):
            errors.append(f"{where}: retrieved must be a date (YYYY-MM-DD)")
        if f.get("use") and f["use"] not in RESEARCH_USES:
            errors.append(f"{where}: use must be one of {', '.join(RESEARCH_USES)}")
        blob = f"{f.get('field', '')} {f.get('value', '')}"
        if FORBIDDEN.search(blob):
            errors.append(f"{where}: private data ('{FORBIDDEN.search(blob).group(0)}') — only public business "
                          f"information may be collected; remove it")
        if f.get("category") == "team_role":
            if DATE_LIKE.search(str(f.get("value"))):
                errors.append(f"{where}: a date next to a person — birth dates are never collected")
            if not re.search(r"\(|,|–|-", str(f.get("value"))) and not f.get("role"):
                errors.append(f"{where}: a person needs their business role (e.g. 'Anna Muster (Geschäftsführerin)')")
        if f.get("category") == "review_summary" and (
                re.search(r"[„“\"«»]|\b(?:Herr|Frau)\b|\b[A-ZÄÖÜ][a-zäöüß]+ [A-ZÄÖÜ]\.", str(f.get("value")))
                or not re.search(r"\d", str(f.get("value")))):
            errors.append(f"{where}: review_summary is an aggregate (platform, average, count) — no quotes, no "
                          f"reviewer names; themes go to reviews.themes in your own words")
        if f.get("category") == "competitor" and f.get("use") == "site":
            errors.append(f"{where}: competitors are for the analysis only — never shown on the site")
    reviews = data.get("reviews") or {}
    for i, p in enumerate(reviews.get("platforms") or []):
        if not isinstance(p, dict) or not p.get("name"):
            continue
        bad = REVIEW_PERSON_KEYS & {k.lower() for k in p}
        if bad or any(isinstance(v, list) and v and isinstance(v[0], dict) for v in p.values()):
            errors.append(f"review platform {p.get('name')}: only aggregates (rating, count, url) — no single reviews or "
                          f"reviewer names")
        if not is_url(p.get("url")):
            errors.append(f"review platform {p.get('name')}: url missing")
    for theme_list in (reviews.get("themes") or {}).values():
        for t in theme_list or []:
            if isinstance(t, str) and re.search(r"\b(?:Herr|Frau)\s[A-ZÄÖÜ]|„.{40,}“|\".{40,}\"", t):
                errors.append(f"review theme '{t[:40]}…' quotes or names a person — summarize in your own words")
    for c in data.get("competitors") or []:
        if isinstance(c, dict) and c.get("name") and not is_url(c.get("url")):
            notes.append(f"competitor {c['name']}: no url")
    if not real:
        notes.append("no findings recorded — fine only when every search found nothing")
    return errors, notes


def cmd_validate_research(args: argparse.Namespace) -> int:
    path = Path(args.file or Path(args.out_dir) / "research.json")
    errors, notes = validate_research(read_json(path))
    for n in notes:
        print(f"  ○ {n}")
    for e in errors:
        print(f"  ✗ {e}")
    if errors:
        print(f"[redesign] research NOT valid — {len(errors)} problem(s)")
        return 1
    print("[redesign] research valid — public business information only, every fact with source")
    return 0


# ─── plan ─────────────────────────────────────────────────────────────────────

FIELD_KEYS = {
    "Anschrift": ("anschrift", "adresse", "address", "straße", "sitz"),
    "Telefon": ("telefon", "phone", "tel."),
    "E-Mail": ("e-mail", "email", "mail"),
    "Öffnungszeiten": ("öffnungszeit", "sprechzeit", "opening"),
    "USt-IdNr.": ("ust", "umsatzsteuer", "vat"),
    "Registernummer": ("registernummer", "hrb", "hra", "vereinsregister", "register number"),
    "Registergericht": ("registergericht", "amtsgericht"),
    "Vertretungsberechtigt": ("geschäftsführ", "inhaber", "vorstand", "vertretungsberechtigt", "owner", "managing"),
    "Firma": ("firma", "firmenname", "company name"),
}
RESEARCH_FIELD = {"Registernummer": "Registernummer", "Registergericht": "Registergericht", "Anschrift": "Anschrift",
                  "Telefon": "Telefon", "E-Mail": "E-Mail", "Öffnungszeiten": "Öffnungszeiten",
                  "Geschäftsführung": "Vertretungsberechtigt", "Vorstand": "Vertretungsberechtigt",
                  "Inhaber": "Vertretungsberechtigt", "Rechtsform": "Rechtsform", "Firma": "Firma"}
REQUIRED_FACTS = ("Firma", "Anschrift", "Telefon", "E-Mail", "Vertretungsberechtigt")
# Industries whose software already has the product's core (a restaurant takes reservations itself).
COVERED_BY = {"booking": ("restaurant", "medical-practice", "trades", "notary", "law-firm", "tax-advisor"),
              "invoicing": ("trades", "law-firm", "tax-advisor", "notary"), "helpdesk": (), "shop": ()}
HOURS_INDUSTRIES = {"restaurant", "medical-practice", "trades", "booking", "shop", "tax-advisor", "law-firm", "notary"}


def field_of(text: str) -> str | None:
    low = text.lower()
    for field, keys in FIELD_KEYS.items():
        if any(k in low for k in keys):
            return field
    return None


def merge_research(facts: list[dict[str, Any]], research: dict[str, Any] | None
                   ) -> tuple[list[dict[str, Any]], list[str]]:
    """Research findings join the facts with their source; differing values become conflicts to verify."""
    merged = [dict(f) for f in facts]
    conflicts: list[str] = []
    if not research:
        return merged, conflicts
    for f in research.get("findings") or []:
        if not isinstance(f, dict) or not str(f.get("value", "")).strip() or f.get("category") == "competitor":
            continue
        field = RESEARCH_FIELD.get(str(f.get("field", "")), str(f.get("field") or f.get("category")))
        value = clean(str(f["value"]))
        same = [m for m in merged if m["field"] == field]
        norm_v = digits(value) if field in ("Telefon", "Fax") else value.lower()
        if any((digits(m["value"]) if field in ("Telefon", "Fax") else m["value"].lower()) == norm_v for m in same):
            for m in same:
                m.setdefault("confirmed_by", []).append(f.get("source_url"))
            continue
        if same and field in ("Anschrift", "Telefon", "E-Mail", "Registernummer", "Registergericht", "Firma"):
            conflicts.append(f"{field}: Webseite „{same[0]['value']}“ ≠ {f.get('source_url')} „{value}“ — "
                             f"beim Betreiber klären")
        merged.append({"field": field, "value": value, "show": f.get("use") in ("site", "impressum"),
                       "category": f.get("category"),
                       "source": {"type": "research", "url": f.get("source_url"), "retrieved": f.get("retrieved")}})
    reviews = research.get("reviews") or {}
    for p in reviews.get("platforms") or []:
        if isinstance(p, dict) and p.get("name") and p.get("rating") is not None:
            merged.append({"field": "Bewertungen", "value": f"{p['name']}: {p['rating']} ({p.get('count')} Bewertungen)",
                           "show": False, "category": "review_summary",
                           "source": {"type": "research", "url": p.get("url"), "retrieved": p.get("retrieved")},
                           "to_verify": "Nur für die Analyse; Bewertungen auf der Seite nur verlinken"})
    order = {f: i for i, f in enumerate(FACT_ORDER)}
    merged.sort(key=lambda f: order.get(f["field"], len(order)))
    for i, f in enumerate(merged):
        f["id"] = f"F-{i + 1:03d}"
    return [{"id": f.pop("id"), **f} for f in merged], conflicts


def detection_text(site: dict[str, Any], facts: dict[str, Any], research: dict[str, Any] | None, wishes: str) -> str:
    pages = sorted(site["pages"], key=lambda p: priority_of(p["url"]))
    home = pages[0] if pages else {"title": "", "description": "", "headings": [], "og": {}}
    parts = [home.get("title", ""), home.get("description", ""), home.get("og", {}).get("og:site_name", ""),
             *(h["text"] for h in home.get("headings", []) if h["level"] <= 2),
             *(p["title"] for p in pages[:12]),
             *(f["value"] for f in facts.get("facts") or [] if f["field"] in ("Firma", "Leistung", "Kategorie (Google)")),
             facts.get("profile_category", "")]
    if research:
        parts += [str(f.get("value")) for f in research.get("findings") or []
                  if isinstance(f, dict) and f.get("category") in ("services", "listing", "association")]
    return " ".join([*parts, wishes])


def choose_blueprints(site: dict[str, Any], facts: dict[str, Any], research: dict[str, Any] | None, wishes: str,
                      industry: str | None) -> dict[str, Any]:
    by_schema = [SCHEMA_TYPES[t.lower()] for t in facts.get("schema_types") or [] if t.lower() in SCHEMA_TYPES]
    by_schema = [*(GOOGLE_TYPES[t] for t in facts.get("profile_types") or [] if t in GOOGLE_TYPES), *by_schema]
    detected = blueprint.detect(detection_text(site, facts, research, wishes))
    ids = {b["id"]: b for b in blueprint.all_blueprints()}
    industries = [m["id"] for m in detected["matches"] if m["kind"] == "industry"]
    products = [m["id"] for m in detected["matches"] if m["kind"] == "product" and m["id"] not in ("website", "crm")]
    chosen_industry = industry or next((i for i in by_schema if blueprint.kind(ids[i]) == "industry"), None) \
        or (industries[0] if industries else None)
    reason = ("--industry" if industry else "schema.org type of the old site" if chosen_industry in by_schema
              else "words on the old site" if chosen_industry else "no industry blueprint matches")
    extra = [p for p in [*by_schema, *products] if p in ids and blueprint.kind(ids[p]) == "product"
             and p not in ("website", "crm") and chosen_industry not in COVERED_BY.get(p, ())]
    with_ids = [i for i in dict.fromkeys([*([chosen_industry] if chosen_industry else []), *extra[:2], "crm"])]
    tier = detected["tier"] if any(w in blueprint.norm(wishes) for t in ("enterprise", "mvp")
                                   for w in blueprint.TIER_WORDS[t]) else "pro"
    return {"primary": "website", "context": [chosen_industry] if chosen_industry else [], "with": with_ids,
            "industry": chosen_industry, "industry_reason": reason, "tier": tier, "products": extra[:2]}


def new_path_for(old: str, pages: list[str]) -> str:
    """The page of the new site that replaces an old URL (same slug, or the closest by keyword)."""
    path = urllib.parse.urlsplit(old).path.lower().rstrip("/") or "/"
    if path == "/":
        return "/"
    slug = re.sub(r"\.(html?|php|aspx?|jsp)$", "", path.split("/")[-1])
    slug = slug.replace("_", "-")
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        slug = slug.replace(a, b)
    statics = [p for p in pages if "[" not in p]
    for p in statics:
        if p.rstrip("/").split("/")[-1] == slug:
            return p
    aliases = {"kontakt": ("/kontakt", "/reservierung", "/termin", "/anfrage", "/beratung"),
               "contact": ("/kontakt", "/reservierung", "/termin", "/anfrage", "/beratung"), "impressum": "/impressum", "imprint": "/impressum",
               "datenschutz": "/datenschutz", "privacy": "/datenschutz", "about": "/ueber-uns", "team": "/ueber-uns",
               "leistung": "/leistungen", "angebot": "/leistungen", "service": "/leistungen", "speisekarte": "/speisekarte",
               "menu": "/speisekarte", "karte": "/speisekarte", "blog": "/journal", "news": "/journal",
               "aktuelles": "/journal", "reserv": "/reservierung", "termin": "/termin", "jobs": "/karriere",
               "karriere": "/karriere"}
    for key, targets in aliases.items():
        if key in slug:
            for target in (targets if isinstance(targets, tuple) else (targets,)):
                for p in statics:
                    if p == target or p.endswith(target):
                        return p
    for p in statics:
        last = p.rstrip("/").split("/")[-1]
        if last and (last in slug or slug in last):
            return p
    return "/"


def demo_gaps(facts: list[dict[str, Any]], industry: str | None) -> list[str]:
    have = {f["field"] for f in facts}
    needed = list(REQUIRED_FACTS)
    if industry in HOURS_INDUSTRIES:
        needed.append("Öffnungszeiten")
    if any(re.search(r"GmbH|UG|AG|KG|e\.\s?V\.|eG|PartG", f["value"]) for f in facts if f["field"] in ("Firma", "Rechtsform")):
        needed += ["Registernummer", "Registergericht"]
    return [n for n in needed if n not in have]


def build_plan(site: dict[str, Any], facts: dict[str, Any], research: dict[str, Any] | None, wishes: str,
               industry: str | None, tier: str | None, project_name: str | None,
               photos: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    choice = choose_blueprints(site, facts, research, wishes, industry)
    if tier:
        choice["tier"] = tier
    merged, conflicts = merge_research(facts.get("facts") or [], research)
    name = project_name or first(merged, "Firma") or site["site"].split(".")[0].title()
    kind = site.get("source_kind", "website")
    ids = {b["id"]: b for b in blueprint.all_blueprints()}
    draft = blueprint.expand(ids["website"], choice["tier"], {}, name,
                             with_bps=[ids[i] for i in choice["with"]],
                             context_bps=[ids[i] for i in choice["context"]], platform="custom")
    old_pages = [p for p in site["pages"] if p.get("status") == 200]
    redirects = []
    for p in old_pages:
        old = p["path"]
        new = new_path_for(p["url"], draft["pages"])
        if old.rstrip("/") != new.rstrip("/") or old == "/":
            if old != "/":
                redirects.append({"from": old, "to": new, "status": 301})
    gaps = demo_gaps(merged, choice["industry"])
    lang = (site.get("lang") or "de")[:2].lower()
    draft["ui_language"] = lang if lang in ("de", "en", "fr", "it", "es", "nl", "pl", "tr") else draft.get("ui_language", "de")
    brand = site.get("brand") or {}
    design = dict(draft.get("design_direction") or {})
    design["existing_brand"] = {
        "colors": brand.get("colors", [])[:6], "fonts": brand.get("fonts", []),
        "logo": first(merged, "Logo"),
        "rule": "Wiedererkennung behalten (Logo, Hauptfarbe), alles andere neu und zeitgemäß gestalten; "
                "Schriften lokal ausliefern."}
    draft["design_direction"] = design
    to_verify = [*conflicts,
                 *(f"{f['field']}: {f['to_verify']}" for f in merged if f.get("to_verify")),
                 "Bildrechte: Bilder der alten Seite nur übernehmen, wenn sie dem Betreiber gehören oder lizenziert sind",
                 *(["Keine eigene Webseite: Domain mit dem Betreiber festlegen und nach dem Go-live im Google-Profil "
                    "eintragen"] if kind == "google_profile" else []),
                 *(f"{g}: weder auf der alten Seite noch in der Recherche gefunden — beim Betreiber erfragen" for g in gaps)]
    draft["to_verify"] = list(dict.fromkeys(to_verify))
    manifest = photos if photos is not None else {}
    open_consent = [p["id"] for p in manifest.get("business") or [] if p.get("rights") == "consent_required"]
    photos_plan = ({"manifest": f"{DEFAULT_OUT}/photos.json", "selection": manifest.get("selection") or {},
                    "business": len(manifest.get("business") or []), "stock": len(manifest.get("stock") or []),
                    "consent_open": open_consent,
                    "rule": "Betriebsfotos erst nach Einwilligung (redesign.py photos consent), sonst Stockfoto im Slot"}
                   if photos is not None else None)
    if photos is None:
        draft["to_verify"].append("Fotos: redesign.py photos collect ausführen (Betriebsfotos + passende Stockfotos)")
    elif open_consent:
        draft["to_verify"].append(f"Fotos des Betriebs: Einwilligung des Betreibers für {len(open_consent)} Foto(s) "
                                  f"einholen und mit redesign.py photos consent --note … festhalten — bis dahin "
                                  f"Stockfotos verwenden")
    plink = (site.get("profile") or {}).get("link") or next(
        (f["value"].split(": ", 1)[-1] for f in merged if f["field"] == "Social Media"
         and re.search(r"google\.|share\.google|goo\.gl|g\.page", f["value"])), "")
    gbp = google_profile_module(plink, bool(plink))
    add_google_profile(draft, gbp)
    if not plink:
        draft["to_verify"].append("Google-Profil: Link zum Unternehmensprofil beim Betreiber erfragen (für Anbindung "
                                  "und Link auf der Seite)")
    draft["to_verify"].append("Google-Profil-Anbindung: Inhaber muss den Zugang per Google-Anmeldung freigeben; "
                              "Zugang zu den Business Profile APIs beantragen (bis 14 Tage)")
    phone = first(merged, "Telefon")
    header = {"name": name, "navigation": [p for p in draft["pages"] if "[" not in p and p.count("/") == 1][:7]}
    if phone:
        # The call button the user sees first on a phone: "Jetzt anrufen" → tel: in E.164.
        header["call"] = {"label": "Jetzt anrufen", "href": tel_href(phone), "phone": phone}
    draft["redesign"] = {
        "source_url": site["source_url"],
        "source_kind": kind,
        **({"profile": {"link": (site.get("profile") or {}).get("link"),
                        "input_url": (site.get("profile") or {}).get("input_url"),
                        "via": (site.get("profile") or {}).get("via"),
                        "website": (site.get("profile") or {}).get("website") or None}}
           if site.get("profile") else {}),
        "header": header,
        "google_business_profile": gbp["section"],
        "crawled_at": site.get("crawled_at"),
        "old_platform": site.get("platform") or "unbekannt",
        "pages_read": len(old_pages),
        "facts": merged,
        "redirects": redirects,
        "findings": site.get("findings") or [],
        "research": f"{DEFAULT_OUT}/research.json" if research else None,
        "research_skipped": None if research else "keine Recherche durchgeführt — bitte nachholen",
        "admin": {"required": True, "blueprints": choice["with"],
                  "why": "Jeder Relaunch liefert eine Verwaltung mit CRM (Kunden, Anfragen, Aktivitäten) — "
                         "Anfragen aus Kontaktformular und Buchung landen dort, nicht im Postfach."},
        "assets": {"images_dir": f"{DEFAULT_OUT}/images", "documents_dir": f"{DEFAULT_OUT}/documents",
                   "rights": "to_verify"},
        "photos": photos_plan,
        "gaps": gaps,
        "seed_from_facts": True,
    }
    draft["demo_facts"] = []
    plan = {
        "source_url": site["source_url"],
        "source_kind": kind,
        "call_button": header.get("call", {}).get("href", ""),
        "project_name": name,
        "blueprint": {k: choice[k] for k in ("primary", "with", "context", "tier", "industry", "industry_reason")},
        "expand_command": "blueprint.py expand website --tier {t}{w}{c} --platform custom".format(
            t=choice["tier"], w="".join(f" --with {i}" for i in choice["with"]),
            c="".join(f" --context {i}" for i in choice["context"])),
        "needs_domain_brief": choice["industry"] is None,
        "pages_old": len(old_pages),
        "pages_new": len(draft["pages"]),
        "modules": len(draft["features"]),
        "criteria": len(draft["acceptance_criteria"]),
        "facts": len(merged),
        "conflicts": conflicts,
        "gaps": gaps,
        "redirects": len(redirects),
        "findings": len(site.get("findings") or []),
        "research": bool(research),
        "wishes": wishes,
    }
    return plan, draft


def brief_markdown(plan: dict[str, Any], draft: dict[str, Any], site: dict[str, Any]) -> str:
    r = draft["redesign"]
    if r.get("source_kind") == "google_profile":
        origin = (f"Quelle: Google-Unternehmensprofil {plan['source_url']} (keine eigene Webseite, gelesen am "
                  f"{(r.get('crawled_at') or '')[:10]} per {(r.get('profile') or {}).get('via') or '?'})")
    else:
        origin = (f"Alte Seite: {plan['source_url']} ({r['old_platform']}, {plan['pages_old']} Seiten gelesen am "
                  f"{(r.get('crawled_at') or '')[:10]})")
        if r.get("profile"):
            origin += f"; Google-Profil: {r['profile'].get('link')}"
    header = r.get("header") or {}
    lines = [f"# Relaunch-Plan: {plan['project_name']}", "", origin, "",
             "## Header & Navigation", "",
             f"- Name: {header.get('name', plan['project_name'])}",
             f"- Direkt-Button: „{header['call']['label']}“ → `{header['call']['href']}`" if header.get("call")
             else "- Direkt-Button „Jetzt anrufen“: keine Telefonnummer gefunden — beim Betreiber erfragen",
             f"- Navigation: {', '.join(header.get('navigation') or []) or '—'}", "",
             "## Was gebaut wird", "",
             f"- Neue Webseite + Verwaltungssoftware, Stufe **{plan['blueprint']['tier']}**: {plan['modules']} Module, "
             f"{plan['criteria']} Abnahmekriterien, {plan['pages_new']} Seiten",
             f"- Blueprints: website{''.join(' + ' + w for w in plan['blueprint']['with'])}"
             f" (Branche: {plan['blueprint']['industry'] or 'keine Vorlage — domain_brief nötig'}, "
             f"{plan['blueprint']['industry_reason']})",
             f"- Verwaltung: {r['admin']['why']}", ""]
    if plan["wishes"]:
        lines += [f"- Wünsche des Auftraggebers: {plan['wishes']}", ""]
    lines += ["## Angaben mit Herkunft", "", "| ID | Feld | Wert | Quelle | Auf der Seite |", "|---|---|---|---|---|"]
    for f in r["facts"]:
        src = f["source"]
        where = f"{src.get('type')}: {src.get('url') or ''}"
        value = f["value"].replace("|", "/")
        lines.append(f"| {f['id']} | {f['field']} | {value[:90]} | {where} | {'ja' if f.get('show') else 'nein'} |")
    g = r.get("google_business_profile")
    if g:
        lines += ["", "## Anbindung Google-Profil", "",
                  f"- Profil: {g.get('profile_link') or 'Link noch offen'}",
                  f"- Ohne Freigabe (nur lesen, Places API): {', '.join(g['read_without_consent'])}",
                  f"- Nach Freigabe des Inhabers (OAuth, {g['oauth_scope'].rsplit('/', 1)[-1]}): "
                  f"{', '.join(g['after_owner_consent'])}",
                  *(f"- Schritt: {s}" for s in g["operator_steps"])]
    ph = r.get("photos")
    lines += ["", "## Fotos", ""]
    if ph:
        lines += [f"- {ph['business']} Fotos des Betriebs (Einwilligung offen: {len(ph['consent_open'])}), "
                  f"{ph['stock']} freie Stockfotos mit Lizenz — Liste mit Quelle und Lizenz: `{ph['manifest']}`"]
        lines += [f"- {slot}: {', '.join(ids) or '—'}" for slot, ids in ph["selection"].items()]
    else:
        lines += ["- noch nicht gesucht — `redesign.py photos collect`"]
    lines += ["", "## Widersprüche und offene Punkte", ""]
    lines += [f"- {t}" for t in draft.get("to_verify") or []] or ["- keine"]
    lines += ["", "## Schwächen der alten Seite", ""]
    lines += [f"- [{f['severity']}] {f['finding']}" for f in r["findings"]] or ["- keine gefunden"]
    lines += ["", "## Weiterleitungen (301)", ""]
    lines += [f"- `{x['from']}` → `{x['to']}`" for x in r["redirects"]] or ["- keine nötig"]
    docs = site.get("documents") or []
    if docs:
        lines += ["", "## Dokumente der alten Seite", ""]
        lines += [f"- {d.get('text') or d['url']}: {d['url']}" + (f" (gespeichert: {d['file']})" if d.get("file") else "")
                  for d in docs]
    lines += ["", "## Nächster Schritt", "",
              "spec-analyzer baut `.onecommand-spec.json` auf `.onecommand/blueprint-spec.json` auf, übernimmt "
              "`redesign` unverändert und füllt Lücken nur als `demo_facts`. Danach prüft "
              "`redesign.py check --spec .onecommand-spec.json`.", ""]
    return "\n".join(lines)


def cmd_plan(args: argparse.Namespace) -> int:
    out = Path(args.out_dir)
    site = read_json(out / "site.json")
    facts = read_json(out / "facts.json") if (out / "facts.json").exists() else extract_facts(site)
    research = None
    rpath = out / "research.json"
    if rpath.exists():
        research = read_json(rpath)
        errors, _ = validate_research(research)
        if errors:
            for e in errors:
                print(f"  ✗ {e}")
            print("[redesign] research.json is not valid — fix it first (redesign.py validate-research)")
            return 1
    photos = read_json(out / "photos.json") if (out / "photos.json").exists() else None
    plan, draft = build_plan(site, facts, research, args.wishes or "", args.industry, args.tier, args.project_name,
                             photos)
    write_json(out / "plan.json", plan)
    spec_out = Path(args.spec_out)
    write_json(spec_out, draft)
    (out / "brief.md").write_text(brief_markdown(plan, draft, site), encoding="utf-8")
    print(f"[redesign] plan: {plan['expand_command']}")
    print(f"[redesign] {plan['project_name']}: {plan['modules']} modules, {plan['criteria']} criteria, "
          f"{plan['facts']} facts with source, {len(plan['gaps'])} gaps, {len(plan['conflicts'])} conflicts, "
          f"{plan['redirects']} redirects → {spec_out}, {out / 'brief.md'}")
    if not research:
        print("  ○ no research.json — run 'redesign.py research' and the searches before the build")
    if plan["needs_domain_brief"]:
        print("  ○ no industry blueprint — the spec needs a domain_brief for the admin part (blueprint.py brief)")
    return 0


# ─── check ────────────────────────────────────────────────────────────────────

TEXT_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".json", ".md", ".mdx", ".html", ".php", ".vue", ".svelte",
                 ".astro", ".yml", ".yaml", ".txt", ".sql", ".prisma", ".css"}
SKIP_DIRS = {"node_modules", ".git", ".next", ".onecommand", "dist", "build", "coverage", ".turbo", "vendor",
             "test-results", "playwright-report", ".vercel", "out"}


def project_text(project: Path) -> str:
    chunks = []
    for root, dirs, files in os.walk(project):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            path = Path(root) / name
            if path.suffix.lower() in TEXT_SUFFIXES and path.name != ".onecommand-spec.json":
                try:
                    if path.stat().st_size < 1_500_000:
                        chunks.append(path.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
    return "\n".join(chunks)


def appears(value: str, field: str, haystack: str, haystack_digits: str) -> bool:
    if field in ("Telefon", "Fax"):
        d = digits(value)
        return len(d) >= 6 and (d in haystack_digits or d[2:] in haystack_digits)
    if field == "Social Media":
        url = value.split(": ", 1)[-1]
        return host_key(urllib.parse.urlsplit(url).netloc) in haystack.lower() and \
            urllib.parse.urlsplit(url).path.strip("/").lower() in haystack.lower()
    if field == "Öffnungszeiten":
        times = re.findall(r"\d{1,2}[:.]\d{2}", value)
        if times:
            return all(t.replace(".", ":") in haystack or t.replace(":", ".") in haystack for t in times)
    needle = re.sub(r"\s+", " ", value).strip().lower()
    if needle in haystack:
        return True
    words = [w for w in re.split(r"[\s,;]+", needle) if len(w) > 2]
    return bool(words) and all(w in haystack for w in words)


def check(spec: dict[str, Any], project: Path | None, base: Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    notes: list[str] = []
    r = spec["redesign"]
    if not is_url(r.get("source_url")):
        errors.append("redesign.source_url must be the old site's address")
    facts = [f for f in r.get("facts") or [] if isinstance(f, dict)]
    if not facts:
        errors.append("redesign.facts is empty — run redesign.py facts/plan; the new site is built from real data")
    for f in facts:
        where = f"fact {f.get('id', '?')} ({f.get('field')})"
        src = f.get("source") if isinstance(f.get("source"), dict) else {}
        if src.get("type") not in ("site", "profile", "research", "customer"):
            errors.append(f"{where}: source.type must be site, profile, research or customer")
        elif src["type"] in ("site", "profile", "research") and not is_url(src.get("url")):
            errors.append(f"{where}: source.url missing — say where this comes from")
        elif src["type"] == "customer" and not str(src.get("note", "")).strip():
            errors.append(f"{where}: customer facts need source.note (who said it, when)")
        blob = f"{f.get('field', '')} {f.get('value', '')}"
        if FORBIDDEN.search(blob) or (f.get("field") == "Vertretungsberechtigt" and DATE_LIKE.search(str(f.get("value")))):
            errors.append(f"{where}: private data — only public business information")
        if f.get("category") == "review_summary" and f.get("show"):
            errors.append(f"{where}: review summaries are for the analysis — link the profile instead of showing them")
    ref = spec.get("blueprint") or {}
    admin = [ref.get("id"), *(ref.get("with") or [])]
    if "crm" not in admin:
        errors.append("a redesign always ships administration software: blueprint.with must contain 'crm' "
                      "(and the industry's software when a blueprint matches)")
    for planned in (r.get("admin") or {}).get("blueprints") or []:
        if planned not in admin:
            errors.append(f"the plan's admin software '{planned}' is missing from blueprint.with — keep it "
                          f"(redesign.admin.blueprints)")
    if ref.get("platform") == "wordpress":
        notes.append("WordPress platform: the CRM still needs the custom admin — check the plan")
    industry = (r.get("admin") or {}).get("blueprints") or []
    if ref and not ref.get("context") and not spec.get("domain_brief"):
        errors.append("no industry blueprint matched — add a domain_brief for the admin part (blueprint.py brief)")
    pages = spec.get("pages") or []

    def known(path: str) -> bool:
        path = path.split("?")[0].rstrip("/") or "/"
        for p in pages:
            pattern = "^" + re.sub(r"\\\[[^\]]+\\\]", "[^/]+", re.escape(p.rstrip("/") or "/")) + "$"
            if re.match(pattern, path):
                return True
        return path == "/"

    redirects = [x for x in r.get("redirects") or [] if isinstance(x, dict)]
    covered = {str(x.get("from", "")).rstrip("/") or "/" for x in redirects}
    for x in redirects:
        if not known(str(x.get("to", ""))) and not is_url(x.get("to")):
            errors.append(f"redirect {x.get('from')} → {x.get('to')}: the target is not a page of the new site")
    site_file = base / DEFAULT_OUT / "site.json"
    if site_file.exists():
        site = read_json(site_file)
        for p in site.get("pages") or []:
            path = p["path"].rstrip("/") or "/"
            if p.get("status") == 200 and path not in covered and not known(path):
                errors.append(f"old URL {p['path']} has no 301 redirect and no page of the same path — "
                              f"links and search rankings would break")
    else:
        notes.append(f"{site_file} not found — redirect coverage not checked")
    have = {f.get("field") for f in facts if str(f.get("value", "")).strip()}
    demo = [d for d in spec.get("demo_facts") or [] if isinstance(d, dict)]
    for d in demo:
        field = field_of(str(d.get("field", "")))
        if field and field in have:
            real = next(f for f in facts if f.get("field") == field)
            errors.append(f"demo fact '{d.get('field')}' is invented although {real['id']} has the real value "
                          f"({real['value'][:60]}) from {real['source'].get('url') or real['source'].get('type')}")
        if "demo" not in str(d.get("source", "")).lower():
            errors.append(f"demo fact '{d.get('field')}': source must say it is a demo value")
    if len(demo) > 6:
        notes.append(f"{len(demo)} demo facts — ask the operator for the missing ones before go-live")
    research_path = r.get("research")
    if research_path:
        rp = Path(research_path) if Path(research_path).is_absolute() else base / research_path
        if rp.exists():
            rerr, _ = validate_research(read_json(rp))
            errors += [f"research: {e}" for e in rerr]
        else:
            errors.append(f"redesign.research points to {research_path}, which does not exist")
    elif not str(r.get("research_skipped") or "").strip() or "nachholen" in str(r.get("research_skipped")):
        errors.append("no research — run redesign.py research and the searches (or give the reason in research_skipped)")
    if project:
        text = project_text(project)
        low = re.sub(r"\s+", " ", text).lower()
        low_digits = re.sub(r"\D", "", text)
        low_digits = low_digits + " " + re.sub(r"\D", "", text.replace("+49", "0"))
        for f in facts:
            if f.get("show") and str(f.get("value", "")).strip() and f.get("field") not in ("Logo", "Dokument"):
                if not appears(str(f["value"]), str(f.get("field")), low, low_digits):
                    errors.append(f"fact {f.get('id')} ({f.get('field')}: {str(f['value'])[:60]}) is marked show but "
                                  f"does not appear in the built project")
        if redirects and "redirect" not in low:
            errors.append("the project defines no redirects — add every redesign.redirects entry (e.g. next.config "
                          "redirects(), permanent: true)")
        else:
            for x in redirects:
                old = str(x.get("from", "")).split("?")[0].lower()
                if old and old not in low:
                    errors.append(f"redirect {x.get('from')} → {x.get('to')} is not defined in the project "
                                  f"(next.config redirects(), permanent: true)")
    if r.get("google_business_profile") and GBP_FEATURE not in (spec.get("features") or []):
        errors.append(f"the Google profile connection was planned (redesign.google_business_profile) but the feature "
                      f"'{GBP_FEATURE}' is missing from features — keep the module")
    if project:
        leak = RE_GOOGLE_SECRET.search(text)
        if leak:
            errors.append(f"a Google API key or OAuth client secret is in the code ({leak.group(0)[:8]}…) — read it "
                          f"from the environment")
    photos_ref = r.get("photos") or {}
    manifest_file = base / str(photos_ref.get("manifest") or f"{DEFAULT_OUT}/photos.json")
    manifest = read_json(manifest_file) if manifest_file.exists() else None
    if manifest:
        errors += check_photos(manifest)
    if project and manifest:
        for p in manifest.get("business") or []:
            name = Path(str(p.get("file") or "")).name
            src = str(p.get("src") or "")
            used = (name and name in text) or (src and is_url(src) and src in text) or str(p.get("id")) in text
            if p.get("rights") != "consent_given" and used:
                errors.append(f"photo {p['id']} ({p.get('origin')}) is used in the project without the operator's "
                              f"consent — record it (redesign.py photos consent) or use a stock photo")
    call = ((r.get("header") or {}).get("call") or {})
    phones = [f for f in facts if f.get("field") == "Telefon" and f.get("show")]
    if phones and not call.get("href"):
        errors.append("redesign.header.call is missing — a phone number is known, the header needs the "
                      "'Jetzt anrufen' button (tel: link)")
    elif call.get("href") and not re.fullmatch(r"tel:\+\d{6,15}", str(call["href"])):
        errors.append(f"redesign.header.call.href '{call['href']}' must be tel:+<country><number> (E.164)")
    if project and call.get("href"):
        wanted = str(call["href"])[4:]
        found = {tel_href(m)[4:] for m in re.findall(r"tel:([+\d][\d\s/().-]{4,24}\d)", text)}
        if wanted not in found:
            errors.append(f"the call button {call['href']} ('{call.get('label')}') is not in the built project — "
                          f"link the header button to it")
    if industry:
        notes.append(f"admin software: {', '.join(industry)}")
    return errors, notes


def cmd_check(args: argparse.Namespace) -> int:
    spec_path = Path(args.spec)
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"[redesign] cannot read spec {spec_path}: {exc}", file=sys.stderr)
        return 2
    if not spec.get("redesign"):
        print("[redesign] not applicable — spec has no redesign section")
        return 3
    project = Path(args.project_dir) if args.project_dir else None
    base = project or spec_path.resolve().parent
    errors, notes = check(spec, project, base)
    for n in notes:
        print(f"  ○ {n}")
    for e in errors:
        print(f"  ✗ {e}")
    if errors:
        print(f"[redesign] spec does NOT cover the redesign — {len(errors)} problem(s)")
        return 1
    r = spec["redesign"]
    print(f"[redesign] ok — {len(r.get('facts') or [])} facts with source, {len(r.get('redirects') or [])} redirects, "
          f"{len(spec.get('demo_facts') or [])} demo facts, admin: {', '.join((spec.get('blueprint') or {}).get('with') or [])}")
    return 0


# ─── main ─────────────────────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="redesign.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("--out-dir", default=DEFAULT_OUT, help=f"working directory (default {DEFAULT_OUT})")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("crawl", help="read the existing site")
    p.add_argument("url")
    p.add_argument("--max-pages", type=int, default=60)
    p.add_argument("--delay", type=float, default=0.4, help="seconds between requests (default 0.4)")
    p.add_argument("--max-images", type=int, default=60)
    p.add_argument("--no-images", action="store_true", help="list images, do not download them")
    p.add_argument("--no-documents", action="store_true", help="list PDFs, do not download them")
    p.add_argument("--no-render", action="store_true", help="never start a browser for JavaScript pages")
    p.add_argument("--ignore-robots", action="store_true",
                   help="only with the operator's permission (it is their own site)")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(func=cmd_crawl)

    p.add_argument("--profile-only", action="store_true", help="Google link: do not crawl the website it names")
    p.add_argument("--api-key-env", default="GOOGLE_MAPS_API_KEY", help="Google link: env var with a Places API key")

    p = sub.add_parser("profile", help="read a Google business profile (share.google, Maps link)")
    p.add_argument("url", help="share.google/…, maps.app.goo.gl/…, google.com/maps/place/…")
    p.add_argument("--from-text", help="the profile panel's text, copied with a browser")
    p.add_argument("--from-json", help="a rendered profile (the Playwright result) saved as JSON")
    p.add_argument("--name", default="", help="the business name, when the profile text does not start with it")
    p.add_argument("--api-key-env", default="GOOGLE_MAPS_API_KEY", help="env var with a Places API (New) key")
    p.add_argument("--profile-only", action="store_true", help="do not crawl the website the profile names")
    p.add_argument("--no-resolve", action="store_true", help="do not follow the short link (offline)")
    p.add_argument("--no-render", action="store_true")
    p.add_argument("--no-images", action="store_true")
    p.add_argument("--no-documents", action="store_true")
    p.add_argument("--ignore-robots", action="store_true")
    p.add_argument("--max-images", type=int, default=12)
    p.add_argument("--max-pages", type=int, default=60)
    p.add_argument("--delay", type=float, default=0.4)
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(func=cmd_profile)

    p = sub.add_parser("photos", help="the business's own photos + fitting free stock photos")
    p.add_argument("action", choices=("collect", "add", "consent", "exclude", "download", "show"))
    p.add_argument("--wishes", default="", help="collect: the user's wishes (style words sharpen the search)")
    p.add_argument("--industry", help="collect: blueprint id (default: detected)")
    p.add_argument("--query", action="append", help="collect: an extra stock search term (repeatable)")
    p.add_argument("--per-query", type=int, default=6, help="collect: results kept per search and provider")
    p.add_argument("--url", help="add: the image address")
    p.add_argument("--source-url", help="add: the page the image is shown on")
    p.add_argument("--stock", action="store_true", help="add: a free stock photo (else: a photo of the business)")
    p.add_argument("--license", choices=tuple(STOCK_LICENSES), help="add --stock: unsplash or pexels")
    p.add_argument("--credit", help="add --stock: the photographer as the platform names them")
    p.add_argument("--origin", help="add: where the business's photo was found (Instagram, Gelbe Seiten …)")
    p.add_argument("--description", help="add: what the photo shows")
    p.add_argument("--slot-query", help="add: the search term it answers (helps the selection)")
    p.add_argument("--width", type=int)
    p.add_argument("--height", type=int)
    p.add_argument("--ids", nargs="*", help="consent/exclude: photo ids (consent without ids: all of the business)")
    p.add_argument("--note", help="consent: who agreed and when")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(func=cmd_photos)

    p = sub.add_parser("add-page", help="add text read with a browser or from a document")
    p.add_argument("--url", required=True)
    p.add_argument("--text-file", required=True)
    p.add_argument("--title")
    p.add_argument("--via", default="browser", choices=("browser", "document", "customer"))
    p.set_defaults(func=cmd_add_page)

    sub.add_parser("facts", help="site.json → facts.json").set_defaults(func=cmd_facts)

    p = sub.add_parser("research", help="write the research template with the searches to run")
    p.add_argument("--industry", help="blueprint id, picks the review portals of the trade")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_research)

    p = sub.add_parser("validate-research", help="check research.json")
    p.add_argument("--file")
    p.set_defaults(func=cmd_validate_research)

    p = sub.add_parser("plan", help="facts + research → plan, brief and draft spec")
    p.add_argument("--wishes", default="", help="what the operator wants beyond the old site (their words)")
    p.add_argument("--industry", help="force an industry blueprint id")
    p.add_argument("--tier", choices=blueprint.TIERS)
    p.add_argument("--project-name")
    p.add_argument("--spec-out", default=".onecommand/blueprint-spec.json")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("check", help="the spec covers the redesign")
    p.add_argument("--spec", default=".onecommand-spec.json")
    p.add_argument("--project-dir", help="also check the built code shows every fact and defines the redirects")
    p.set_defaults(func=cmd_check)

    args = ap.parse_args(argv)
    if args.cmd == "plan" and args.industry and args.industry not in {b["id"] for b in blueprint.all_blueprints()}:
        print(f"[redesign] unknown blueprint '{args.industry}'", file=sys.stderr)
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
