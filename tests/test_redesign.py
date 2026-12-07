"""hooks/redesign.py — an existing website → facts with sources → plan with admin software → checked spec."""

from __future__ import annotations

import functools
import gzip
import http.server
import importlib.util
import json
import sys
import threading
from pathlib import Path

import pytest

from conftest import HOOKS, REPO, py, write_json

SITE = REPO / "tests" / "fixtures" / "redesign-site"
NO_PROXY = {"NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # keep test output clean
        pass

    def do_GET(self):
        if self.path.startswith("/weiter"):
            # A page of the crawled site that redirects into the local network (SSRF attempt).
            port = self.server.server_address[1]
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{port}/impressum.html")
            self.end_headers()
            return
        if self.path == "/sitemap.xml":
            origin = f"http://127.0.0.1:{self.server.server_address[1]}"
            body = (SITE / "sitemap.xml").read_text().replace("__ORIGIN__", origin).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/xml")
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()


@pytest.fixture(scope="module")
def origin():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(SITE)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def rd(project: Path, *args: str):
    return py("redesign.py", *args, cwd=project, env=NO_PROXY)


def research(project: Path, **changes) -> Path:
    path = project / ".onecommand/redesign/research.json"
    data = json.loads(path.read_text())
    for q in data["queries"][:4]:
        q["result"] = "found"
    data["findings"] = [
        {"category": "register", "field": "Registernummer", "value": "HRB 98765",
         "source_url": "https://www.handelsregister.de/x", "retrieved": "2026-12-05", "use": "impressum"},
        {"category": "contact", "field": "Telefon", "value": "0221 7654321",
         "source_url": "https://www.gelbeseiten.de/x", "retrieved": "2026-12-05", "use": "analysis"},
        {"category": "history", "field": "Gründungsjahr", "value": "1998",
         "source_url": "https://www.example-zeitung.de/x", "retrieved": "2026-12-05", "use": "site"},
    ]
    data["reviews"] = {"platforms": [{"name": "Google", "url": "https://maps.google.com/x", "rating": 4.6,
                                      "count": 312, "retrieved": "2026-12-05"}],
                       "themes": {"praised": ["hausgemachte Pasta"], "criticized": ["Wartezeit am Wochenende"]}}
    data["competitors"] = []
    data.update(changes)
    return write_json(path, data)


@pytest.fixture(scope="module")
def project(origin, tmp_path_factory):
    """The whole pipeline once: crawl → facts → research → plan."""
    project = tmp_path_factory.mktemp("relaunch")
    res = rd(project, "crawl", origin + "/", "--delay", "0", "--no-render", "--quiet")
    assert res.returncode == 0, res.stdout + res.stderr
    res = rd(project, "facts")
    assert res.returncode == 0, res.stdout + res.stderr
    res = rd(project, "research")
    assert res.returncode == 0, res.stdout + res.stderr
    research(project)
    res = rd(project, "plan", "--wishes", "modern, mit Online-Reservierung")
    assert res.returncode == 0, res.stdout + res.stderr
    return project


def load(project: Path, name: str):
    return json.loads((project / ".onecommand/redesign" / name).read_text())


def facts_by_field(facts):
    out = {}
    for f in facts:
        out.setdefault(f["field"], []).append(f["value"])
    return out


def test_crawl_reads_every_page_and_respects_robots(project):
    site = load(project, "site.json")
    paths = {p["path"] for p in site["pages"]}
    assert paths == {"/", "/impressum.html", "/kontakt.html", "/datenschutz.html", "/team.html", "/speisekarte.html"}
    assert any("/intern/" in u for u in site["blocked_by_robots"]), "robots.txt Disallow must be honoured"
    assert [b["url"].endswith("/alt.html") for b in site["broken_links"]] == [True]
    assert site["documents"][0]["file"] and Path(project / site["documents"][0]["file"]).exists()
    assert {Path(i["src"]).name for i in site["images"]} == {"logo.png", "terrasse.jpg"}
    assert site["brand"]["colors"][:2] == ["#8b2e1f", "#c9a227"] and site["brand"]["fonts"] == ["Playfair Display"]
    assert site["social"] == {"Instagram": "https://www.instagram.com/trattoriasole.koeln/"}
    # Header and footer are kept once, not on every page.
    assert any("Lindenstraße 12" in b for b in site["global_blocks"])


def test_crawl_reports_the_old_sites_weaknesses(project):
    topics = {f["topic"] for f in load(project, "site.json")["findings"]}
    assert {"security", "privacy", "seo", "mobile", "accessibility", "quality"} <= topics


def test_facts_carry_their_source(project):
    facts = load(project, "facts.json")
    by = facts_by_field(facts["facts"])
    assert "Lindenstraße 12, 50674 Köln" in by["Anschrift"] and len(by["Anschrift"]) == 1
    assert len(by["Telefon"]) == 1, "the same number in three spellings is one fact"
    assert by["E-Mail"] == ["info@trattoria-sole.de"], "obfuscated [at] addresses are decoded"
    assert by["Vertretungsberechtigt"] == ["Marco Rossi (Geschäftsführer)"]
    assert by["Registernummer"] == ["HRB 98765"] and by["Registergericht"] == ["Amtsgericht Köln"]
    assert by["USt-IdNr."] == ["DE123456789"]
    assert "Sole Gastronomie GmbH" in by["Firma"] and "Trattoria Sole" in by["Firma"]
    assert "Di–So 17:30–23:00 Uhr" in by["Öffnungszeiten"]
    assert set(by["Leistung"]) == {"Antipasti", "Pasta fatta in casa", "Dolci"}
    assert set(by["Team (laut Webseite)"]) == {"Marco Rossi", "Giulia Bianchi"}
    assert facts["schema_types"] == ["Restaurant"]
    for f in facts["facts"]:
        assert f["source"]["type"] == "site" and f["source"]["url"].startswith("http"), f
    team = [f for f in facts["facts"] if f["field"] == "Team (laut Webseite)"]
    assert all(not f["show"] and "Einwilligung" in f["to_verify"] for f in team)


def test_plan_always_ships_admin_software_with_crm(project):
    plan = load(project, "plan.json")
    spec = json.loads((project / ".onecommand/blueprint-spec.json").read_text())
    assert plan["blueprint"]["industry"] == "restaurant"
    assert spec["blueprint"]["id"] == "website" and spec["blueprint"]["with"] == ["restaurant", "crm"]
    assert spec["blueprint"]["context"] == ["restaurant"] and spec["blueprint"]["platform"] == "custom"
    assert {"contacts", "deals", "reservations", "speisekarte"} <= set(spec["features"])
    # A website that ships with the business's software owes the software's duties too (cash register, TSE).
    assert any("Beleg" in c["rule"] for c in spec["compliance"])
    assert spec["redesign"]["admin"]["required"] is True
    assert spec["project_name"] == "Trattoria Sole" and spec["ui_language"] == "de"
    assert spec["design_direction"]["existing_brand"]["colors"][0] == "#8b2e1f"


def test_plan_merges_research_and_flags_conflicts(project):
    spec = json.loads((project / ".onecommand/blueprint-spec.json").read_text())
    facts = spec["redesign"]["facts"]
    register = next(f for f in facts if f["field"] == "Registernummer")
    assert register["source"]["type"] == "site" and register["confirmed_by"] == ["https://www.handelsregister.de/x"]
    founded = next(f for f in facts if f["field"] == "Gründungsjahr")
    assert founded["source"] == {"type": "research", "url": "https://www.example-zeitung.de/x", "retrieved": "2026-12-05"}
    assert any(t.startswith("Telefon:") and "gelbeseiten" in t for t in spec["to_verify"])
    reviews = next(f for f in facts if f["field"] == "Bewertungen")
    assert reviews["show"] is False
    assert spec["demo_facts"] == [] and spec["redesign"]["gaps"] == []
    brief = (project / ".onecommand/redesign/brief.md").read_text()
    assert "Angaben mit Herkunft" in brief and "gelbeseiten" in brief and "Weiterleitungen" in brief


def test_plan_redirects_every_old_url(project):
    spec = json.loads((project / ".onecommand/blueprint-spec.json").read_text())
    redirects = {r["from"]: r["to"] for r in spec["redesign"]["redirects"]}
    assert redirects == {"/impressum.html": "/impressum", "/kontakt.html": "/reservierung",
                         "/datenschutz.html": "/datenschutz", "/team.html": "/ueber-uns",
                         "/speisekarte.html": "/speisekarte"}
    assert all(r["status"] == 301 for r in spec["redesign"]["redirects"])


def test_draft_passes_every_phase_1_gate(project):
    spec_path = project / ".onecommand-spec.json"
    spec = json.loads((project / ".onecommand/blueprint-spec.json").read_text())
    spec["api_contract"] = {"endpoints": []}
    write_json(spec_path, spec)
    for script, args in (("redesign.py", ["check", "--spec", str(spec_path)]),
                         ("blueprint.py", ["check", "--spec", str(spec_path)]),
                         ("acceptance-report.py", ["validate", "--spec", str(spec_path)]),
                         ("ui-tour.py", ["validate", "--spec", str(spec_path)])):
        res = py(script, *args, cwd=project)
        assert res.returncode == 0, f"{script}: {res.stdout}{res.stderr}"


def checked(project: Path, mutate) -> str:
    spec = json.loads((project / ".onecommand/blueprint-spec.json").read_text())
    mutate(spec)
    path = write_json(project / "mutated-spec.json", spec)
    res = rd(project, "check", "--spec", str(path))
    assert res.returncode == 1, res.stdout
    return res.stdout


def test_check_requires_crm(project):
    out = checked(project, lambda s: s["blueprint"]["with"].remove("crm"))
    assert "must contain 'crm'" in out


def test_check_rejects_demo_facts_the_old_site_already_gives(project):
    out = checked(project, lambda s: s.__setitem__("demo_facts", [
        {"field": "Impressum: Anschrift", "value": "Musterweg 1, 12345 Musterstadt", "source": "demo — replace"}]))
    assert "invented although" in out and "Lindenstraße 12" in out


def test_check_rejects_facts_without_source_and_private_data(project):
    def mutate(s):
        s["redesign"]["facts"][0]["source"] = {"type": "site"}
        s["redesign"]["facts"].append({"id": "F-999", "field": "Vertretungsberechtigt", "show": True,
                                       "value": "Marco Rossi, geb. 01.02.1970",
                                       "source": {"type": "research", "url": "https://x.example/a"}})
    out = checked(project, mutate)
    assert "source.url missing" in out and "private data" in out


def test_check_requires_a_redirect_for_every_old_url(project):
    out = checked(project, lambda s: s["redesign"].__setitem__("redirects", s["redesign"]["redirects"][1:]))
    assert "/impressum.html has no 301 redirect" in out


def test_check_requires_research(project):
    def mutate(s):
        s["redesign"]["research"] = None
        s["redesign"]["research_skipped"] = None
    assert "no research" in checked(project, mutate)


def test_check_is_not_applicable_without_redesign(tmp_path):
    path = write_json(tmp_path / "spec.json", {"project_name": "x"})
    assert py("redesign.py", "check", "--spec", str(path)).returncode == 3


def test_project_check_finds_missing_facts_and_redirects(project, tmp_path):
    spec = json.loads((project / ".onecommand/blueprint-spec.json").read_text())
    built = tmp_path / "built"
    (built / ".onecommand/redesign").mkdir(parents=True)
    (built / ".onecommand/redesign/site.json").write_text((project / ".onecommand/redesign/site.json").read_text())
    (built / ".onecommand/redesign/research.json").write_text((project / ".onecommand/redesign/research.json").read_text())
    spec_path = write_json(built / ".onecommand-spec.json", spec)
    (built / "app").mkdir()
    (built / "app/page.tsx").write_text("export default function Home() { return <h1>Trattoria Sole</h1>; }")
    res = rd(built, "check", "--spec", str(spec_path), "--project-dir", str(built))
    assert res.returncode == 1
    assert "Lindenstraße 12" in res.stdout and "defines no redirects" in res.stdout
    assert "Jetzt anrufen" in res.stdout, "the header's call button is checked for websites too"

    shown = [f for f in spec["redesign"]["facts"] if f["show"] and f["field"] not in ("Logo", "Dokument")]
    content = {"facts": [f["value"] for f in shown], "call": spec["redesign"]["header"]["call"]["href"]}
    (built / "content").mkdir()
    (built / "content/business.json").write_text(json.dumps(content, ensure_ascii=False))
    redirects = ",\n".join(f"{{ source: '{r['from']}', destination: '{r['to']}', permanent: true }}"
                           for r in spec["redesign"]["redirects"])
    (built / "next.config.mjs").write_text(f"export default {{ async redirects() {{ return [{redirects}]; }} }};")
    res = rd(built, "check", "--spec", str(spec_path), "--project-dir", str(built))
    assert res.returncode == 0, res.stdout


def test_hours_match_by_times_not_by_spelling(project, tmp_path):
    spec = json.loads((project / ".onecommand/blueprint-spec.json").read_text())
    spec["redesign"]["facts"] = [f for f in spec["redesign"]["facts"] if f["field"] == "Öffnungszeiten" and f["show"]][:1]
    spec["redesign"]["redirects"] = []
    built = tmp_path / "hours"
    (built / "lib").mkdir(parents=True)
    (built / "lib/hours.ts").write_text("export const hours = 'Dienstag bis Sonntag, 17.30 – 23.00 Uhr';")
    spec_path = write_json(built / ".onecommand-spec.json", spec)
    res = rd(built, "check", "--spec", str(spec_path), "--project-dir", str(built))
    assert "Öffnungszeiten" not in res.stdout, res.stdout


def test_research_template_lists_the_trades_portals(project):
    data = load(project, "research.json")
    wheres = [q["where"] for q in data["queries"]]
    assert wheres[0].startswith("Handelsregister") and "Tripadvisor" in wheres
    assert data["subject"]["name"] == "Trattoria Sole" and data["subject"]["city"] == "Köln"
    assert any("Geburtsdat" in r for r in data["rules"])


@pytest.mark.parametrize("finding,expected", [
    ({"category": "team_role", "field": "Geschäftsführung", "value": "Marco Rossi, geboren 01.02.1970"}, "private data"),
    ({"category": "contact", "field": "Privatadresse", "value": "Am Hang 3, Köln"}, "private data"),
    ({"category": "gossip", "field": "x", "value": "y"}, "is not allowed"),
    ({"category": "review_summary", "field": "Google", "value": "„Bester Italiener der Stadt“ – Max M."}, "aggregate"),
    ({"category": "competitor", "field": "Wettbewerber", "value": "Osteria Luna", "use": "site"}, "analysis only"),
    ({"category": "contact", "field": "Telefon", "value": "0221 1", "source_url": ""}, "source_url missing"),
])
def test_validate_research_rejects(project, tmp_path, finding, expected):
    data = load(project, "research.json")
    finding = {"source_url": "https://example.org/x", "retrieved": "2026-12-05", **finding}
    data["findings"] = [finding]
    path = write_json(tmp_path / "research.json", data)
    res = py("redesign.py", "validate-research", "--file", str(path))
    assert res.returncode == 1 and expected in res.stdout, res.stdout


def test_validate_research_rejects_single_reviews(project, tmp_path):
    data = load(project, "research.json")
    data["reviews"]["platforms"][0]["author"] = "Max M."
    path = write_json(tmp_path / "research.json", data)
    res = py("redesign.py", "validate-research", "--file", str(path))
    assert res.returncode == 1 and "only aggregates" in res.stdout


def test_validate_research_needs_the_searches_to_have_run(project, tmp_path):
    data = load(project, "research.json")
    for q in data["queries"]:
        q["result"] = ""
    path = write_json(tmp_path / "research.json", data)
    res = py("redesign.py", "validate-research", "--file", str(path))
    assert res.returncode == 1 and "register search" in res.stdout


def test_add_page_merges_browser_text(project, tmp_path):
    copy = tmp_path / "copy"
    (copy / ".onecommand/redesign").mkdir(parents=True)
    (copy / ".onecommand/redesign/site.json").write_text((project / ".onecommand/redesign/site.json").read_text())
    text = tmp_path / "wix.txt"
    text.write_text("# Mittagstisch\nMo–Fr 12:00–14:30 Uhr\nTagesgericht 11,90 €\n", encoding="utf-8")
    res = rd(copy, "add-page", "--url", "http://127.0.0.1/mittag", "--text-file", str(text), "--title", "Mittag")
    assert res.returncode == 0, res.stderr
    res = rd(copy, "facts")
    facts = json.loads((copy / ".onecommand/redesign/facts.json").read_text())
    assert "Mo–Fr 12:00–14:30 Uhr" in facts_by_field(facts["facts"])["Öffnungszeiten"]


def test_plan_without_industry_needs_a_domain_brief(project, tmp_path):
    copy = tmp_path / "imkerei"
    (copy / ".onecommand/redesign").mkdir(parents=True)
    site = load(project, "site.json")
    for p in site["pages"]:
        p["jsonld"] = []
        p["title"] = "Imkerei Sonnenwabe"
        p["headings"] = [{"level": 1, "text": "Honig aus dem Odenwald"}]
        p["blocks"] = [{"text": "Blütenhonig, Waldhonig und Bienenwachs seit 1921.", "region": "main"}]
    site["global_blocks"] = []
    write_json(copy / ".onecommand/redesign/site.json", site)
    res = rd(copy, "plan", "--project-name", "Sonnenwabe")
    assert res.returncode == 0, res.stdout + res.stderr
    spec = json.loads((copy / ".onecommand/blueprint-spec.json").read_text())
    assert spec["blueprint"]["with"] == ["crm"] and spec["blueprint"]["context"] == []
    assert "domain_brief" in res.stdout
    out = checked(copy, lambda s: None)
    assert "domain_brief" in out and "no research" in out


def test_redesign_skill_and_command_are_wired_in():
    assert (REPO / "commands" / "oc-redesign.md").exists()
    orchestrator = (REPO / "commands" / "onecommand.md").read_text(encoding="utf-8")
    assert "redesign.py\" check --spec .onecommand-spec.json --project-dir" in orchestrator
    assert "Herkunft der Inhalte" in (REPO / "skills" / "delivery-reporter" / "SKILL.md").read_text(encoding="utf-8")


def module():
    spec = importlib.util.spec_from_file_location("redesign_under_test", HOOKS / "redesign.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(HOOKS))
    spec.loader.exec_module(mod)
    return mod


def test_fetcher_refuses_redirects_and_hosts_outside_the_site(origin, monkeypatch):
    for k, v in NO_PROXY.items():
        monkeypatch.setenv(k, v)
    mod = module()
    fetcher = mod.Fetcher(0, False, respect_robots=False, site="127.0.0.1")
    assert fetcher.get(origin + "/impressum.html")[0] == 200
    status, body, _, _ = fetcher.get(origin + "/weiter")
    assert status == 403 and body == b"", "a redirect to another local host must not be followed"
    port = origin.rsplit(":", 1)[1]
    assert fetcher.get(f"http://localhost:{port}/impressum.html")[0] == -2
    assert fetcher.get("http://169.254.169.254/latest/meta-data/")[0] == -2


def test_gzip_is_decompressed_with_a_cap():
    mod = module()
    bomb = gzip.compress(b"0" * 20_000_000)
    assert len(bomb) < 100_000
    assert len(mod.gunzip(bomb, 1000)) == 1001


def test_check_keeps_the_planned_industry_software(project):
    out = checked(project, lambda s: s["blueprint"]["with"].remove("restaurant"))
    assert "'restaurant' is missing" in out


def test_project_check_verifies_each_redirect(project, tmp_path):
    spec = json.loads((project / ".onecommand/blueprint-spec.json").read_text())
    spec["redesign"]["facts"] = []
    built = tmp_path / "redir"
    built.mkdir()
    spec_path = write_json(built / ".onecommand-spec.json", spec)
    # The word "redirect" alone (an auth redirect) does not implement the old URLs.
    (built / "middleware.ts").write_text("if (!session) return NextResponse.redirect('/login');")
    res = rd(built, "check", "--spec", str(spec_path), "--project-dir", str(built))
    assert "redirect /impressum.html → /impressum is not defined" in res.stdout, res.stdout
