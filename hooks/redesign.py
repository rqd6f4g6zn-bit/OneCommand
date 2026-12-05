#!/usr/bin/env python3
"""OneCommand redesign — an existing website becomes a new site with admin software.

The old site is read completely, public business information about its operator is researched, and both turn
into facts that carry their source. The plan always combines the website with administration software (CRM at
least, plus the industry's software when a blueprint matches). Facts the old site or the research already give
are never invented as demo facts.

Subcommands
-----------
crawl URL            read the site (same host, robots.txt, sitemap, PDFs, images) → <out>/site.json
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
              "Registernummer", "USt-IdNr.", "Steuernummer", "Öffnungszeiten", "Social Media", "Logo", "Leistung",
              "Team (laut Webseite)", "Dokument", "Markenfarben", "Schriften")


class FactBook:
    def __init__(self, crawled: str):
        self.facts: list[dict[str, Any]] = []
        self.keys: set[tuple[str, str]] = set()
        self.retrieved = crawled[:10] if crawled else today()

    def add(self, field: str, value: str, url: str, how: str, show: bool = True, verify: str = "") -> None:
        value = clean(value).strip(" ,;|·")
        if not value:
            return
        key = (field, digits(value) if field in ("Telefon", "Fax") else value.lower())
        if key in self.keys:
            return
        self.keys.add(key)
        fact = {"field": field, "value": value, "show": show,
                "source": {"type": "site", "url": url, "retrieved": self.retrieved, "how": how}}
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


def extract_facts(site: dict[str, Any]) -> dict[str, Any]:
    book = FactBook(site.get("crawled_at", ""))
    global_blocks = site.get("global_blocks") or []
    schema_types: list[str] = []
    pages = sorted(site["pages"], key=lambda p: priority_of(p["url"]))
    legal_pages = [p for p in pages if re.search(r"impressum|imprint|kontakt|contact|datenschutz", p["path"], re.I)]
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
    return {"source_url": site["source_url"], "extracted_at": today(), "facts": book.numbered(),
            "schema_types": sorted(set(schema_types))}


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
    queries = [
        {"where": "Vereinsregister" if is_club else "Handelsregister / Unternehmensregister",
         "query": f"{name} {register}".strip(), "url": "https://www.handelsregister.de/ · https://www.unternehmensregister.de/",
         "collect": "Firma/Name, Rechtsform, Registernummer, Gericht, Sitz, vertretungsberechtigte Personen (Name + Rolle, "
                    "KEIN Geburtsdatum, KEIN Wohnort)", "result": ""},
        {"where": "Google Maps / Unternehmensprofil", "query": f"{name} {city}".strip(),
         "collect": "Anschrift, Telefon, Öffnungszeiten, Bewertungsschnitt und Anzahl, Kategorien", "result": ""},
        *({"where": p, "query": f"{name} {city}".strip(), "collect": "Profil, Bewertungen (zusammengefasst), Leistungen",
           "result": ""} for p in PORTALS.get(industry or "", DEFAULT_PORTALS)),
        {"where": "Branchenverzeichnisse (Gelbe Seiten, Das Örtliche, 11880)", "query": f"{name} {city}".strip(),
         "collect": "abweichende Kontaktdaten, Kategorien, Zusatzinfos", "result": ""},
        {"where": "Soziale Netzwerke (Firmenprofile)", "query": name,
         "collect": "Instagram, Facebook, LinkedIn, XING, YouTube, TikTok — nur Profile des Unternehmens", "result": ""},
        {"where": "Presse und lokale Medien", "query": f"\"{name}\" {city}".strip(),
         "collect": "Berichte, Auszeichnungen, Jubiläen, Veranstaltungen", "result": ""},
        {"where": "Web-Archiv (web.archive.org)", "query": facts.get("source_url", ""),
         "collect": "frühere Leistungen, Geschichte, Gründungsjahr", "result": ""},
        {"where": "Kammer / Verband / Dachverband", "query": name,
         "collect": "Mitgliedschaft, Zulassung, Meisterbetrieb, Fachgebiete", "result": ""},
    ]
    return {
        "subject": {"name": name, "kind": "verein" if is_club else "unternehmen", "city": city,
                    "website": facts.get("source_url", "")},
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
             *(f["value"] for f in facts.get("facts") or [] if f["field"] in ("Firma", "Leistung"))]
    if research:
        parts += [str(f.get("value")) for f in research.get("findings") or []
                  if isinstance(f, dict) and f.get("category") in ("services", "listing", "association")]
    return " ".join([*parts, wishes])


def choose_blueprints(site: dict[str, Any], facts: dict[str, Any], research: dict[str, Any] | None, wishes: str,
                      industry: str | None) -> dict[str, Any]:
    by_schema = [SCHEMA_TYPES[t.lower()] for t in facts.get("schema_types") or [] if t.lower() in SCHEMA_TYPES]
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
               industry: str | None, tier: str | None, project_name: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
    choice = choose_blueprints(site, facts, research, wishes, industry)
    if tier:
        choice["tier"] = tier
    merged, conflicts = merge_research(facts.get("facts") or [], research)
    name = project_name or first(merged, "Firma") or site["site"].split(".")[0].title()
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
                 *(f"{g}: weder auf der alten Seite noch in der Recherche gefunden — beim Betreiber erfragen" for g in gaps)]
    draft["to_verify"] = list(dict.fromkeys(to_verify))
    draft["redesign"] = {
        "source_url": site["source_url"],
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
        "gaps": gaps,
        "seed_from_facts": True,
    }
    draft["demo_facts"] = []
    plan = {
        "source_url": site["source_url"],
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
    lines = [f"# Relaunch-Plan: {plan['project_name']}", "",
             f"Alte Seite: {plan['source_url']} ({r['old_platform']}, {plan['pages_old']} Seiten gelesen am "
             f"{(r.get('crawled_at') or '')[:10]})", "",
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
    plan, draft = build_plan(site, facts, research, args.wishes or "", args.industry, args.tier, args.project_name)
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
        if src.get("type") not in ("site", "research", "customer"):
            errors.append(f"{where}: source.type must be site, research or customer")
        elif src["type"] in ("site", "research") and not is_url(src.get("url")):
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
