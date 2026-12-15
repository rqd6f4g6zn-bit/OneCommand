#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-UrbanHolding-Proprietary
# Copyright (c) 2026 Urban Holding UG. All rights reserved. No AI training or TDM (Sec. 44b UrhG); see LICENSE.
"""OneCommand stack versions — one list of pinned versions instead of "@latest" in every prompt.

Two builds of the same prompt should start from the same toolchain. Instructions that said
`create-next-app@latest` or named a deprecated package (`shadcn-ui`) gave every build whatever was
newest that day, and a Dockerfile that named Node 20 kept doing so after its end of life.
`hooks/stack-versions.json` is the single list; agents and skills quote it, and this script
checks that they still agree.

Subcommands
-----------
show     Print the pinned versions (for a prompt or a human). `--json` prints the raw file.
check    Offline: every `npx <package>@<version>`, Docker image and CI Node version in the plugin's
         instructions matches the list; no "@latest"; no retired package. Warns when the list is
         older than --max-age-days (default 180).
         --online additionally asks the npm registry and nodejs.org whether a newer major or a
         newer Node LTS exists and whether the pinned Node line is past its end of life.

Exit codes: 0 ok · 1 mismatch or outdated · 2 usage or input error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
VERSIONS = Path(__file__).resolve().parent / "stack-versions.json"
SCAN_DIRS = ("agents", "commands", "orchestrator", "skills")
# Third-party skill texts shipped unchanged (see their LICENSE files) are not rewritten.
VENDORED = ("skills/emil/guides", "skills/unslop")
NPX = re.compile(r"\bnpx\s+(?:--yes\s+|-y\s+)?((?:@[\w.-]+/)?[\w.-]+)@([\w.^~-]+)")
LATEST = re.compile(r"((?:@[\w.-]+/)?[\w.-]+)@latest\b")
NODE_IMAGE = re.compile(r"\bFROM\s+(node:[\w.-]+)")
NODE_CI = re.compile(r"node-version:\s*['\"]?(\d+)")


def load() -> dict[str, Any]:
    try:
        return json.loads(VERSIONS.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"[stack-versions] cannot read {VERSIONS}: {exc}") from None


def instruction_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for d in SCAN_DIRS:
        for p in sorted((root / d).rglob("*.md")):
            rel = p.relative_to(root).as_posix()
            if not rel.startswith(VENDORED):
                out.append(p)
    return out


def check_offline(root: Path, data: dict[str, Any], max_age_days: int) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    packages: dict[str, str] = data.get("packages") or {}
    retired: dict[str, str] = data.get("retired") or {}
    node = data.get("node") or {}
    for path in instruction_files(root):
        rel = path.relative_to(root).as_posix()
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            where = f"{rel}:{number}"
            for m in LATEST.finditer(line):
                pinned = packages.get(m.group(1))
                hint = f"use {m.group(1)}@{pinned}" if pinned else "add the package to hooks/stack-versions.json and pin it"
                errors.append(f"{where}: {m.group(0)} — builds must not depend on the day they run; {hint}")
            for m in NPX.finditer(line):
                name, version = m.group(1), m.group(2)
                if version == "latest":
                    continue
                if name in retired:
                    errors.append(f"{where}: {name} is retired — {retired[name]}")
                elif name in packages and version != packages[name]:
                    errors.append(f"{where}: {name}@{version} — the pinned version is {packages[name]}")
            for name, why in retired.items():
                if re.search(rf"\bnpx\s+{re.escape(name)}(?![\w-])", line) and f"{name}@" not in line:
                    errors.append(f"{where}: {name} is retired — {why}")
            for m in NODE_IMAGE.finditer(line):
                if m.group(1) != node.get("docker_image"):
                    errors.append(f"{where}: {m.group(1)} — the pinned image is {node.get('docker_image')}")
            for m in NODE_CI.finditer(line):
                if int(m.group(1)) != node.get("major"):
                    errors.append(f"{where}: node-version {m.group(1)} — the pinned major is {node.get('major')}")
    try:
        age = (date.today() - date.fromisoformat(str(data.get("updated")))).days
        if age > max_age_days:
            warnings.append(f"the list was last reviewed {age} days ago ({data.get('updated')}) — run "
                            f"'stack-versions.py check --online' and update hooks/stack-versions.json")
    except ValueError:
        errors.append("stack-versions.json: 'updated' must be an ISO date (YYYY-MM-DD)")
    return errors, warnings


def fetch_json(url: str, timeout: int = 15) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "onecommand-stack-versions", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 — fixed https hosts
        return json.loads(resp.read().decode("utf-8"))


def check_online(data: dict[str, Any]) -> tuple[list[str], list[str]]:
    outdated: list[str] = []
    notes: list[str] = []
    for name, pinned in (data.get("packages") or {}).items():
        try:
            latest = str(fetch_json(f"https://registry.npmjs.org/{name.replace('/', '%2F')}/latest")["version"])
        except Exception as exc:  # noqa: BLE001 — network, proxy, registry: all mean "could not check"
            notes.append(f"{name}: could not check ({exc})")
            continue
        if latest.split(".")[0] != str(pinned).split(".")[0]:
            outdated.append(f"{name}: pinned {pinned}, latest is {latest} — test a build with the new major, then update the list")
    node = data.get("node") or {}
    try:
        schedule = fetch_json("https://raw.githubusercontent.com/nodejs/Release/main/schedule.json")
        line = schedule.get(f"v{node.get('major')}") or {}
        end = line.get("end")
        if end and date.fromisoformat(end) <= date.today():
            outdated.append(f"Node {node.get('major')} reached its end of life on {end} — move to the current LTS")
        elif end and (date.fromisoformat(end) - date.today()).days < 120:
            notes.append(f"Node {node.get('major')} reaches its end of life on {end}")
        lts = [int(k[1:]) for k, v in schedule.items() if k[1:].isdigit() and v.get("lts")
               and date.fromisoformat(v["lts"]) <= date.today() and date.fromisoformat(v["end"]) > date.today()]
        if lts and max(lts) > int(node.get("major") or 0):
            notes.append(f"a newer Node LTS exists: {max(lts)} (pinned: {node.get('major')})")
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Node release schedule: could not check ({exc})")
    return outdated, notes


def cmd_show(args: argparse.Namespace) -> int:
    data = load()
    if args.json:
        print(json.dumps(data, indent=2))
        return 0
    node = data.get("node") or {}
    print(f"OneCommand stack versions (reviewed {data.get('updated')}) — use exactly these, never @latest:")
    print(f"  Node {node.get('major')} · Docker image {node.get('docker_image')} · database image {data.get('postgres_image')}")
    for name, version in (data.get("packages") or {}).items():
        print(f"  npx {name}@{version}")
    for name, why in (data.get("retired") or {}).items():
        print(f"  never: {name} — {why}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    data = load()
    errors, warnings = check_offline(Path(args.root).resolve(), data, args.max_age_days)
    notes: list[str] = []
    if args.online:
        outdated, notes = check_online(data)
        errors += outdated
    for n in notes:
        print(f"  · {n}")
    for w in warnings:
        print(f"  ⚠ {w}")
    for e in errors:
        print(f"  ✗ {e}")
    if errors:
        print(f"[stack-versions] {len(errors)} problem(s) — hooks/stack-versions.json is the single list; "
              f"instructions quote it")
        return 1
    print(f"[stack-versions] OK — instructions match the pinned list ({datetime.now().date().isoformat()})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("show", help="print the pinned versions")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_show)
    p = sub.add_parser("check", help="instructions agree with the list; --online: is the list still current?")
    p.add_argument("--root", default=str(ROOT), help="plugin checkout to check")
    p.add_argument("--online", action="store_true", help="ask the npm registry and the Node release schedule")
    p.add_argument("--max-age-days", type=int, default=180)
    p.set_defaults(func=cmd_check)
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
