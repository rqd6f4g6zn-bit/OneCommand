#!/usr/bin/env python3
"""OneCommand multilingual check (spec.locales).

A site that claims "Deutsch und Englisch" is usually 90 % German: a button text
typed straight into a component, a catalog in which half the keys exist only in
de.json, an English page whose <html lang> still says "de", hreflang links that
point nowhere and a language switch that jumps to the English start page. None
of this breaks a build or an acceptance test. This script finds it.

spec.locales
------------
  {
    "default":   "de",                      # language of the original texts
    "supported": ["de", "en"],              # every language the product ships
    "routing":   "prefix",                  # prefix: /en/…  ·  cookie: same URLs, language in a cookie
    "prefix_default": false,                # true when the default language also lives under /de/…
    "cookie":    "NEXT_LOCALE",             # routing "cookie": name of the cookie
    "paths":     {"en": {"/leistungen": "/services"}},   # translated slugs (optional)
    "messages":  "messages/{locale}.json",  # catalog location (optional; common places are searched)
    "ignore":    ["src/components/legal/**"],             # files with intended fixed text (optional)
    "pages":     ["/", "/leistungen"]       # pages to check live (optional; default: public spec pages)
  }

Subcommands
-----------
validate       Check spec.locales (Phase 1). A spec with the feature "i18n" must have it.
static         Gate stage static (step "i18n"): catalogs complete per language, no empty or
               untranslated values, placeholders identical, no hard-coded UI text in components.
live           Gate stage tour (step "i18n-live"): starts the production build (or uses --base-url),
               fetches every page in every language and checks <html lang>, hreflang alternates
               (all languages + x-default, absolute URLs that answer 200) and the language switch
               (a link to the same page in every other language). Screenshots per language
               (Playwright, desktop for every page, mobile for the start page) and
               .onecommand/i18n/review.md for the agent to look at.
review-status  Exit 0 only when every screenshot in .onecommand/i18n/review.md is ticked with a note
               and no finding is open.

Exit codes: 0 ok · 1 problems found · 2 usage error · 3 not applicable (spec has no locales)
"""

from __future__ import annotations

import argparse
import fnmatch
import html.parser
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
LANG_RE = re.compile(r"^[a-z]{2,3}(-[A-Z]{2})?$")
ROUTINGS = ("prefix", "cookie")
CATALOG_CANDIDATES = ("messages/{locale}.json", "src/messages/{locale}.json", "locales/{locale}.json",
                      "src/locales/{locale}.json", "src/i18n/{locale}.json", "src/i18n/messages/{locale}.json",
                      "i18n/{locale}.json", "public/locales/{locale}/*.json", "locales/{locale}/*.json",
                      "src/locales/{locale}/*.json")
SOURCE_DIRS = ("src/app", "src/components", "src/pages", "src/features", "src/views", "app", "components", "pages")
SOURCE_EXT = (".tsx", ".jsx")
SKIP_PARTS = {"node_modules", ".next", "dist", "build", "out", ".onecommand", "__tests__", "api", "e2e", "tests"}
SKIP_FILE = re.compile(r"\.(test|spec|stories)\.[jt]sx$")
# JSX text between a tag end and the next tag start; code (calls, assignments, blocks, logic) is excluded.
JSX_TEXT = re.compile(r"(?<=[\"'\w}/])>([^<>{}();=`&|]*?)</?[A-Za-z]", re.S)
ATTR_TEXT = re.compile(r"\b(placeholder|title|alt|aria-label|label)=(?:\"([^\"{}]*)\"|'([^'{}]*)')")
WORD = re.compile(r"[A-Za-zÄÖÜäöüßÀ-ÿ]{2,}")
PLACEHOLDER = re.compile(r"\{\s*([A-Za-z_][\w.]*)\s*(?:,[^{}]*(?:\{[^{}]*\}[^{}]*)*)?\}")
DESKTOP = {"width": 1440, "height": 900}
MOBILE = {"width": 390, "height": 844}
FOOTER = "*OneCommand · Mehrsprachigkeit · Urban Holding UG*"

REVIEW_CHECKS = """\
For every listed screenshot, open it with the Read tool and check:
- **Everything is in this language**: navigation, buttons, form labels, placeholders, error and empty
  states, footer, cookie notice, dates (TT.MM.JJJJ vs. MM/DD/YYYY), numbers (1.234,50 vs. 1,234.50) and
  currencies follow the language. One German word on an English page is a finding.
- **Nothing breaks with longer words**: German texts are about 30 % longer — no truncated buttons,
  overlapping labels, two-line navigation items or cut-off headlines.
- **The language switch is visible** on desktop and mobile, names the languages in their own language
  ("Deutsch", "English") and marks the current one.
- **Translated, not transliterated**: slugs, page titles and the meta description read naturally.

Tick a line (`- [x]`) only after looking at that screenshot and end it with a note: `→ ok: <what you
checked>` or `→ see findings`. Write a problem as an indented `  - ✗ <finding>` under the line; fix it in
the code, re-run `i18n-check.py live` and the finding disappears with the new screenshots.
"""


def log(msg: str) -> None:
    print(f"[i18n] {msg}", flush=True)


def load_spec(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"[i18n] spec not found: {path}") from None
    except ValueError as exc:
        raise SystemExit(f"[i18n] spec is not valid JSON ({path}): {exc}") from None


def spec_path(project: Path, spec_arg: str) -> Path:
    return Path(spec_arg) if os.path.isabs(spec_arg) else project / spec_arg


# ─── validate ─────────────────────────────────────────────────────────────────

def validate(spec: dict[str, Any]) -> list[str]:
    loc = spec.get("locales")
    features = [str(f.get("name", f)) if isinstance(f, dict) else str(f) for f in spec.get("features") or []]
    if loc is None:
        if "i18n" in features:
            return ["feature 'i18n' without spec.locales — add {\"default\": \"de\", \"supported\": [\"de\", \"en\"], "
                    "\"routing\": \"prefix\"} so the gate can check every language"]
        return []
    if not isinstance(loc, dict):
        return ["spec.locales must be an object"]
    errors: list[str] = []
    default = loc.get("default")
    supported = loc.get("supported")
    if not isinstance(default, str) or not LANG_RE.match(default):
        errors.append("locales.default: a language code like 'de' or 'de-AT'")
    if not (isinstance(supported, list) and len(supported) >= 2 and all(isinstance(s, str) and LANG_RE.match(s) for s in supported)):
        errors.append("locales.supported: at least two language codes (a single language needs no locales section)")
    elif len(set(supported)) != len(supported):
        errors.append("locales.supported: duplicate language")
    elif isinstance(default, str) and default not in supported:
        errors.append(f"locales.supported must contain the default '{default}'")
    routing = loc.get("routing", "prefix")
    if routing not in ROUTINGS:
        errors.append(f"locales.routing: one of {', '.join(ROUTINGS)}")
    paths = loc.get("paths") or {}
    if not isinstance(paths, dict):
        errors.append("locales.paths: {\"<locale>\": {\"/seite\": \"/page\"}}")
    else:
        for lang, mapping in paths.items():
            if isinstance(supported, list) and lang not in supported:
                errors.append(f"locales.paths: '{lang}' is not in locales.supported")
            if not isinstance(mapping, dict) or not all(str(k).startswith("/") and str(v).startswith("/") for k, v in mapping.items()):
                errors.append(f"locales.paths.{lang}: map spec paths to translated paths, both starting with '/'")
            elif routing == "cookie":
                errors.append("locales.paths: translated slugs need routing 'prefix'")
    for key in ("ignore", "pages"):
        if key in loc and not (isinstance(loc[key], list) and all(isinstance(x, str) for x in loc[key])):
            errors.append(f"locales.{key}: list of strings")
    if "messages" in loc and not (isinstance(loc["messages"], str) and "{locale}" in loc["messages"]):
        errors.append("locales.messages: a path pattern containing {locale}, e.g. 'messages/{locale}.json'")
    return errors


def cmd_validate(args: argparse.Namespace) -> int:
    spec = load_spec(Path(args.spec))
    errors = validate(spec)
    for e in errors:
        print(f"  ✗ {e}")
    if errors:
        log(f"spec INVALID — {len(errors)} error(s)")
        return 1
    if spec.get("locales") is None:
        log("spec has no locales — single-language product")
        return 0
    loc = spec["locales"]
    log(f"spec OK — {', '.join(loc['supported'])} (default {loc['default']}, routing {loc.get('routing', 'prefix')})")
    return 0


# ─── static ───────────────────────────────────────────────────────────────────

def flatten(data: Any, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(data, dict):
        for k, v in data.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, (dict, list)):
                out.update(flatten(v, key))
            else:
                out[key] = v
    elif isinstance(data, list):
        for i, v in enumerate(data):
            out.update(flatten(v, f"{prefix}[{i}]"))
    return out


def catalog_files(project: Path, locale: str, pattern: str | None) -> list[Path]:
    patterns = [pattern] if pattern else list(CATALOG_CANDIDATES)
    for pat in patterns:
        files = sorted(project.glob(pat.replace("{locale}", locale)))
        files = [f for f in files if f.is_file()]
        if files:
            return files
    return []


def load_catalog(project: Path, files: list[Path]) -> tuple[dict[str, Any], list[str]]:
    """All files of one language as one flat dict; namespaced files (public/locales/en/common.json) prefix keys."""
    merged: dict[str, Any] = {}
    errors: list[str] = []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except ValueError as exc:
            errors.append(f"{f.relative_to(project)} is not valid JSON: {exc}")
            continue
        namespace = f.stem if len(files) > 1 else ""
        merged.update(flatten(data, namespace))
    return merged, errors


def placeholders(value: Any) -> set[str]:
    return set(PLACEHOLDER.findall(value)) if isinstance(value, str) else set()


def looks_translatable(value: str) -> bool:
    """Texts that should differ between languages: at least two words or one long word."""
    words = WORD.findall(re.sub(r"\{[^{}]*\}", " ", value))
    return len(words) >= 2 or any(len(w) >= 8 for w in words)


def check_catalogs(project: Path, loc: dict[str, Any], project_name: str) -> tuple[list[str], list[str], dict[str, int]]:
    errors: list[str] = []
    warnings: list[str] = []
    default = loc["default"]
    pattern = loc.get("messages")
    catalogs: dict[str, dict[str, Any]] = {}
    for lang in loc["supported"]:
        files = catalog_files(project, lang, pattern)
        if not files:
            where = pattern or "messages/{locale}.json (or locales/, src/i18n/, public/locales/{locale}/*.json)"
            errors.append(f"no message catalog for '{lang}' — expected {where.replace('{locale}', lang)}")
            continue
        catalogs[lang], errs = load_catalog(project, files)
        errors += errs
    stats = {lang: len(c) for lang, c in catalogs.items()}
    base = catalogs.get(default)
    if base is None:
        return errors, warnings, stats
    if not base:
        errors.append(f"catalog '{default}' is empty — every UI text belongs in it")
    brand = {project_name.strip().lower()} if project_name else set()
    same_ok = {str(s).lower() for s in loc.get("same_ok") or []} | brand
    for key, value in base.items():
        if isinstance(value, str) and not value.strip():
            errors.append(f"{default}: '{key}' is empty")
    for lang, cat in catalogs.items():
        if lang == default:
            continue
        missing = [k for k in base if k not in cat]
        extra = [k for k in cat if k not in base]
        for k in missing[:40]:
            errors.append(f"{lang}: missing translation '{k}' ({default}: \"{str(base[k])[:60]}\")")
        if len(missing) > 40:
            errors.append(f"{lang}: {len(missing) - 40} more missing translation(s)")
        for k in extra[:20]:
            warnings.append(f"{lang}: key '{k}' does not exist in '{default}' (stale or misspelt)")
        for key, value in cat.items():
            if key not in base:
                continue
            if isinstance(value, str) and not value.strip():
                errors.append(f"{lang}: '{key}' is empty")
                continue
            if placeholders(value) != placeholders(base[key]):
                errors.append(f"{lang}: '{key}' placeholders {sorted(placeholders(value))} differ from "
                              f"{default} {sorted(placeholders(base[key]))}")
            if (isinstance(value, str) and value == base[key] and value.strip().lower() not in same_ok
                    and looks_translatable(value)):
                errors.append(f"{lang}: '{key}' is not translated (same text as {default}: \"{value[:60]}\") — "
                              "translate it or list it in locales.same_ok")
            elif isinstance(value, str) and value == base[key] and value.strip() and value.strip().lower() not in same_ok:
                warnings.append(f"{lang}: '{key}' equals {default} (\"{value[:40]}\") — fine for names and codes")
    return errors, warnings, stats


def source_files(project: Path, ignore: list[str]) -> list[Path]:
    files: list[Path] = []
    for d in SOURCE_DIRS:
        root = project / d
        if not root.is_dir():
            continue
        for f in root.rglob("*"):
            if f.suffix not in SOURCE_EXT or not f.is_file() or SKIP_FILE.search(f.name):
                continue
            rel = f.relative_to(project).as_posix()
            if SKIP_PARTS & set(f.relative_to(project).parts[:-1]):
                continue
            if any(fnmatch.fnmatch(rel, pat) for pat in ignore):
                continue
            if f not in files:
                files.append(f)
    return files


def is_ui_text(text: str, same_ok: set[str]) -> bool:
    text = re.sub(r"&[a-z]+;|&#\d+;", " ", text).strip()
    if not text or text.lower() in same_ok:
        return False
    if re.fullmatch(r"[\W\d_]+", text):
        return False
    return bool(WORD.search(text))


def hardcoded_texts(project: Path, loc: dict[str, Any], project_name: str) -> list[str]:
    same_ok = {str(s).lower() for s in loc.get("same_ok") or []}
    if project_name:
        same_ok.add(project_name.strip().lower())
    found: list[str] = []
    for f in source_files(project, list(loc.get("ignore") or [])):
        try:
            content = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if "i18n-ignore-file" in content:
            continue
        lines = content.splitlines()
        rel = f.relative_to(project).as_posix()

        def line_of(pos: int) -> int:
            return content.count("\n", 0, pos) + 1

        hits: list[tuple[int, str]] = []
        for m in JSX_TEXT.finditer(content):
            text = " ".join(m.group(1).split())
            if is_ui_text(text, same_ok):
                hits.append((line_of(m.start(1) + len(m.group(1)) - len(m.group(1).lstrip())), text))
        for m in ATTR_TEXT.finditer(content):
            value = m.group(2) if m.group(2) is not None else m.group(3)
            if is_ui_text(value, same_ok):
                hits.append((line_of(m.start()), f'{m.group(1)}="{value}"'))
        for line_no, text in hits:
            context = " ".join(lines[max(0, line_no - 2):line_no])
            if "i18n-ignore" in context:
                continue
            found.append(f"{rel}:{line_no} hard-coded text \"{text[:70]}\" — move it into the catalog and use t()")
    return found


def cmd_static(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    spec = load_spec(spec_path(project, args.spec))
    errors = validate(spec)
    if errors:
        for e in errors:
            print(f"  ✗ {e}")
        log("fix spec.locales first (i18n-check.py validate)")
        return 1
    if spec.get("locales") is None:
        log("spec has no locales — not applicable")
        return 3
    loc = spec["locales"]
    name = str(spec.get("project_name") or "")
    cat_errors, warnings, stats = check_catalogs(project, loc, name)
    hard = hardcoded_texts(project, loc, name)
    for w in warnings[:30]:
        print(f"  ⚠ {w}")
    for e in cat_errors + hard:
        print(f"  ✗ {e}")
    summary = ", ".join(f"{lang}: {n} keys" for lang, n in stats.items()) or "no catalogs"
    problems = len(cat_errors) + len(hard)
    if problems:
        log(f"error: {len(cat_errors)} catalog problem(s), {len(hard)} hard-coded text(s) — {summary}")
        return 1
    log(f"catalogs complete ({summary}), no hard-coded UI text")
    return 0


# ─── live ─────────────────────────────────────────────────────────────────────

def load_tour_module():
    spec = importlib.util.spec_from_file_location("oc_ui_tour", HERE / "ui-tour.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def localized_path(loc: dict[str, Any], lang: str, path: str) -> str:
    """URL path of a spec page in one language."""
    if loc.get("routing", "prefix") == "cookie":
        return path
    mapped = (loc.get("paths") or {}).get(lang, {}).get(path, path)
    if lang == loc["default"] and not loc.get("prefix_default"):
        return mapped
    return f"/{lang}" + ("" if mapped == "/" else mapped)


def live_pages(spec: dict[str, Any], tour) -> list[str]:
    loc = spec["locales"]
    if loc.get("pages"):
        return [p for p in loc["pages"] if not tour.is_dynamic(p)]
    pages = tour.collect_pages(spec)
    public = tour.public_pages(spec, pages)
    with_login = bool(((spec.get("demo") or {}).get("accounts")))
    scope = (spec.get("blueprint") or {}).get("scope")
    result = []
    for p in pages:
        if tour.is_dynamic(p) or tour.LOGOUT.search(p) or re.match(r"^/(admin|wp-admin|wp-login\.php)", p):
            continue
        # A website is public (except its back office); an app's own screens need a login and are
        # localised by user setting — the public part (start, login, legal pages) is checked here.
        if scope == "website" or not with_login or p in public or tour.AUTH_PAGES.search(p) or p == "/":
            result.append(p)
    return result or ["/"]


SWITCH_ATTRS = ("hreflang", "lang", "data-locale", "data-lang")


class HeadParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lang: str | None = None
        self.alternates: dict[str, str] = {}
        self.anchors: list[dict[str, str]] = []
        self.buttons: list[dict[str, str]] = []
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang")
        elif tag == "link" and "alternate" in a.get("rel", "").lower().split() and a.get("hreflang"):
            self.alternates[a["hreflang"]] = a.get("href", "")
        elif tag == "a" and a.get("href"):
            self.anchors.append(a)
        elif tag in ("button", "option"):
            self.buttons.append(a)
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data


def fetch(url: str, cookie: str | None = None, timeout: int = 20) -> tuple[int, str, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "OneCommand-i18n-check", "Accept-Language": "*"})
    if cookie:
        req.add_header("Cookie", cookie)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.geturl(), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, url, exc.read().decode("utf-8", errors="replace") if exc.fp else ""
    except (urllib.error.URLError, OSError) as exc:
        return 0, url, str(exc)


def match_lang(tag: str | None, langs: list[str]) -> str | None:
    """The supported language a tag stands for: the full tag first (en-GB → en-GB), the bare language only
    as a fallback (en-GB → en when only 'en' is supported). 'en' never stands for 'en-GB'."""
    if not tag:
        return None
    t = tag.strip().lower()
    for lang in langs:
        if lang.lower() == t:
            return lang
    for lang in langs:
        if "-" not in lang and lang.lower() == t.split("-")[0]:
            return lang
    return None


def same_lang(a: str | None, b: str) -> bool:
    """True when tag a is language b (exact, or a regional variant of a bare b)."""
    return match_lang(a, [b]) == b


LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


def host_of(url: str) -> str:
    """host[:port] of a URL; the loopback names count as one host."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if host in LOCAL_HOSTS or host == "::1":
        host = "localhost"
    return f"{host}:{parsed.port}" if parsed.port else host


def path_of(href: str, base_url: str) -> str:
    parsed = urllib.parse.urlparse(urllib.parse.urljoin(base_url + "/", href))
    return (parsed.path.rstrip("/") or "/")


def check_page(loc: dict[str, Any], base_url: str, page: str, fetcher=fetch) -> tuple[list[str], dict[str, Any]]:
    """HTML checks of one spec page in every language. Returns findings and per-language facts."""
    findings: list[str] = []
    facts: dict[str, Any] = {}
    routing = loc.get("routing", "prefix")
    cookie_name = loc.get("cookie", "NEXT_LOCALE")
    langs = loc["supported"]
    expected = {lang: localized_path(loc, lang, page) for lang in langs}
    alternate_status: dict[str, int] = {}
    for lang in langs:
        url = base_url + expected[lang]
        status, final, body = fetcher(url, f"{cookie_name}={lang}" if routing == "cookie" else None)
        facts[lang] = {"url": url, "status": status}
        if status != 200:
            findings.append(f"{expected[lang]} ({lang}) answered HTTP {status or 'no response'}")
            continue
        parser = HeadParser()
        try:
            parser.feed(body)
        except Exception as exc:  # malformed HTML is a finding, not a crash
            findings.append(f"{expected[lang]} ({lang}): HTML could not be parsed ({exc})")
            continue
        facts[lang].update(lang_attr=parser.lang, title=parser.title.strip())
        if not same_lang(parser.lang, lang):
            findings.append(f"{expected[lang]} ({lang}): <html lang=\"{parser.lang or ''}\"> — expected '{lang}'")
        if routing == "prefix":
            if path_of(final, base_url) != path_of(url, base_url):
                findings.append(f"{expected[lang]} ({lang}) redirected to {path_of(final, base_url)}")
            missing = [l for l in langs if not any(match_lang(h, langs) == l for h in parser.alternates)]
            if missing:
                findings.append(f"{expected[lang]} ({lang}): no <link rel=\"alternate\" hreflang> for {', '.join(missing)}")
            if "x-default" not in parser.alternates:
                findings.append(f"{expected[lang]} ({lang}): no hreflang 'x-default'")
            for h, href in parser.alternates.items():
                if not re.match(r"^https?://", href):
                    findings.append(f"{expected[lang]} ({lang}): hreflang '{h}' href \"{href}\" is not an absolute URL")
                    continue
                host = host_of(href)
                if host != host_of(base_url):
                    findings.append(f"{expected[lang]} ({lang}): hreflang '{h}' points to host {host}, expected "
                                    f"{host_of(base_url)} — build hreflang from the site URL (SITE_URL), not a fixed domain")
                    continue
                target = match_lang(h, langs)
                if target and path_of(href, base_url) != path_of(expected[target], base_url):
                    findings.append(f"{expected[lang]} ({lang}): hreflang '{h}' points to {path_of(href, base_url)}, "
                                    f"expected {expected[target]}")
                if target and target not in alternate_status:
                    alternate_status[target] = fetcher(href, None)[0]
        # Language switch: a link to this page in every other language.
        for other in langs:
            if other == lang:
                continue
            switch = [a for a in parser.anchors
                      if any(match_lang(a.get(k), langs) == other for k in SWITCH_ATTRS)]
            if not switch and routing == "cookie":
                switch = [b for b in parser.buttons
                          if any(match_lang(b.get(k), langs) == other for k in SWITCH_ATTRS + ("value",))]
            if not switch:
                findings.append(f"{expected[lang]} ({lang}): no language switch to '{other}' "
                                f"(a link with hreflang=\"{other}\", lang or data-locale)")
                continue
            if routing == "prefix" and not any(path_of(a.get("href", ""), base_url) == path_of(expected[other], base_url) for a in switch):
                got = ", ".join(sorted({path_of(a['href'], base_url) for a in switch}))
                findings.append(f"{expected[lang]} ({lang}): language switch to '{other}' leads to {got}, "
                                f"expected the same page {expected[other]}")
    for target, status in alternate_status.items():
        if status != 200:
            findings.append(f"hreflang target {expected[target]} ({target}) answered HTTP {status or 'no response'}")
    titles = [facts[l].get("title") for l in langs if facts.get(l, {}).get("title")]
    if len(titles) == len(langs) and len(set(titles)) == 1 and looks_translatable(titles[0]):
        findings.append(f"{page}: <title> is the same in every language (\"{titles[0][:60]}\")")
    return findings, facts


SHOTS_JS = r"""
import fs from 'node:fs';
import path from 'node:path';
const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
let chromium;
try { ({ chromium } = await import('@playwright/test')); } catch { ({ chromium } = await import('playwright')); }
const browser = await chromium.launch();
const out = { shots: [], switches: [] };
// Same rule as match_lang() in i18n-check.py: full tag first, bare language as a fallback.
const matchLang = (tag, langs) => {
  if (!tag) return null;
  const t = tag.trim().toLowerCase();
  return langs.find((l) => l.toLowerCase() === t)
    || langs.find((l) => !l.includes('-') && l.toLowerCase() === t.split('-')[0]) || null;
};
const ATTRS = ['hreflang', 'lang', 'data-locale', 'data-lang'];
const SWITCH_SEL = ATTRS.map((a) => `a[${a}],button[${a}]`).join(',');
// Click the language switch on the first page and check that the page really changed language.
async function trySwitch(ctx, from, to) {
  const rec = { from, to, path: cfg.pages[0] };
  const page = await ctx.newPage();
  try {
    await page.goto(cfg.base_url + cfg.urls[from][cfg.pages[0]], { waitUntil: 'networkidle', timeout: cfg.nav_timeout_ms });
    const handles = await page.$$(SWITCH_SEL);
    let target = null;
    for (const h of handles) {
      const vals = await h.evaluate((el, attrs) => attrs.map((a) => el.getAttribute(a)), ATTRS);
      if (vals.some((v) => matchLang(v, cfg.langs) === to) && await h.isVisible()) { target = h; break; }
    }
    if (!target) {
      // A collapsed switch (menu) — open the first visible element named like a language menu.
      const menu = page.locator('[aria-haspopup], [data-language-menu], [aria-label*="anguage" i], [aria-label*="Sprache" i]').first();
      if (await menu.count() && await menu.isVisible()) {
        await menu.click();
        await page.waitForTimeout(300);
        for (const h of await page.$$(SWITCH_SEL)) {
          const vals = await h.evaluate((el, attrs) => attrs.map((a) => el.getAttribute(a)), ATTRS);
          if (vals.some((v) => matchLang(v, cfg.langs) === to) && await h.isVisible()) { target = h; break; }
        }
      }
    }
    if (!target) { rec.error = 'no visible language switch element'; return rec; }
    await Promise.all([
      page.waitForLoadState('networkidle', { timeout: cfg.nav_timeout_ms }).catch(() => {}),
      target.click(),
    ]);
    await page.waitForFunction((args) => {
      const l = (document.documentElement.lang || '').toLowerCase();
      return l && l !== args.before;
    }, { before: from.toLowerCase() }, { timeout: 5000 }).catch(() => {});
    await page.waitForLoadState('networkidle', { timeout: cfg.nav_timeout_ms }).catch(() => {});
    await page.waitForTimeout(300);
    rec.lang_after = await page.evaluate(() => document.documentElement.lang || '');
    rec.url_after = page.url();
    rec.ok = matchLang(rec.lang_after, cfg.langs) === to;
  } catch (e) { rec.error = String(e).slice(0, 300); }
  finally { await page.close(); }
  return rec;
}
try {
  for (const lang of cfg.langs) {
    for (const vp of [['desktop', cfg.desktop], ['mobile', cfg.mobile]]) {
      const ctx = await browser.newContext({ viewport: vp[1], locale: lang });
      if (cfg.cookie) await ctx.addCookies([{ name: cfg.cookie, value: lang, url: cfg.base_url }]);
      const page = await ctx.newPage();
      const targets = vp[0] === 'desktop' ? cfg.pages : cfg.pages.slice(0, 1);
      for (const [i, p] of targets.entries()) {
        const url = cfg.base_url + cfg.urls[lang][p];
        const slug = p.replace(/[^a-z0-9]+/gi, '-').replace(/^-|-$/g, '') || 'start';
        const file = `${lang}--${vp[0]}--${String(i + 1).padStart(2, '0')}-${slug}.png`;
        const rec = { lang, viewport: vp[0], path: p, url, screenshot: file };
        try {
          const resp = await page.goto(url, { waitUntil: 'networkidle', timeout: cfg.nav_timeout_ms });
          rec.status = resp ? resp.status() : 0;
          await page.waitForTimeout(300);
          rec.text = (await page.evaluate(() => document.body ? document.body.innerText : '')).slice(0, 20000);
          rec.overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
          await page.screenshot({ path: path.join(cfg.out_dir, file), fullPage: true });
        } catch (e) { rec.error = String(e).slice(0, 300); }
        out.shots.push(rec);
      }
      if (vp[0] === 'desktop') {
        for (const other of cfg.langs) if (other !== lang) out.switches.push(await trySwitch(ctx, lang, other));
      }
      await ctx.close();
    }
  }
} finally {
  await browser.close();
  fs.writeFileSync(path.join(cfg.out_dir, 'shots.json'), JSON.stringify(out, null, 2));
}
"""


def switch_findings(switches: list[dict[str, Any]]) -> list[str]:
    """The click test of the language switch: after a click the page must be in the chosen language."""
    findings = []
    for sw in switches:
        where = f"{sw.get('path', '/')} ({sw['from']} → {sw['to']})"
        if sw.get("error"):
            findings.append(f"language switch {where}: {sw['error']}")
        elif not sw.get("ok"):
            findings.append(f"language switch {where}: after the click <html lang=\"{sw.get('lang_after', '')}\"> "
                            f"at {sw.get('url_after', '?')} — the switch does not change the language")
    return findings


def word_set(text: str) -> set[str]:
    return {w.lower() for w in WORD.findall(text or "") if len(w) >= 4}


def untranslated(shots: list[dict[str, Any]], default: str) -> list[str]:
    """A page whose visible words are mostly the default language's words was not translated."""
    findings = []
    base = {s["path"]: word_set(s.get("text", "")) for s in shots if s["lang"] == default and s["viewport"] == "desktop"}
    for s in shots:
        if s["lang"] == default or s["viewport"] != "desktop" or not s.get("text"):
            continue
        words, ref = word_set(s["text"]), base.get(s["path"]) or set()
        if len(words) >= 15 and ref:
            share = len(words & ref) / len(words)
            if share > 0.6:
                findings.append(f"{s['url']} ({s['lang']}): {round(share * 100)} % of the visible words are the same as in "
                                f"'{default}' — page not translated")
    return findings


def write_review(out_dir: Path, spec: dict[str, Any], shots: list[dict[str, Any]], findings: list[str]) -> None:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"# Language review — {spec.get('project_name', 'app')}", "", f"{now}", "", REVIEW_CHECKS]
    if findings:
        lines += ["## Measured (fix the code and re-run `i18n-check.py live`; do not tick or delete)", "",
                  "- i18n-live — hreflang, html lang, language switch, untranslated pages"]
        lines += [f"  - ✗ {f}" for f in findings]
        lines.append("")
    lines += ["## Screenshots", ""]
    for s in shots:
        if s.get("screenshot") and not s.get("error"):
            lines.append(f"- [ ] {s['screenshot']} — {s['lang']} · {s['viewport']} · {s['path']}")
    lines += ["", "---", FOOTER]
    (out_dir / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def cmd_live(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    spec = load_spec(spec_path(project, args.spec))
    if spec.get("locales") is None:
        log("spec has no locales — not applicable")
        return 3
    errors = validate(spec)
    if errors:
        for e in errors:
            print(f"  ✗ {e}")
        return 1
    loc = spec["locales"]
    tour = load_tour_module()
    pages = live_pages(spec, tour)
    out_dir = Path(args.out).resolve() if args.out else project / ".onecommand" / "i18n"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in list(out_dir.glob("*.png")) + [out_dir / n for n in ("shots.json", "report.json", "review.md")]:
        old.unlink(missing_ok=True)

    server = None
    base_url = (args.base_url or "").rstrip("/")
    findings: list[str] = []
    shots: list[dict[str, Any]] = []
    switches: list[dict[str, Any]] = []
    try:
        if not base_url:
            if not (project / "package.json").exists():
                log("no package.json — not applicable")
                return 3
            port = tour.free_port(args.port)
            server = tour.Server(project, port, out_dir / "server.log", {})
            log(f"▶ production server on port {port}")
            problem = server.start(args.start_timeout)
            if problem:
                print(f"  ✗ {problem}")
                return 1
            base_url = server.base_url
        log(f"▶ {len(pages)} page(s) × {len(loc['supported'])} languages ({', '.join(loc['supported'])})")
        for page in pages:
            page_findings, _ = check_page(loc, base_url, page)
            findings += page_findings
        cookie_note = (" — with cookie routing the language switch can only be verified by clicking it"
                       if loc.get("routing") == "cookie" else "")
        if args.no_screenshots:
            log("screenshots and the language-switch click test skipped (--no-screenshots)" + cookie_note)
        elif not tour.has_playwright(project) or not shutil.which("node"):
            findings.append("no screenshots per language and no language-switch click test — Playwright or node "
                            "missing in the project" + cookie_note)
        else:
            cfg = {"base_url": base_url, "out_dir": str(out_dir), "langs": loc["supported"], "pages": pages,
                   "urls": {lang: {p: localized_path(loc, lang, p) for p in pages} for lang in loc["supported"]},
                   "cookie": loc.get("cookie", "NEXT_LOCALE") if loc.get("routing") == "cookie" else None,
                   "desktop": DESKTOP, "mobile": MOBILE, "nav_timeout_ms": args.nav_timeout * 1000}
            (out_dir / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            script = out_dir / "shots.mjs"
            script.write_text(SHOTS_JS, encoding="utf-8")
            try:
                proc = subprocess.run(["node", str(script), str(out_dir / "config.json")], cwd=project,
                                      capture_output=True, text=True, timeout=args.timeout)
            except subprocess.TimeoutExpired:
                print(f"  ✗ screenshots timed out after {args.timeout}s")
                return 1
            if proc.returncode != 0 or not (out_dir / "shots.json").exists():
                print(f"  ✗ screenshot run crashed (exit {proc.returncode}): {(proc.stderr or proc.stdout).strip()[-1200:]}")
                return 1
            shot_data = json.loads((out_dir / "shots.json").read_text(encoding="utf-8"))
            shots = shot_data.get("shots", [])
            switches = shot_data.get("switches", [])
            findings += switch_findings(switches)
            for s in shots:
                if s.get("error"):
                    findings.append(f"{s['url']} ({s['lang']}, {s['viewport']}): {s['error']}")
                elif s.get("overflow") and s["viewport"] == "mobile":
                    findings.append(f"{s['url']} ({s['lang']}, mobile): horizontal scrolling — longer texts break the layout")
            findings += untranslated(shots, loc["default"])
    finally:
        if server:
            server.stop()

    report = {"version": 1, "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "base_url": base_url, "languages": loc["supported"], "pages": pages, "passed": not findings,
              "findings": findings, "switches": switches,
              "screenshots": [{k: v for k, v in s.items() if k != "text"} for s in shots]}
    (out_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_review(out_dir, spec, shots, findings)
    for f in findings:
        print(f"  ✗ {f}")
    if findings:
        log(f"error: {len(findings)} problem(s) — {out_dir / 'review.md'}")
        return 1
    log(f"{len(shots)} screenshot(s), html lang, hreflang and language switch in order — now review them: "
        f"{out_dir / 'review.md'}")
    return 0


# ─── review-status ────────────────────────────────────────────────────────────

def cmd_review_status(args: argparse.Namespace) -> int:
    project = Path(args.project_dir).resolve()
    if args.spec:
        spec = load_spec(spec_path(project, args.spec))
        if spec.get("locales") is None:
            log("spec has no locales — not applicable")
            return 3
    review = (Path(args.out).resolve() if args.out else project / ".onecommand" / "i18n") / "review.md"
    if not review.exists():
        log(f"{review} not found — run i18n-check.py live first")
        return 1
    text = review.read_text(encoding="utf-8")
    unchecked = re.findall(r"^- \[ \] (\S+)", text, re.M)
    unchecked += re.findall(r"^- \[[xX]\] (\S+)(?:(?!→).)*$", text, re.M)
    open_findings = re.findall(r"^\s+- ✗ (.+)$", text, re.M)
    total = len(re.findall(r"^- \[[ xX]\] ", text, re.M))
    for f in open_findings:
        print(f"  ✗ open finding: {f}")
    if unchecked:
        print(f"  ○ not reviewed yet: {', '.join(unchecked[:10])}{' …' if len(unchecked) > 10 else ''}")
    if unchecked or open_findings:
        log(f"review incomplete — {total - len(unchecked)}/{total} screenshots reviewed, {len(open_findings)} open finding(s)")
        return 1
    log(f"review complete — {total} screenshots reviewed, no open findings")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate", help="check spec.locales")
    p.add_argument("--spec", default=".onecommand-spec.json")
    p.set_defaults(func=cmd_validate)
    p = sub.add_parser("static", help="catalogs complete, no hard-coded UI text")
    p.add_argument("--project-dir", default=".")
    p.add_argument("--spec", default=".onecommand-spec.json")
    p.set_defaults(func=cmd_static)
    p = sub.add_parser("live", help="html lang, hreflang, language switch and screenshots per language")
    p.add_argument("--project-dir", default=".")
    p.add_argument("--spec", default=".onecommand-spec.json")
    p.add_argument("--out", help="output directory (default <project>/.onecommand/i18n)")
    p.add_argument("--base-url", help="use an already running app instead of starting `npm run start`")
    p.add_argument("--port", type=int, default=3230)
    p.add_argument("--start-timeout", type=int, default=120)
    p.add_argument("--nav-timeout", type=int, default=30)
    p.add_argument("--timeout", type=int, default=900, help="seconds for the screenshot run")
    p.add_argument("--no-screenshots", action="store_true")
    p.set_defaults(func=cmd_live)
    p = sub.add_parser("review-status", help="is every language screenshot reviewed?")
    p.add_argument("--project-dir", default=".")
    p.add_argument("--spec", help="exit 3 when this spec has no locales")
    p.add_argument("--out")
    p.set_defaults(func=cmd_review_status)
    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
