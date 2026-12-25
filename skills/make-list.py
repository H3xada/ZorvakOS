#!/usr/bin/env python3
"""Writes index.json, the list that the skill store shows. Run it after every change of a skill here."""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "agentd/src"))

from agentd import skill_files  # noqa: E402

entries = []
for folder in sorted(f.parent for f in HERE.glob("*/SKILL.md")):
    skill = skill_files.read_folder(folder)
    if skill.name != folder.name or not skill.license:
        sys.exit(f"{folder.name}: the folder must have the skill's name, and SKILL.md must name a license")
    entries.append({"name": skill.name, "description": skill.description, "author": skill.author,
                    "version": skill.version, "license": skill.license, "level": skill_files.level(skill),
                    "runs_by_itself": bool(skill.steps), "digest": skill.digest, "files": sorted(skill.files)})  # fmt: skip
(HERE / "index.json").write_text(json.dumps({"skills": entries}, ensure_ascii=False, indent=1) + "\n")
print(f"{len(entries)} skills")
