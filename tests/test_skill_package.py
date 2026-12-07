from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "skills" / "organelle-trace-core"
SKILL_MD = SKILL_DIR / "SKILL.md"


def _split_frontmatter(text: str) -> tuple[dict, str]:
    lines = text.splitlines()
    assert lines[0].strip() == "---", "SKILL.md must start with a --- frontmatter line"
    end = next(
        index for index in range(1, len(lines)) if lines[index].strip() == "---"
    )
    meta = yaml.safe_load("\n".join(lines[1:end])) or {}
    return meta, "\n".join(lines[end + 1 :])


def test_skill_frontmatter_is_valid() -> None:
    meta, body = _split_frontmatter(SKILL_MD.read_text(encoding="utf-8"))

    assert meta["name"] == SKILL_DIR.name
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", meta["name"])
    assert 40 <= len(meta["description"]) <= 1024
    # The description is what a loader shows before the skill is loaded, so it
    # has to name the triggers rather than describe the implementation.
    for trigger in ("fluorescence", "TIFF", "Cellpose"):
        assert trigger.lower() in meta["description"].lower()
    assert meta.get("license")
    assert body.strip()


def test_skill_references_exist() -> None:
    body = SKILL_MD.read_text(encoding="utf-8")
    referenced = set(re.findall(r"(?:references|scripts)/[A-Za-z0-9_.-]+", body))
    assert referenced, "SKILL.md should point at its reference files"
    missing = [name for name in referenced if not (SKILL_DIR / name).is_file()]
    assert not missing, f"SKILL.md references missing files: {missing}"


def test_skill_scripts_compile() -> None:
    scripts = sorted((SKILL_DIR / "scripts").glob("*.py"))
    assert scripts, "the skill should ship at least one helper script"
    for script in scripts:
        ast.parse(script.read_text(encoding="utf-8"), filename=str(script))


def test_check_ready_script_reports_json() -> None:
    script = SKILL_DIR / "scripts" / "check_ready.py"
    completed = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=ROOT,
    )
    report = json.loads(completed.stdout)
    assert "python" in report
    assert "packages" in report
    assert "ready" in report
    assert completed.returncode in (0, 1)


def test_summarize_outputs_requires_an_argument() -> None:
    script = SKILL_DIR / "scripts" / "summarize_outputs.py"
    completed = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=ROOT,
    )
    assert completed.returncode == 2
