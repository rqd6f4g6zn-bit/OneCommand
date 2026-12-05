"""hooks/i18n-check.py — spec.locales: catalogs, hard-coded text, html lang, hreflang, language switch."""

from __future__ import annotations

import http.server
import json
import threading
from pathlib import Path

import pytest

from conftest import py, write_json

LOCALES = {"default": "de", "supported": ["de", "en"], "routing": "prefix",
           "paths": {"en": {"/leistungen": "/services"}}}


def spec(tmp_path: Path, **extra) -> Path:
    data = {"project_name": "Atelier Nord", "app_type": "web-app", "features": ["pages-core", "i18n"],
            "pages": ["/", "/leistungen", "/admin"], "blueprint": {"scope": "website"}, "locales": LOCALES, **extra}
    return write_json(tmp_path / ".onecommand-spec.json", data)


def i18n(*args: str):
    return py("i18n-check.py", *args)


# ─── validate ─────────────────────────────────────────────────────────────────

def test_validate_accepts_a_complete_locales_section(tmp_path):
    r = i18n("validate", "--spec", str(spec(tmp_path)))
    assert r.returncode == 0 and "de, en (default de, routing prefix)" in r.stdout


@pytest.mark.parametrize("locales,needle", [
    ({"default": "de", "supported": ["de"]}, "at least two language codes"),
    ({"default": "fr", "supported": ["de", "en"]}, "must contain the default 'fr'"),
    ({"default": "de", "supported": ["de", "en"], "routing": "subdomain"}, "locales.routing"),
    ({"default": "de", "supported": ["de", "en"], "routing": "cookie", "paths": {"en": {"/a": "/b"}}}, "need routing 'prefix'"),
    ({"default": "de", "supported": ["de", "en"], "messages": "messages/de.json"}, "containing {locale}"),
])
def test_validate_names_the_problem(tmp_path, locales, needle):
    r = i18n("validate", "--spec", str(spec(tmp_path, locales=locales)))
    assert r.returncode == 1 and needle in r.stdout, r.stdout


def test_i18n_feature_without_locales_fails_validation(tmp_path):
    path = write_json(tmp_path / "s.json", {"features": ["i18n"], "pages": ["/"]})
    r = i18n("validate", "--spec", str(path))
    assert r.returncode == 1 and "without spec.locales" in r.stdout
    write_json(path, {"features": ["pages-core"], "pages": ["/"]})
    assert i18n("validate", "--spec", str(path)).returncode == 0


# ─── static ───────────────────────────────────────────────────────────────────

def project(tmp_path: Path, de: dict, en: dict, files: dict[str, str] | None = None) -> Path:
    spec(tmp_path)
    write_json(tmp_path / "messages" / "de.json", de)
    write_json(tmp_path / "messages" / "en.json", en)
    for rel, body in (files or {}).items():
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body, encoding="utf-8")
    return tmp_path


DE = {"nav": {"home": "Startseite", "services": "Leistungen"}, "hero": {"title": "Möbel nach Maß aus Hamburg",
      "greeting": "Hallo {name}, schön dass Sie da sind"}, "brand": "Atelier Nord"}
EN = {"nav": {"home": "Home", "services": "Services"}, "hero": {"title": "Made-to-measure furniture from Hamburg",
      "greeting": "Hello {name}, nice to see you"}, "brand": "Atelier Nord"}
CLEAN_PAGE = """export default function Page() {
  const t = useTranslations();
  const items: Array<string> = [];
  if (items.length > 0 && items.length < 3) return null;
  return (
    <main>
      <h1>{t("hero.title")}</h1>
      <p className="lead">{t("hero.greeting", { name })}</p>
      <span>Atelier Nord</span>
      <span>·</span>
      <input placeholder={t("nav.home")} />
    </main>
  );
}
"""


def test_complete_catalogs_and_clean_components_pass(tmp_path):
    p = project(tmp_path, DE, EN, {"src/app/page.tsx": CLEAN_PAGE})
    r = i18n("static", "--project-dir", str(p))
    assert r.returncode == 0, r.stdout
    assert "de: 5 keys, en: 5 keys" in r.stdout


def test_missing_empty_untranslated_and_placeholder_problems_are_found(tmp_path):
    en = json.loads(json.dumps(EN))
    del en["nav"]["services"]
    en["nav"]["home"] = ""
    en["hero"]["title"] = DE["hero"]["title"]
    en["hero"]["greeting"] = "Hello {user}, nice to see you"
    p = project(tmp_path, DE, en)
    r = i18n("static", "--project-dir", str(p))
    assert r.returncode == 1
    for needle in ("en: missing translation 'nav.services'", "en: 'nav.home' is empty",
                   "en: 'hero.title' is not translated", "placeholders ['user'] differ from de ['name']"):
        assert needle in r.stdout, needle
    assert "brand" not in r.stdout                          # the brand name may stay the same


def test_hard_coded_ui_text_is_reported_with_file_and_line(tmp_path):
    page = CLEAN_PAGE.replace("<span>·</span>", "<button>Jetzt anfragen</button>\n      <img alt=\"Werkstatt von innen\" src=\"/w.jpg\" />")
    ignored = "// i18n-ignore\nexport const Legal = () => <p>Amtsgericht Hamburg HRB 12345</p>;\n"
    p = project(tmp_path, DE, EN, {"src/app/page.tsx": page, "src/components/Legal.tsx": ignored,
                                   "src/app/page.test.tsx": "it('x', () => <b>Testtext hier</b>);"})
    r = i18n("static", "--project-dir", str(p))
    assert r.returncode == 1
    assert "src/app/page.tsx:10 hard-coded text \"Jetzt anfragen\"" in r.stdout, r.stdout
    assert 'alt="Werkstatt von innen"' in r.stdout
    assert "Amtsgericht" not in r.stdout and "Testtext" not in r.stdout and "Atelier Nord\"" not in r.stdout


def test_missing_catalog_and_spec_without_locales(tmp_path):
    spec(tmp_path)
    write_json(tmp_path / "messages" / "de.json", DE)
    r = i18n("static", "--project-dir", str(tmp_path))
    assert r.returncode == 1 and "no message catalog for 'en'" in r.stdout
    write_json(tmp_path / ".onecommand-spec.json", {"pages": ["/"]})
    assert i18n("static", "--project-dir", str(tmp_path)).returncode == 3


def test_namespaced_catalogs_are_compared_per_file(tmp_path):
    spec(tmp_path, locales={**LOCALES, "messages": "public/locales/{locale}/*.json"})
    write_json(tmp_path / "public/locales/de/common.json", {"save": "Speichern"})
    write_json(tmp_path / "public/locales/de/shop.json", {"cart": "Warenkorb ansehen"})
    write_json(tmp_path / "public/locales/en/common.json", {"save": "Save"})
    write_json(tmp_path / "public/locales/en/shop.json", {})
    r = i18n("static", "--project-dir", str(tmp_path))
    assert r.returncode == 1 and "en: missing translation 'shop.cart'" in r.stdout


# ─── live ─────────────────────────────────────────────────────────────────────

def page_html(lang: str, path_de: str, path_en: str, base: str, *, hreflang=True, switch_to=None, html_lang=None,
              title="") -> str:
    alt = (f'<link rel="alternate" hreflang="de" href="{base}{path_de}">'
           f'<link rel="alternate" hreflang="en" href="{base}{path_en}">'
           f'<link rel="alternate" hreflang="x-default" href="{base}{path_de}">') if hreflang else ""
    other, target = ("en", switch_to or path_en) if lang == "de" else ("de", switch_to or path_de)
    return (f'<!doctype html><html lang="{html_lang or lang}"><head><title>{title or lang + " " + path_de}</title>{alt}</head>'
            f'<body><nav><a href="{target}" hreflang="{other}">{other.upper()}</a></nav></body></html>')


def serve(routes: dict[str, str]):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = routes.get(self.path.rstrip("/") or "/")
            self.send_response(200 if body is not None else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write((body or "not found").encode())

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def site(base: str, **broken) -> dict[str, str]:
    routes = {
        "/": page_html("de", "/", "/en", base),
        "/en": page_html("en", "/", "/en", base),
        "/leistungen": page_html("de", "/leistungen", "/en/services", base),
        "/en/services": page_html("en", "/leistungen", "/en/services", base),
    }
    if broken.get("lang"):
        routes["/en/services"] = page_html("en", "/leistungen", "/en/services", base, html_lang="de")
    if broken.get("switch"):
        routes["/leistungen"] = page_html("de", "/leistungen", "/en/services", base, switch_to="/en")
    if broken.get("hreflang"):
        routes["/en"] = page_html("en", "/", "/en", base, hreflang=False)
    return routes


def test_live_passes_a_correct_bilingual_site_and_skips_the_back_office(tmp_path):
    spec(tmp_path)
    routes: dict[str, str] = {}
    server, base = serve(routes)
    try:
        routes.update(site(base))
        r = i18n("live", "--project-dir", str(tmp_path), "--base-url", base, "--no-screenshots")
        assert r.returncode == 0, r.stdout
        report = json.loads((tmp_path / ".onecommand/i18n/report.json").read_text())
        assert report["pages"] == ["/", "/leistungen"] and report["passed"]
    finally:
        server.shutdown()


def test_live_finds_wrong_lang_missing_hreflang_and_a_switch_to_the_start_page(tmp_path):
    spec(tmp_path)
    routes: dict[str, str] = {}
    server, base = serve(routes)
    try:
        routes.update(site(base, lang=True, switch=True, hreflang=True))
        r = i18n("live", "--project-dir", str(tmp_path), "--base-url", base, "--no-screenshots")
        assert r.returncode == 1
        for needle in ('/en/services (en): <html lang="de"> — expected \'en\'',
                       "/en (en): no <link rel=\"alternate\" hreflang> for de, en",
                       "/en (en): no hreflang 'x-default'",
                       "/leistungen (de): language switch to 'en' leads to /en, expected the same page /en/services"):
            assert needle in r.stdout, (needle, r.stdout)
        review = (tmp_path / ".onecommand/i18n/review.md").read_text()
        assert "  - ✗ " in review
        assert i18n("review-status", "--project-dir", str(tmp_path)).returncode == 1
    finally:
        server.shutdown()


def test_live_reports_a_missing_translated_page(tmp_path):
    spec(tmp_path)
    routes: dict[str, str] = {}
    server, base = serve(routes)
    try:
        routes.update(site(base))
        del routes["/en/services"]
        r = i18n("live", "--project-dir", str(tmp_path), "--base-url", base, "--no-screenshots")
        assert r.returncode == 1 and "/en/services (en) answered HTTP 404" in r.stdout
    finally:
        server.shutdown()


def test_review_status_needs_every_screenshot_ticked_with_a_note(tmp_path):
    out = tmp_path / ".onecommand" / "i18n"
    out.mkdir(parents=True)
    (out / "review.md").write_text("## Screenshots\n\n- [x] en--desktop--start.png — en · desktop · /\n"
                                   "- [ ] de--desktop--start.png — de · desktop · /\n")
    assert i18n("review-status", "--project-dir", str(tmp_path)).returncode == 1
    (out / "review.md").write_text("## Screenshots\n\n- [x] en--desktop--start.png → ok: all English\n"
                                   "- [x] de--desktop--start.png → ok: alles Deutsch\n")
    assert i18n("review-status", "--project-dir", str(tmp_path)).returncode == 0
    write_json(tmp_path / ".onecommand-spec.json", {"pages": ["/"]})
    assert i18n("review-status", "--project-dir", str(tmp_path), "--spec", ".onecommand-spec.json").returncode == 3


def test_untranslated_page_is_detected_from_visible_words():
    import importlib.util
    from conftest import HOOKS
    s = importlib.util.spec_from_file_location("i18n", HOOKS / "i18n-check.py")
    mod = importlib.util.module_from_spec(s)
    s.loader.exec_module(mod)
    german = "Wir fertigen Möbel nach Maß in unserer Werkstatt Hamburg Eiche Nussbaum Esche Tische Regale Schränke Betten Küchen Beratung Termin Anfrage"
    shots = [{"lang": "de", "viewport": "desktop", "path": "/", "url": "/", "text": german},
             {"lang": "en", "viewport": "desktop", "path": "/", "url": "/en", "text": german + " Home"}]
    assert "page not translated" in mod.untranslated(shots, "de")[0]
    shots[1]["text"] = "We build made-to-measure furniture in our Hamburg workshop oak walnut ash tables shelves wardrobes beds kitchens advice appointment request"
    assert mod.untranslated(shots, "de") == []


# ─── Codex review: quoting, locale tags, hosts, switch click, file names ────────

def load_mod():
    import importlib.util
    from conftest import HOOKS
    s = importlib.util.spec_from_file_location("i18n", HOOKS / "i18n-check.py")
    mod = importlib.util.module_from_spec(s)
    s.loader.exec_module(mod)
    return mod


def test_single_quoted_attributes_are_hard_coded_text_too(tmp_path):
    page = CLEAN_PAGE.replace("<span>·</span>", "<input placeholder='Ihr Name' />\n      <img alt=\"Don't panic\" />")
    p = project(tmp_path, DE, EN, {"src/app/page.tsx": page})
    r = i18n("static", "--project-dir", str(p))
    assert r.returncode == 1
    assert 'placeholder="Ihr Name"' in r.stdout and 'alt="Don\'t panic"' in r.stdout, r.stdout


def test_static_fails_for_the_i18n_feature_without_locales(tmp_path):
    write_json(tmp_path / ".onecommand-spec.json", {"features": ["i18n"], "pages": ["/"]})
    r = i18n("static", "--project-dir", str(tmp_path))
    assert r.returncode == 1 and "without spec.locales" in r.stdout


def test_full_locale_tags_are_compared_before_the_language():
    mod = load_mod()
    assert mod.match_lang("en-GB", ["de", "en-GB", "en"]) == "en-GB"
    assert mod.match_lang("en-gb", ["de", "en"]) == "en"            # regional variant of a bare language
    assert mod.match_lang("en", ["de", "en-GB"]) is None             # 'en' is not British English
    assert mod.match_lang("en-US", ["de", "en-GB"]) is None
    assert not mod.same_lang("en-US", "en-GB") and mod.same_lang("de-DE", "de")


def test_hreflang_on_another_host_is_reported(tmp_path):
    spec(tmp_path)
    routes: dict[str, str] = {}
    server, base = serve(routes)
    try:
        routes.update(site(base))
        routes["/"] = page_html("de", "/", "/en", "https://www.example.com")
        r = i18n("live", "--project-dir", str(tmp_path), "--base-url", base, "--no-screenshots")
        assert r.returncode == 1
        assert "/ (de): hreflang 'en' points to host www.example.com" in r.stdout, r.stdout
    finally:
        server.shutdown()


def cookie_site(working_switch: bool):
    """A cookie-routed site: same URL for every language, the switch is a button that sets the cookie."""
    texts = {"de": ("Möbel nach Maß", "Startseite"), "en": ("Made-to-measure furniture", "Home")}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            lang = "en" if "NEXT_LOCALE=en" in (self.headers.get("Cookie") or "") else "de"
            other = "de" if lang == "en" else "en"
            action = f"document.cookie='NEXT_LOCALE={other};path=/';location.reload()" if working_switch else ""
            body = (f'<!doctype html><html lang="{lang}"><head><title>{texts[lang][1]}</title></head><body>'
                    f'<button data-locale="{other}" onclick="{action}">{other.upper()}</button>'
                    f'<h1>{texts[lang][0]}</h1></body></html>')
            self.send_response(200 if self.path in ("/", "/leistungen", "/team-preise", "/team/preise") else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def playwright_modules() -> Path | None:
    import os
    import shutil
    from conftest import HOOKS
    if shutil.which("node") is None:
        return None
    for candidate in (os.environ.get("OC_PLAYWRIGHT_PROJECT"), str(HOOKS.parent), "/opt/node-tools"):
        if candidate and any((Path(candidate) / "node_modules" / m / "package.json").exists()
                             for m in ("@playwright/test", "playwright")):
            return Path(candidate) / "node_modules"
    return None


@pytest.mark.parametrize("working", [True, False])
def test_language_switch_is_clicked_and_must_change_the_language(tmp_path, working):
    modules = playwright_modules()
    if modules is None:
        pytest.skip("Playwright (OC_PLAYWRIGHT_PROJECT) not available")
    spec(tmp_path, locales={"default": "de", "supported": ["de", "en"], "routing": "cookie"},
         pages=["/", "/team-preise", "/team/preise"])
    (tmp_path / "node_modules").symlink_to(modules)
    server, base = cookie_site(working)
    try:
        r = i18n("live", "--project-dir", str(tmp_path), "--base-url", base)
        report = json.loads((tmp_path / ".onecommand/i18n/report.json").read_text())
        switches = {(s["from"], s["to"]): s for s in report["switches"]}
        assert set(switches) == {("de", "en"), ("en", "de")}
        if working:
            assert r.returncode == 0, r.stdout
            assert all(s["ok"] for s in switches.values())
        else:
            assert r.returncode == 1
            assert "language switch / (de → en): after the click <html lang=\"de\">" in r.stdout, r.stdout
        names = [s["screenshot"] for s in report["screenshots"]]
        assert len(names) == len(set(names))                         # no two pages share a file name
        assert "de--desktop--02-team-preise.png" in names and "de--desktop--03-team-preise.png" in names
    finally:
        server.shutdown()


def test_cookie_routing_without_playwright_says_the_switch_is_unverified(tmp_path):
    spec(tmp_path, locales={"default": "de", "supported": ["de", "en"], "routing": "cookie"})
    server, base = cookie_site(True)
    try:
        r = i18n("live", "--project-dir", str(tmp_path), "--base-url", base)
        assert r.returncode == 1
        assert "no language-switch click test" in r.stdout and "cookie routing" in r.stdout, r.stdout
    finally:
        server.shutdown()
