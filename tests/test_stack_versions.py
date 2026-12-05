"""hooks/stack-versions.py — one pinned toolchain list; instructions must agree with it."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import HOOKS, REPO, py


def test_plugin_instructions_match_the_pinned_list():
    out = py("stack-versions.py", "check")
    assert out.returncode == 0, out.stdout


def test_latest_retired_packages_and_other_versions_are_reported(tmp_path: Path):
    (tmp_path / "agents").mkdir()
    (tmp_path / "skills" / "x").mkdir(parents=True)
    (tmp_path / "skills" / "emil" / "guides" / "g").mkdir(parents=True)
    (tmp_path / "commands").mkdir()
    (tmp_path / "agents" / "a.md").write_text("npx create-next-app@latest .\nnpx shadcn-ui@latest init\nnpx shadcn@3 add button\n")
    (tmp_path / "skills" / "x" / "SKILL.md").write_text("FROM node:20-alpine AS base\n    node-version: '20'\nnpx shadcn-ui add card\n")
    (tmp_path / "skills" / "emil" / "guides" / "g" / "GUIDE.md").write_text("npx something@latest\n")  # vendored: untouched
    (tmp_path / "commands" / "c.md").write_text("npx create-next-app@16 . && npx shadcn@4 init\nFROM node:24-alpine\n")
    out = py("stack-versions.py", "check", "--root", str(tmp_path))
    assert out.returncode == 1
    for expected in ("agents/a.md:1: create-next-app@latest", "use create-next-app@16", "agents/a.md:2: shadcn-ui@latest",
                     "agents/a.md:3: shadcn@3 — the pinned version is 4", "skills/x/SKILL.md:1: node:20-alpine",
                     "node-version 20 — the pinned major is 24", "skills/x/SKILL.md:3: shadcn-ui is retired"):
        assert expected in out.stdout, expected
    assert "emil" not in out.stdout and "commands/c.md" not in out.stdout


def test_show_prints_the_list_and_an_old_list_warns(tmp_path: Path):
    out = py("stack-versions.py", "show")
    data = json.loads((HOOKS / "stack-versions.json").read_text())
    assert f"Node {data['node']['major']}" in out.stdout and "never @latest" in out.stdout
    assert json.loads(py("stack-versions.py", "show", "--json").stdout) == data
    warn = py("stack-versions.py", "check", "--max-age-days", "-1")
    assert warn.returncode == 0 and "last reviewed" in warn.stdout
    assert (REPO / "orchestrator" / "integration.md").read_text().count(data["node"]["docker_image"]) == 1
