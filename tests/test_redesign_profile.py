"""hooks/redesign.py with a Google business profile as input (share.google, Maps links) — also without a website."""

from __future__ import annotations

import argparse
import functools
import http.server
import importlib.util
import json
import sys
import threading
from pathlib import Path

import pytest

from conftest import HOOKS, REPO, py, write_json

FIX = REPO / "tests" / "fixtures" / "redesign-profile"
NO_PROXY = {"NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}
SHARE = "https://share.google/AbCdEf123"


def module():
    spec = importlib.util.spec_from_file_location("redesign_profile_under_test", HOOKS / "redesign.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(HOOKS))
    spec.loader.exec_module(mod)
    return mod


def rd(project: Path, *args: str):
    return py("redesign.py", *args, cwd=project, env=NO_PROXY)


def load(project: Path, name: str):
    return json.loads((project / ".onecommand/redesign" / name).read_text())


def run_research(project: Path) -> None:
    path = project / ".onecommand/redesign/research.json"
    data = json.loads(path.read_text())
    for q in data["queries"]:
        if not q["result"]:
            q["result"] = "nothing"
    data["findings"] = []
    data["reviews"] = {"platforms": [], "themes": {"praised": [], "criticized": []}}
    data["competitors"] = []
    write_json(path, data)


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    """A salon without a website: profile → facts → research → plan."""
    project = tmp_path_factory.mktemp("salon")
    res = rd(project, "profile", SHARE, "--from-json", str(FIX / "rendered.json"), "--quiet")
    assert res.returncode == 0, res.stdout + res.stderr
    for step in (("facts",), ("research",)):
        res = rd(project, *step)
        assert res.returncode == 0, res.stdout + res.stderr
    run_research(project)
    res = rd(project, "plan", "--wishes", "modern, mit Online-Terminen")
    assert res.returncode == 0, res.stdout + res.stderr
    return project


@pytest.mark.parametrize("url, expected", [
    ("https://share.google/Pi2c3IN9IPeF451Xd", True),
    ("https://maps.app.goo.gl/abc123", True),
    ("https://g.page/salon-beispiel", True),
    ("https://www.google.com/maps/place/Salon/@49.1,8.4,17z", True),
    ("https://www.google.de/maps/place/Salon", True),
    ("https://www.google.com/search?q=Salon+Beispiel&kgmid=/g/11abc", True),
    ("https://maps.google.com/?cid=123", True),
    ("https://www.google.com/", False),
    ("https://salon-beispiel.de/", False),
    ("https://google.example.com/maps", False),
])
def test_google_links_are_recognised(url, expected):
    assert module().is_google_link(url) is expected


def test_maps_url_gives_name_coordinates_and_ids():
    mod = module()
    info = mod.parse_google_url(json.loads((FIX / "rendered.json").read_text())["url"])
    assert info["name"] == "Salon Beispiel Haarschnitt"
    assert (info["lat"], info["lng"]) == (49.4875, 8.466)
    assert info["cid"] == str(0x1a2b3c4d5e6f7081)
    assert mod.parse_google_url("https://www.google.com/maps/search/?api=1&query=X&query_place_id=ChIJabc")[
        "place_id"] == "ChIJabc"


def test_hours_tel_and_website_are_normalised():
    mod = module()
    assert mod.normalize_hours(["Dienstag, 08:00 bis 18:00, Uhrzeiten kopieren", "Montag: Geschlossen",
                                "Samstag: 7.30–13 Uhr"]) == ["Montag: geschlossen", "Dienstag: 08:00–18:00",
                                                             "Samstag: 07:30–13 Uhr"]
    assert mod.tel_href("0621 524324") == "tel:+49621524324"
    assert mod.tel_href("+49 (0)621 / 52 43 24").startswith("tel:+49")
    assert mod.website_from("https://www.google.com/url?q=https://salon-beispiel.de/&sa=U") == "https://salon-beispiel.de/"
    assert mod.website_from("https://www.google.com/maps/place/X") == ""


def test_profile_without_website_becomes_the_source(project):
    profile = load(project, "profile.json")
    assert profile["input_url"] == SHARE and profile["via"] == "browser (JSON)"
    assert profile["phone"] == "0621 1234567", "the number as the profile writes it"
    assert profile["link"].startswith("https://maps.google.com/?cid=")
    site = load(project, "site.json")
    assert site["source_kind"] == "google_profile" and site["pages"] == []
    assert {"presence", "legal"} <= {f["topic"] for f in site["findings"]}
    assert not any("review" in k for k in profile if k not in ("review_count",)), "no single reviews are stored"


def test_profile_facts_carry_the_profile_as_source(project):
    facts = load(project, "facts.json")["facts"]
    by = {f["field"]: f for f in facts}
    for field in ("Firma", "Anschrift", "Telefon", "Öffnungszeiten"):
        assert by[field]["source"]["type"] == "profile" and by[field]["show"], field
        assert by[field]["source"]["url"].startswith("https://maps.google.com/?cid=")
    assert "Dienstag: 08:00–18:00" in by["Öffnungszeiten"]["value"]
    assert by["Bewertungen"]["category"] == "review_summary" and not by["Bewertungen"]["show"]
    assert any(f["field"] == "Social Media" and "Google-Profil" in f["value"] for f in facts)


def test_research_template_knows_the_profile(project):
    research = load(project, "research.json")
    google = next(q for q in research["queries"] if q["where"].startswith("Google"))
    assert google["result"] == "found" and google["url"].startswith("https://maps.google.com/")
    assert research["subject"]["website"] == "" and research["subject"]["google_profile"]
    assert not any("web.archive" in q["where"] for q in research["queries"])
    assert any(q["where"].startswith("Eigene Webseite") for q in research["queries"])
    assert any(q["where"] == "Treatwell" for q in research["queries"]), "the salon trade's portals"


def test_plan_from_profile_is_complete(project):
    plan = load(project, "plan.json")
    assert plan["source_kind"] == "google_profile"
    assert plan["blueprint"]["industry"] == "beauty-salon", "the profile's category picks the industry"
    assert "crm" in plan["blueprint"]["with"] and plan["redirects"] == 0
    assert plan["call_button"] == "tel:+496211234567"
    spec = json.loads((project / ".onecommand/blueprint-spec.json").read_text())
    header = spec["redesign"]["header"]
    assert header["name"] == "Salon Beispiel Haarschnitt"
    assert header["call"] == {"label": "Jetzt anrufen", "href": "tel:+496211234567", "phone": "0621 1234567"}
    assert any("Domain" in t for t in spec["to_verify"])
    brief = (project / ".onecommand/redesign/brief.md").read_text()
    assert "Google-Unternehmensprofil" in brief and "Jetzt anrufen" in brief and "tel:+496211234567" in brief


def test_check_passes_and_requires_the_call_button(project, tmp_path):
    spec = json.loads((project / ".onecommand/blueprint-spec.json").read_text())
    built = tmp_path / "built"
    (built / ".onecommand").mkdir(parents=True)
    (built / ".onecommand/redesign").symlink_to(project / ".onecommand/redesign")
    spec_path = write_json(built / ".onecommand-spec.json", spec)
    res = rd(built, "check", "--spec", str(spec_path))
    assert res.returncode == 0, res.stdout
    page = ('<a href="tel:+49 621 1234567">Jetzt anrufen</a> Salon Beispiel Haarschnitt Musterstraße 5, 68159 '
            'Mannheim 0621 1234567 08:00 18:00 07:30 13:00 https://maps.google.com/?cid=' + spec["redesign"][
                "profile"]["link"].split("cid=")[1])
    (built / "page.tsx").write_text(page)
    res = rd(built, "check", "--spec", str(spec_path), "--project-dir", str(built))
    assert res.returncode == 0, res.stdout
    (built / "page.tsx").write_text(page.replace("tel:+49 621 1234567", "tel:0621999"))
    res = rd(built, "check", "--spec", str(spec_path), "--project-dir", str(built))
    assert res.returncode == 1 and "call button tel:+496211234567" in res.stdout
    spec["redesign"]["header"].pop("call")
    write_json(spec_path, spec)
    res = rd(built, "check", "--spec", str(spec_path))
    assert res.returncode == 1 and "Jetzt anrufen" in res.stdout


def test_copied_profile_text_is_parsed(tmp_path):
    res = rd(tmp_path, "profile", SHARE, "--no-resolve", "--from-text", str(FIX / "profile.txt"), "--quiet")
    assert res.returncode == 0, res.stdout + res.stderr
    p = load(tmp_path, "profile.json")
    assert p["name"] == "Salon Beispiel Haarschnitt" and p["category"] == "Friseursalon"
    assert (p["rating"], p["review_count"]) == (4.7, 38)
    assert p["address"] == "Musterstraße 5, 68159 Mannheim" and p["phone"] == "0621 1234567"
    assert p["hours"][1] == "Dienstag: 08:00–18:00" and p["hours"][5] == "Samstag: 07:30–13:00"
    assert p["services"] == ["Damenhaarschnitt", "Herrenhaarschnitt", "Färben"]
    assert p["link"] == SHARE, "without place ids the user's share link is the link to show"


def test_unreadable_profile_explains_the_browser_way(tmp_path):
    res = rd(tmp_path, "profile", SHARE, "--no-resolve", "--no-render", "--quiet")
    assert res.returncode == 1 and "--from-text profile.txt" in res.stderr


class Hops(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/s/abc":
            self.send_response(302)
            self.send_header("Location", "/mid")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b'<meta http-equiv="refresh" content="0; url=https://www.google.com/maps/place/'
                         b'Salon+Beispiel/@49.48,8.46,17z">')


@pytest.fixture()
def hop_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Hops))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_short_links_are_followed_hop_by_hop(hop_server, monkeypatch):
    for k, v in NO_PROXY.items():
        monkeypatch.setenv(k, v)
    mod = module()
    final, hops = mod.resolve_google_link(hop_server + "/s/abc", False, check_public=False)
    assert final == "https://www.google.com/maps/place/Salon+Beispiel/@49.48,8.46,17z"
    assert len(hops) == 3, "the Maps URL itself is not fetched"
    # SSRF guard: a local address is never fetched when the public check is on.
    final, hops = mod.resolve_google_link(hop_server + "/s/abc", False)
    assert final == hop_server + "/s/abc" and hops == [final]


def test_crawl_hands_google_links_to_the_profile_reader(monkeypatch):
    mod = module()
    seen = []
    monkeypatch.setattr(mod, "run_profile", lambda args: seen.append(args.url) or 0)
    args = argparse.Namespace(url=SHARE, out_dir="x")
    assert mod.cmd_crawl(args) == 0 and seen == [SHARE]


def test_skill_and_command_document_google_links():
    skill = (REPO / "skills" / "redesign" / "SKILL.md").read_text(encoding="utf-8")
    command = (REPO / "commands" / "oc-redesign.md").read_text(encoding="utf-8")
    for text in (skill, command):
        assert "share.google" in text and "--from-text" in text
    assert "GOOGLE_MAPS_API_KEY" in skill and "Jetzt anrufen" in skill
    assert "photos collect" in skill and "photos collect" in command
    assert "UNSPLASH_ACCESS_KEY" in skill and "photos consent" in skill
    assert "business.manage" in skill and "Mit Google" in skill


def fake_stock(provider):
    def search(query, key, orientation, verbose):
        wide = orientation == "landscape"
        return [{"provider": provider, "id": f"{provider}-{abs(hash(query)) % 10_000}-{i}", "query": query,
                 "width": 4000 if wide else 2400, "height": 2600 if wide else 3000,
                 "description": f"{query} photo {i}", "download": f"https://images.example.com/{provider}/{i}.jpg",
                 "source_url": f"https://{provider}.com/photos/{i}",
                 "credit": {"photographer": "Fotograf", "profile": f"https://{provider}.com/@x"}} for i in range(2)]
    return search


def photos_args(out: Path, action: str, **kw):
    base = dict(out_dir=str(out), action=action, quiet=True, wishes="modern", industry=None, query=None, per_query=6,
                url=None, source_url=None, stock=False, license=None, credit=None, origin=None, description=None,
                slot_query=None, width=None, height=None, ids=None, note=None)
    base.update(kw)
    return argparse.Namespace(**base)


def test_photos_collect_business_and_stock_and_select(project, monkeypatch, tmp_path):
    mod = module()
    out = tmp_path / "r"
    out.mkdir()
    site = load(project, "site.json")
    site["images"] = [{"src": "https://lh3.googleusercontent.com/p/abc=s1600", "alt": "", "region": "profile",
                       "pages": [], "file": "images/abc.jpg"}]
    write_json(out / "site.json", site)
    write_json(out / "facts.json", load(project, "facts.json"))
    monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "k1")
    monkeypatch.setenv("PEXELS_API_KEY", "k2")
    monkeypatch.setattr(mod, "unsplash_search", fake_stock("unsplash"))
    monkeypatch.setattr(mod, "pexels_search", fake_stock("pexels"))
    assert mod.cmd_photos(photos_args(out, "collect")) == 0
    m = json.loads((out / "photos.json").read_text())
    assert m["industry"] == "beauty-salon" and "modern hair salon interior" in m["queries"]["hero"]
    assert "Mannheim" in m["queries"]["gallery"], "the place adds a local search"
    assert [p["rights"] for p in m["business"]] == ["consent_required"]
    assert m["business"][0]["source_url"].startswith("https://maps.google.com/")
    assert m["stock"] and all(p["license"]["name"] in ("Unsplash License", "Pexels License") for p in m["stock"])
    hero = next(p for p in m["stock"] if p["id"] == m["selection"]["hero"][0])
    assert hero["width"] > hero["height"] and "hair salon" in hero["query"]
    ids = [i for ids in m["selection"].values() for i in ids]
    assert len(ids) == len(set(ids)), "a photo fills one slot only"
    assert mod.check_photos(m) == []

    assert mod.cmd_photos(photos_args(out, "add", url="https://img.example.com/salon.jpg",
                                      source_url="https://www.instagram.com/salon.beispiel/",
                                      origin="Instagram")) == 0
    assert mod.cmd_photos(photos_args(out, "add", url="https://img.example.com/x.jpg", source_url="https://x.de/",
                                      stock=True, license=None)) == 2, "stock needs its license"
    assert mod.cmd_photos(photos_args(out, "consent")) == 2, "consent needs a note"
    assert mod.cmd_photos(photos_args(out, "consent", note="Inhaberin per E-Mail, 2026-12-05")) == 0
    m = json.loads((out / "photos.json").read_text())
    assert {p["rights"] for p in m["business"]} == {"consent_given"}
    assert m["selection"]["hero"][0].startswith("business-") or m["selection"]["intro"][0].startswith("business-"), \
        "the business's own photos win once the operator agreed"
    m["stock"][0]["license"] = {}
    assert any("free license" in e for e in mod.check_photos(m))


def test_plan_lists_photos_and_open_consent(project, tmp_path):
    copy = tmp_path / "p"
    (copy / ".onecommand/redesign").mkdir(parents=True)
    for name in ("site.json", "facts.json", "research.json"):
        (copy / ".onecommand/redesign" / name).write_text((project / ".onecommand/redesign" / name).read_text())
    write_json(copy / ".onecommand/redesign/photos.json",
               {"business": [{"id": "business-1", "kind": "business", "src": "https://lh3.googleusercontent.com/p/a",
                              "file": "images/salon-innen.jpg", "source_url": "https://maps.google.com/?cid=1",
                              "rights": "consent_required", "origin": "Google-Profil"}],
                "stock": [], "queries": {}, "selection": {"hero": ["business-1"]}})
    res = rd(copy, "plan")
    assert res.returncode == 0, res.stdout + res.stderr
    spec = json.loads((copy / ".onecommand/blueprint-spec.json").read_text())
    assert spec["redesign"]["photos"]["consent_open"] == ["business-1"]
    assert any("Einwilligung" in t and "1 Foto" in t for t in spec["to_verify"])
    assert "## Fotos" in (copy / ".onecommand/redesign/brief.md").read_text()
    write_json(copy / ".onecommand-spec.json", spec)
    (copy / "page.tsx").write_text('<img src="/images/salon-innen.jpg" />')
    res = rd(copy, "check", "--spec", ".onecommand-spec.json", "--project-dir", str(copy))
    assert "without the operator's consent" in res.stdout, res.stdout


def test_plan_connects_the_google_profile(project):
    spec = json.loads((project / ".onecommand/blueprint-spec.json").read_text())
    assert "google-profile" in spec["features"] and spec["module_features"]["google-profile"]
    crits = [c for c in spec["acceptance_criteria"] if c["feature"] == "google-profile"]
    assert len(crits) == 4 and all(c["source"].startswith("redesign:google-profile/") for c in crits)
    ids = [c["id"] for c in spec["acceptance_criteria"]]
    assert len(ids) == len(set(ids)), "the module's criteria continue the ids"
    assert "maps.google.com/?cid=" in crits[0]["expected"][1]
    g = spec["redesign"]["google_business_profile"]
    assert g["profile_known"] and g["oauth_scope"].endswith("business.manage")
    assert "Öffnungszeiten" in g["read_without_consent"] and g["after_owner_consent"]
    assert any("Places API" in i for i in spec["integrations"]["connectable"])
    assert "oauth-google-business-profile" in spec["production_dependencies"]
    assert any("freigeben" in t for t in spec["to_verify"])
    assert "## Anbindung Google-Profil" in (project / ".onecommand/redesign/brief.md").read_text()
    res = py("acceptance-report.py", "validate", "--spec", str(project / ".onecommand/blueprint-spec.json"))
    assert res.returncode == 0, res.stdout + res.stderr


def test_check_keeps_the_google_module_and_finds_leaked_keys(project, tmp_path):
    spec = json.loads((project / ".onecommand/blueprint-spec.json").read_text())
    built = tmp_path / "gbp"
    (built / ".onecommand").mkdir(parents=True)
    (built / ".onecommand/redesign").symlink_to(project / ".onecommand/redesign")
    spec["features"].remove("google-profile")
    spec_path = write_json(built / ".onecommand-spec.json", spec)
    res = rd(built, "check", "--spec", str(spec_path))
    assert res.returncode == 1 and "'google-profile' is missing" in res.stdout
    spec["features"].append("google-profile")
    write_json(spec_path, spec)
    (built / "google.ts").write_text('const secret = "GOCSPX-abcdefghijklmnopqrstuvwx1234";')
    res = rd(built, "check", "--spec", str(spec_path), "--project-dir", str(built))
    assert "OAuth client secret is in the code" in res.stdout, res.stdout


def test_review_findings_on_profile_parsing():
    mod = module()
    assert mod.tel_href("+49 (0)621 524324") == "tel:+49621524324"
    assert mod.tel_href("+49 0621 524324") == "tel:+49621524324"
    p = mod.profile_from_text("Studio 54\n4,8(12)\nFriseursalon\nsalon-beispiel.io\nSt.Ingbert\n")
    assert p["name"] == "Studio 54" and p["website"] == "https://salon-beispiel.io/"
    assert mod.profile_from_text("Salon X\nwww.salon-x.co.uk\n")["website"].startswith("https://www.salon-x.co.uk")
    assert mod.profile_from_text("Salon X\nfoto.jpg\nSt.Ingbert\n")["website"] == ""


def test_only_google_pages_are_rendered(monkeypatch):
    mod = module()
    assert not mod.renderable("http://127.0.0.1:8080/admin")
    assert not mod.renderable("https://salon-beispiel.de/")
    monkeypatch.setattr(mod, "public_host", lambda host: True)
    assert mod.renderable("https://www.google.com/maps/place/Salon/@49.1,8.4,17z")
    called = []
    monkeypatch.setattr(mod, "render_profile", lambda url, verbose: called.append(url))
    monkeypatch.setattr(mod, "resolve_google_link", lambda url, verbose: ("http://localhost:5000/x", [url]))
    monkeypatch.setattr(mod, "public_host", lambda host: False)
    with pytest.raises(SystemExit):
        mod.read_profile(SHARE, Path("."), False)
    assert called == [], "a private target behind a Google redirect is never opened"


def test_places_lookup_uses_the_parsed_place_id(monkeypatch):
    mod = module()
    seen = []

    class Resp:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return json.dumps(self.body).encode()

    def fake_open(req, timeout):
        seen.append((req.full_url, req.get_method()))
        return Resp({"id": "ChIJabc", "displayName": {"text": "Salon Beispiel"}, "rating": 4.7, "userRatingCount": 38})

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_open)
    prof = mod.places_api_profile("https://www.google.com/maps/...", {"place_id": "ChIJabc"}, "key", False)
    assert seen[0][0].startswith("https://places.googleapis.com/v1/places/ChIJabc") and seen[0][1] == "GET"
    assert prof["name"] == "Salon Beispiel" and prof["place_id"] == "ChIJabc"


def test_remote_business_photo_without_consent_is_caught(project, tmp_path):
    spec = json.loads((project / ".onecommand/blueprint-spec.json").read_text())
    built = tmp_path / "remote"
    (built / ".onecommand/redesign").mkdir(parents=True)
    for name in ("site.json", "research.json"):
        (built / ".onecommand/redesign" / name).write_text((project / ".onecommand/redesign" / name).read_text())
    write_json(built / ".onecommand/redesign/photos.json",
               {"business": [{"id": "business-9", "kind": "business", "src": "https://img.example.com/salon.jpg",
                              "source_url": "https://www.instagram.com/salon/", "rights": "consent_required"}],
                "stock": []})
    spec_path = write_json(built / ".onecommand-spec.json", spec)
    (built / "page.tsx").write_text('<img src="https://img.example.com/salon.jpg" />')
    res = rd(built, "check", "--spec", str(spec_path), "--project-dir", str(built))
    assert "business-9" in res.stdout and "without the operator's consent" in res.stdout, res.stdout
