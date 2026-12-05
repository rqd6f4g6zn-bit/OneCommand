"""hooks/design-review.py — packet for an independent reviewer, verdict computed by the script."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import py, write_json

KEYS = ["identity", "hierarchy", "typography", "spacing", "colour", "consistency", "content", "mobile", "polish", "distinct"]
SHOTS = ["001-admin-desktop-dashboard.png", "002-admin-mobile-dashboard.png"]


def project(tmp_path: Path, brief: bool = True) -> Path:
    tour = tmp_path / ".onecommand" / "tour"
    tour.mkdir(parents=True)
    for i, name in enumerate(SHOTS):
        (tour / name).write_bytes(b"\x89PNG" + bytes([i]))
    if brief:
        (tmp_path / ".onecommand" / "design.md").write_text("Personality: calm, exact, established")
    return tmp_path


def dr(root: Path, *args: str):
    return py("design-review.py", "--project-dir", str(root), *args)


def result(scores: dict[str, int] | None = None, **over) -> dict:
    scores = {**{k: 3 for k in KEYS}, **(scores or {})}
    items = {k: {"score": v, "evidence": "Headings use the serif of the brief, tables are aligned.",
                 "screenshots": [SHOTS[1] if k == "mobile" else SHOTS[0]],
                 "fix": "Increase the table header to 14 px sentence case." if v <= 2 else ""} for k, v in scores.items()}
    return {"reviewer": "independent", "screenshots_seen": SHOTS, "items": items,
            "improvements": ["Stronger page titles", "Tinted neutrals", "Denser tables on desktop"], **over}


def write_result(root: Path, data: dict) -> None:
    write_json(root / ".onecommand" / "design-review" / "result.json", data)


def verdict(root: Path) -> dict:
    return json.loads((root / ".onecommand" / "design-review" / "verdict.json").read_text())


def test_prepare_writes_a_self_contained_packet(tmp_path):
    root = project(tmp_path)
    out = dr(root, "prepare")
    assert out.returncode == 0 and "fresh general-purpose subagent" in out.stdout
    packet = (root / ".onecommand" / "design-review" / "packet.md").read_text()
    assert "Do not open the source code" in packet and "calm, exact, established" in packet
    assert all(name in packet for name in SHOTS) and all(f"`{k}`" in packet for k in KEYS)
    assert dr(root, "status").returncode == 1 and dr(root, "check").returncode == 1  # nothing reviewed yet


def test_no_screenshots_and_no_brief(tmp_path):
    assert dr(tmp_path, "prepare").returncode == 1
    root = project(tmp_path / "p", brief=False)
    dr(root, "prepare")
    assert "caps `identity` at 1" in (root / ".onecommand" / "design-review" / "packet.md").read_text()


def test_a_good_review_passes_and_the_script_computes_the_score(tmp_path):
    root = project(tmp_path)
    dr(root, "prepare")
    write_result(root, result({"mobile": 2}, score=100, passed=True))  # a total written by the reviewer is ignored
    out = dr(root, "check")
    assert out.returncode == 0, out.stdout
    v = verdict(root)
    assert v["passed"] and v["score"] == 72 and [f["item"] for f in v["findings"]] == ["mobile"]
    assert "PASSED — 72/100" in out.stdout and dr(root, "status").returncode == 0
    assert "Largest improvements" in (root / ".onecommand" / "design-review" / "review.md").read_text()


def test_low_score_or_a_broken_item_blocks(tmp_path):
    root = project(tmp_path)
    dr(root, "prepare")
    write_result(root, result({k: 2 for k in KEYS}))
    out = dr(root, "check")
    assert out.returncode == 1 and "50/100 is below the bar of 70" in out.stdout
    write_result(root, result({"typography": 1}))
    out = dr(root, "check")
    assert out.returncode == 1 and "item(s) scored 0–1: typography" in out.stdout and verdict(root)["score"] == 70
    assert dr(root, "check", "--min-score", "40").returncode == 1  # a broken item blocks at any bar


def test_rubber_stamps_and_sloppy_reviews_are_sent_back(tmp_path):
    root = project(tmp_path)
    dr(root, "prepare")
    write_result(root, result({k: 4 for k in KEYS}))
    assert "every item scored 4" in dr(root, "check").stdout
    sloppy = result({"spacing": 2})
    sloppy["screenshots_seen"] = SHOTS[:1]
    sloppy["items"]["hierarchy"]["evidence"] = "fine"
    sloppy["items"]["spacing"]["fix"] = ""
    sloppy["items"]["mobile"]["screenshots"] = [SHOTS[0]]
    sloppy["items"]["colour"]["screenshots"] = ["nope.png"]
    sloppy["improvements"] = ["one"]
    write_result(root, sloppy)
    out = dr(root, "check")
    assert out.returncode == 1 and not verdict(root)["valid"]
    for expected in ("1 screenshot(s) not reviewed", "hierarchy: evidence too short", "spacing: a score of 2 needs a concrete fix",
                     "mobile: base the phone score on a phone screenshot", "unknown: nope.png", "name three improvements"):
        assert expected in out.stdout, expected


def test_a_review_of_old_screenshots_does_not_count(tmp_path):
    root = project(tmp_path)
    dr(root, "prepare")
    write_result(root, result())
    assert dr(root, "check").returncode == 0
    (root / ".onecommand" / "tour" / SHOTS[0]).write_bytes(b"\x89PNG-new")  # the tour ran again
    assert "have not been reviewed" in dr(root, "status").stdout
    assert "screenshots changed" in dr(root, "check").stdout
    out = dr(root, "prepare")
    assert "it was discarded" in out.stdout and not (root / ".onecommand" / "design-review" / "result.json").exists()
