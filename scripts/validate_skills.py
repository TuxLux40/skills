#!/usr/bin/env python3
"""Validate the skills repository. Exit code 1 on any problem.

Checks: SKILL.md frontmatter (name, description), folder == frontmatter name,
nested plugin/marketplace names, JSON syntax, folder list == README table ==
skills.sh.json, description length <= 1024, no obvious secrets.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "skills"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MAX_DESC = 1024
SECRET_RES = [
    re.compile(r"ghp_[A-Za-z0-9]{30,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile("der" + r"oliver\.me", re.I),
]
errors: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)


def frontmatter(path: Path) -> dict | None:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        err(f"{path.relative_to(ROOT)}: missing YAML frontmatter")
        return None
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError as e:
        err(f"{path.relative_to(ROOT)}: invalid YAML frontmatter: {e}")
        return None
    return data if isinstance(data, dict) else None


folders = sorted(p.name for p in SKILLS.iterdir() if p.is_dir())

for name in folders:
    skill_md = SKILLS / name / "SKILL.md"
    if not skill_md.exists():
        err(f"skills/{name}: SKILL.md missing")
        continue
    fm = frontmatter(skill_md)
    if fm is None:
        continue
    fm_name, desc = fm.get("name"), fm.get("description")
    if not fm_name:
        err(f"skills/{name}/SKILL.md: frontmatter 'name' missing")
    else:
        if fm_name != name:
            err(f"skills/{name}/SKILL.md: name '{fm_name}' != folder '{name}'")
        if not NAME_RE.match(str(fm_name)):
            err(f"skills/{name}/SKILL.md: name '{fm_name}' must be lowercase letters, digits, hyphens")
    if not desc or not str(desc).strip():
        err(f"skills/{name}/SKILL.md: frontmatter 'description' missing or empty")
    elif len(str(desc)) > MAX_DESC:
        err(f"skills/{name}/SKILL.md: description is {len(str(desc))} chars (max {MAX_DESC})")
    if not (SKILLS / name / "README.md").exists():
        err(f"skills/{name}: README.md missing")
    # nested plugin manifests must carry the folder name
    for manifest in (SKILLS / name).glob(".claude-plugin/*.json"):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue  # reported by the JSON syntax check
        names = [data.get("name")] + [p.get("name") for p in data.get("plugins", [])]
        for n in names:
            if n and n != name:
                err(f"{manifest.relative_to(ROOT)}: name '{n}' != folder '{name}'")

# JSON syntax (skip dependency and VCS dirs)
for jf in ROOT.rglob("*.json"):
    rel = jf.relative_to(ROOT)
    if any(part in {".git", "node_modules", ".venv"} for part in rel.parts):
        continue
    try:
        json.loads(jf.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        err(f"{rel}: invalid JSON: {e}")

# catalogs
readme = (ROOT / "README.md").read_text(encoding="utf-8")
listed = set(re.findall(r"^\| \[([a-z0-9-]+)\]\(skills/\1\)", readme, re.M))
if listed != set(folders):
    err(f"README table != folders: missing {sorted(set(folders) - listed)}, extra {sorted(listed - set(folders))}")
sh = json.loads((ROOT / "skills.sh.json").read_text(encoding="utf-8"))
grouped = [s for g in sh.get("groupings", []) for s in g.get("skills", [])]
if set(grouped) != set(folders):
    err(f"skills.sh.json != folders: missing {sorted(set(folders) - set(grouped))}, extra {sorted(set(grouped) - set(folders))}")
if len(grouped) != len(set(grouped)):
    err("skills.sh.json lists a skill more than once")

# root manifests share one plugin name
root_names = set()
for mf in ["plugin.json", "marketplace.json"]:
    for d in [".claude-plugin", ".codex-plugin", ".cursor-plugin", ".grok-plugin"]:
        f = ROOT / d / mf
        if f.exists():
            data = json.loads(f.read_text(encoding="utf-8"))
            root_names.add(data.get("name"))
if len(root_names) > 1:
    err(f"root manifests disagree on plugin name: {sorted(map(str, root_names))}")

# secrets / personal data
for f in ROOT.rglob("*"):
    rel = f.relative_to(ROOT)
    if not f.is_file() or any(p in {".git", "node_modules", ".venv"} for p in rel.parts) or f.name == "uv.lock":
        continue
    if rel.as_posix() == "scripts/validate_skills.py":
        continue
    try:
        text = f.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        continue
    for rx in SECRET_RES:
        for m in rx.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            err(f"{rel}:{line}: matches forbidden pattern ({rx.pattern[:20]}...)")

if errors:
    print(f"{len(errors)} problem(s):")
    for e in errors:
        print(" -", e)
    sys.exit(1)
print(f"OK: {len(folders)} skills validated")
