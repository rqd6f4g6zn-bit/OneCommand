"""hooks/wp-gate.py — WordPress sites: static WordPress rules, the real site on PHP + SQLite, gate verdict."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from conftest import py, write_json

needs_php = pytest.mark.skipif(shutil.which("php") is None, reason="php not installed")

SPEC = {"project_name": "Kaffeehaus", "app_type": "web-app", "build_targets": ["web"], "ui_language": "de",
        "pages": ["/", "/ueber-uns/"],
        "demo": {"login_path": "/wp-login.php", "accounts": [
            {"role": "admin", "wp_role": "administrator", "login": "inhaber", "email": "inhaber@kaffeehaus.test", "password": "Demo1234!"},
            {"role": "editor", "wp_role": "editor", "login": "redaktion", "email": "redaktion@kaffeehaus.test", "password": "Demo1234!"}]},
        "wordpress": {"version": "6.8", "theme": "kaffeehaus", "plugins": ["kaffeehaus-core"], "seed": "wordpress/seed.php"}}

THEME_JSON = {"version": 3, "settings": {
    "layout": {"contentSize": "720px", "wideSize": "1200px"},
    "color": {"palette": [{"slug": "roest", "name": "Röstbraun", "color": "#4a2c1d"},
                          {"slug": "creme", "name": "Creme", "color": "#f6efe4"},
                          {"slug": "akzent", "name": "Akzent", "color": "#c8692f"}]},
    "typography": {"fontFamilies": [{"slug": "brand", "name": "Brand", "fontFamily": "Brand, sans-serif",
                                     "fontFace": [{"fontFamily": "Brand", "src": ["file:./assets/fonts/brand.woff2"]}]}]}}}

PLUGIN = """<?php
/**
 * Plugin Name: Kaffeehaus Core
 */
defined( 'ABSPATH' ) || exit;
add_action( 'init', function () {
\tregister_post_type( 'kh_bohne', array( 'label' => 'Bohnen', 'public' => true, 'show_in_rest' => true,
\t\t'rewrite' => array( 'slug' => 'bohnen', 'with_front' => false ) ) );
} );
"""

SEED = """<?php
defined( 'ABSPATH' ) || exit;
foreach ( array( 'startseite' => 'Startseite', 'ueber-uns' => 'Über uns' ) as $slug => $title ) {
\tif ( ! get_page_by_path( $slug ) ) {
\t\twp_insert_post( array( 'post_type' => 'page', 'post_status' => 'publish', 'post_title' => $title, 'post_name' => $slug,
\t\t\t'post_content' => '<!-- wp:paragraph --><p>Willkommen im Kaffeehaus.</p><!-- /wp:paragraph -->' ) );
\t}
}
update_option( 'show_on_front', 'page' );
update_option( 'page_on_front', get_page_by_path( 'startseite' )->ID );
// The plugin's post type exists here: the seed runs after theme and plugins are active.
if ( ! post_type_exists( 'kh_bohne' ) ) { throw new Exception( 'post type kh_bohne not registered during the seed' ); }
if ( ! get_page_by_path( 'arabica', OBJECT, 'kh_bohne' ) ) {
\twp_insert_post( array( 'post_type' => 'kh_bohne', 'post_status' => 'publish', 'post_title' => 'Arabica', 'post_name' => 'arabica' ) );
}
// A structure with a front: categories become /journal/category/… only after a flush in a fresh request.
global $wp_rewrite;
$wp_rewrite->set_permalink_structure( '/journal/%postname%/' );
$cat = wp_insert_term( 'Röstung', 'category', array( 'slug' => 'roestung' ) );
$cat_id = is_wp_error( $cat ) ? (int) get_term_by( 'slug', 'roestung', 'category' )->term_id : (int) $cat['term_id'];
if ( ! get_page_by_path( 'erste-roestung', OBJECT, 'post' ) ) {
\twp_insert_post( array( 'post_status' => 'publish', 'post_title' => 'Erste Röstung', 'post_name' => 'erste-roestung', 'post_category' => array( $cat_id ) ) );
}
echo getenv( 'ONECOMMAND_E2E' ) === '1' ? '' : 'no test mode';
"""


def make_site(root: Path, spec: dict | None = None) -> Path:
    theme = root / "wordpress" / "themes" / "kaffeehaus"
    for d in ("templates", "parts", "patterns", "assets/fonts"):
        (theme / d).mkdir(parents=True, exist_ok=True)
    (theme / "style.css").write_text("/*\nTheme Name: Kaffeehaus\nText Domain: kaffeehaus\nVersion: 1.0.0\nRequires at least: 6.6\n*/\n")
    write_json(theme / "theme.json", THEME_JSON)
    (theme / "assets" / "fonts" / "brand.woff2").write_bytes(b"wOF2")
    block = '<!-- wp:template-part {"slug":"header"} /--><!-- wp:post-content /--><!-- wp:template-part {"slug":"footer"} /-->'
    (theme / "templates" / "index.html").write_text(block)
    (theme / "parts" / "header.html").write_text('<!-- wp:site-title /-->')
    (theme / "parts" / "footer.html").write_text('<!-- wp:paragraph --><p>Impressum · Datenschutz</p><!-- /wp:paragraph -->')
    (theme / "patterns" / "hero.php").write_text("<?php\n/**\n * Title: Hero\n * Slug: kaffeehaus/hero\n */\n?>\n"
                                                 "<!-- wp:heading --><h2><?php echo esc_html__( 'Frisch geröstet', 'kaffeehaus' ); ?></h2><!-- /wp:heading -->\n")
    plugin = root / "wordpress" / "plugins" / "kaffeehaus-core"
    plugin.mkdir(parents=True, exist_ok=True)
    (plugin / "kaffeehaus-core.php").write_text(PLUGIN)
    (root / "wordpress" / "seed.php").write_text(SEED)
    write_json(root / ".onecommand-spec.json", spec or SPEC)
    return root


@needs_php
def test_clean_theme_and_plugin_pass_the_static_rules(tmp_path):
    r = py("wp-gate.py", "static", "--project-dir", str(make_site(tmp_path)))
    assert r.returncode == 0, r.stdout


@needs_php
def test_static_rules_catch_what_breaks_wordpress_sites(tmp_path):
    root = make_site(tmp_path)
    theme = root / "wordpress" / "themes" / "kaffeehaus"
    data = json.loads((theme / "theme.json").read_text())
    data["settings"]["typography"]["fontFamilies"] = []
    write_json(theme / "theme.json", data)
    (theme / "parts" / "footer.html").write_text('<link href="https://fonts.googleapis.com/css2?family=Inter" rel="stylesheet">')
    bad = root / "wordpress" / "plugins" / "kaffeehaus-core" / "includes"
    bad.mkdir()
    (bad / "form.php").write_text("<?php\n$name = $_POST['name'];\necho $name;\n"
                                  "$wpdb->query( \"DELETE FROM wp_posts WHERE ID = $id\" );\neval( $code );\n")
    (bad / "broken.php").write_text("<?php\ndefined( 'ABSPATH' ) || exit;\nfunction ( {\n")
    spec = json.loads((root / ".onecommand-spec.json").read_text())
    spec["wordpress"]["third_party_plugins"] = ["elementor"]
    write_json(root / ".onecommand-spec.json", spec)
    r = py("wp-gate.py", "static", "--project-dir", str(root))
    assert r.returncode == 1
    for needle in ("no self-hosted font", "fonts.googleapis.com", "no direct-access guard", "output without escaping",
                   "without a nonce check", "without sanitizing", "$wpdb->prepare", "dangerous call", "broken.php",
                   "page builder plugins ['elementor']"):
        assert needle in r.stdout, needle


def test_not_applicable_without_wordpress_section(tmp_path):
    write_json(tmp_path / ".onecommand-spec.json", {"project_name": "x"})
    assert py("wp-gate.py", "static", "--project-dir", str(tmp_path)).returncode == 3
    assert py("wp-gate.py", "gate", "--project-dir", str(tmp_path)).returncode == 3


def test_quality_gate_hands_wordpress_specs_over(tmp_path):
    make_site(tmp_path)
    import subprocess
    from conftest import HOOKS
    out = subprocess.run(["bash", str(HOOKS / "quality-gate.sh"), "--stage", "static", "--project-dir", str(tmp_path)],
                         capture_output=True, text=True, timeout=300)
    assert "[wp-gate]" in out.stdout, out.stdout + out.stderr
    result = json.loads((tmp_path / ".onecommand" / "gate" / "result.json").read_text())
    assert result["package_manager"] == "wordpress" and result["stage"] == "static"


@needs_php
@pytest.mark.skipif(os.environ.get("ONECOMMAND_E2E_TESTS") != "1", reason="fetches WordPress core (network)")
def test_real_wordpress_site_starts_with_theme_plugin_users_and_seed(tmp_path):
    import subprocess
    import time
    import urllib.request
    from conftest import HOOKS
    root = make_site(tmp_path)
    proc = subprocess.Popen(["python3", str(HOOKS / "wp-gate.py"), "serve", "--project-dir", str(root), "--port", "8897", "--fresh"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        line = ""
        deadline = time.monotonic() + 900
        while time.monotonic() < deadline and "✅" not in line:
            line = proc.stdout.readline()
            assert line or proc.poll() is None, "serve exited"
        assert "✅" in line, line
        html = urllib.request.urlopen("http://127.0.0.1:8897/", timeout=30).read().decode()
        assert "Willkommen im Kaffeehaus" in html and "kaffeehaus" in html
        assert urllib.request.urlopen("http://127.0.0.1:8897/ueber-uns/", timeout=30).status == 200
        assert urllib.request.urlopen("http://127.0.0.1:8897/wp-login.php", timeout=30).status == 200
        assert urllib.request.urlopen("http://127.0.0.1:8897/bohnen/arabica/", timeout=30).status == 200
        assert urllib.request.urlopen("http://127.0.0.1:8897/journal/erste-roestung/", timeout=30).status == 200
        assert urllib.request.urlopen("http://127.0.0.1:8897/journal/category/roestung/", timeout=30).status == 200
    finally:
        import signal
        os.killpg(proc.pid, signal.SIGINT)
        proc.wait(timeout=30)


def load_gate():
    import importlib.util
    from conftest import HOOKS
    spec = importlib.util.spec_from_file_location("wpgate", HOOKS / "wp-gate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_demo_administrator_installs_the_site_even_when_listed_later():
    gate = load_gate()
    spec = {"demo": {"accounts": [
        {"role": "editor", "wp_role": "editor", "email": "redaktion@luna.test"},
        {"role": "admin", "wp_role": "administrator", "login": "admin", "email": "admin@luna.test", "password": "Demo1234!"}]}}
    users = gate.demo_users(spec)
    assert [u["login"] for u in users] == ["admin", "redaktion"] and users[0]["password"] == "Demo1234!"


def test_core_escaped_markup_may_be_echoed(tmp_path):
    root = make_site(tmp_path)
    render = root / "wordpress" / "plugins" / "kaffeehaus-core" / "render.php"
    render.write_text("<?php\ndefined( 'ABSPATH' ) || exit;\n$wrapper = get_block_wrapper_attributes( array( 'class' => 'x' ) );\n"
                      "?>\n<div <?php echo $wrapper; ?>></div>\n")
    gate = load_gate()
    errors, _ = gate.static_problems(root, SPEC["wordpress"])
    assert not [e for e in errors if "render.php" in e], errors
    render.write_text("<?php\ndefined( 'ABSPATH' ) || exit;\n$title = $attributes['title'];\n?>\n<h2><?php echo $title; ?></h2>\n")
    errors, _ = gate.static_problems(root, SPEC["wordpress"])
    assert any("render.php" in e and "escaping" in e for e in errors)


# ─── languages (spec.locales on WordPress: gettext) ───────────────────────────

def write_mo(path: Path, entries: dict[str, str]) -> None:
    """Minimal GNU .mo writer (what msgfmt produces), sorted by msgid."""
    import struct
    items = sorted(entries.items())
    ids = [k.encode() for k, _ in items]
    strs = [v.encode() for _, v in items]
    start = 28 + 16 * len(items)
    offsets, blob = [], b""
    for b in ids + strs:
        offsets.append((len(b), start + len(blob)))
        blob += b + b"\0"
    data = struct.pack("<IIIIIII", 0x950412DE, 0, len(items), 28, 28 + 8 * len(items), 0, 0)
    data += b"".join(struct.pack("<II", *o) for o in offsets)
    path.write_bytes(data + blob)


PO_HEAD = 'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n"Plural-Forms: nplurals=2; plural=(n != 1);\\n"\n\n'
I18N_SPEC = {**SPEC, "features": ["pages-core", "i18n"],
             "locales": {"default": "de", "supported": ["de", "en"], "routing": "prefix", "source_language": "en"}}


def multilingual_site(root: Path) -> Path:
    make_site(root, I18N_SPEC)
    theme = root / "wordpress" / "themes" / "kaffeehaus"
    (theme / "parts" / "footer.html").write_text('<!-- wp:pattern {"slug":"kaffeehaus/footer"} /-->')
    (theme / "patterns" / "hero.php").write_text(
        "<?php\n/**\n * Title: Hero\n * Slug: kaffeehaus/hero\n */\n?>\n"
        "<!-- wp:heading --><h2><?php echo esc_html__( 'Freshly roasted', 'kaffeehaus' ); ?></h2><!-- /wp:heading -->\n"
        "<p><?php printf( esc_html( _n( '%d bean left', '%d beans left', $n, 'kaffeehaus' ) ), (int) $n ); ?></p>\n"
        "<a href=\"/\" title='<?php esc_attr_e( 'Back to the start page', 'kaffeehaus' ); ?>'><?php echo esc_html_x( 'Home', 'menu', 'kaffeehaus' ); ?></a>\n")
    lang = theme / "languages"
    lang.mkdir()
    (lang / "de_DE.po").write_text(PO_HEAD + 'msgid "Freshly roasted"\nmsgstr "Frisch geröstet"\n\n'
                                   'msgid "%d bean left"\nmsgid_plural "%d beans left"\nmsgstr[0] "%d Bohne übrig"\nmsgstr[1] "%d Bohnen übrig"\n\n'
                                   'msgid "Back to the start page"\nmsgstr "Zurück zur Startseite"\n\n'
                                   'msgctxt "menu"\nmsgid "Home"\nmsgstr "Start"\n')
    write_mo(lang / "de_DE.mo", {"Freshly roasted": "Frisch geröstet", "%d bean left\0%d beans left": "%d Bohne übrig\0%d Bohnen übrig",
                                 "Back to the start page": "Zurück zur Startseite", "menu\x04Home": "Start"})
    return root


def test_wordpress_gettext_catalogs_pass_when_complete_and_compiled(tmp_path):
    root = multilingual_site(tmp_path)
    r = py("i18n-check.py", "static", "--project-dir", str(root))
    assert r.returncode == 0, r.stdout
    assert "theme kaffeehaus: 4 strings" in r.stdout


def test_wordpress_gettext_problems_are_found(tmp_path):
    root = multilingual_site(tmp_path)
    theme = root / "wordpress" / "themes" / "kaffeehaus"
    po = theme / "languages" / "de_DE.po"
    po.write_text(PO_HEAD + 'msgid "Freshly roasted"\nmsgstr "Freshly roasted"\n\n'
                  'msgid "%d bean left"\nmsgid_plural "%d beans left"\nmsgstr[0] "Eine Bohne übrig"\nmsgstr[1] "%s Bohnen übrig"\n\n'
                  '#, fuzzy\nmsgid "Back to the start page"\nmsgstr "Zurück zur Startseite"\n')
    (theme / "templates" / "index.html").write_text('<!-- wp:paragraph --><p>Willkommen im Kaffeehaus</p><!-- /wp:paragraph -->')
    (theme / "patterns" / "cta.php").write_text("<?php /** Title: CTA */ ?>\n<button><?php esc_html_e( 'Order', 'kaffee' ); ?></button>\n"
                                                "<input placeholder='Ihre E-Mail' />\n<p>Jetzt bestellen <?php echo $x; ?></p>\n")
    r = py("i18n-check.py", "static", "--project-dir", str(root))
    assert r.returncode == 1
    for needle in ('"Freshly roasted" is not translated',
                   '"%d bean left" placeholders',
                   '"Back to the start page" is marked fuzzy',
                   'missing translation "Home" (context menu)',
                   "templates/index.html:1 hard-coded text \"Willkommen im Kaffeehaus\" — move it into a pattern",
                   "patterns/cta.php:2 esc_html_e() uses text domain 'kaffee'",
                   'patterns/cta.php:3 hard-coded text "placeholder="Ihre E-Mail""',
                   'patterns/cta.php:4 hard-coded text "Jetzt bestellen"',
                   "de_DE.mo is out of date"):
        assert needle in r.stdout, (needle, r.stdout)


def test_wordpress_catalog_must_exist_and_be_compiled(tmp_path):
    root = multilingual_site(tmp_path)
    lang = root / "wordpress" / "themes" / "kaffeehaus" / "languages"
    (lang / "de_DE.mo").unlink()
    r = py("i18n-check.py", "static", "--project-dir", str(root))
    assert r.returncode == 1 and "de_DE.po is not compiled" in r.stdout and "msgfmt -o de_DE.mo de_DE.po" in r.stdout
    (lang / "de_DE.po").unlink()
    r = py("i18n-check.py", "static", "--project-dir", str(root))
    assert r.returncode == 1 and "theme kaffeehaus: no catalog for 'de' — expected wordpress/themes/kaffeehaus/languages/de_DE.po" in r.stdout


@needs_php
def test_wordpress_gate_runs_the_language_step(tmp_path):
    root = multilingual_site(tmp_path)
    r = py("wp-gate.py", "gate", "--project-dir", str(root), "--stage", "static")
    assert r.returncode == 0, r.stdout
    result = json.loads((root / ".onecommand" / "gate" / "result.json").read_text())
    assert next(s for s in result["steps"] if s["step"] == "i18n")["status"] == "pass"
    (root / "wordpress" / "themes" / "kaffeehaus" / "languages" / "de_DE.po").unlink()
    r = py("wp-gate.py", "gate", "--project-dir", str(root), "--stage", "static")
    result = json.loads((root / ".onecommand" / "gate" / "result.json").read_text())
    assert r.returncode == 1 and result["failed_steps"] == ["i18n"]
    spec = {**SPEC, "features": ["i18n"]}                     # feature without locales fails too
    write_json(root / ".onecommand-spec.json", spec)
    r = py("wp-gate.py", "gate", "--project-dir", str(root), "--stage", "static")
    assert r.returncode == 1 and "without spec.locales" in (root / ".onecommand/gate/errors.txt").read_text()
