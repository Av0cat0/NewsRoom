"""The README lists the whole AI toolkit, and every skill follows the format Claude Code needs to find it."""
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
CLAUDE = ROOT / ".claude"
SECTION = (ROOT / "README.md").read_text(encoding="utf-8").split("## AI harness and toolkit\n")[1].split("\n## ")[0]
SKILLS = sorted(p for p in (CLAUDE / "skills").iterdir() if p.is_dir())


def parts() -> list[str]:
    """What must be named in the README section, found on disk."""
    found = [f"/{p.name}" for p in SKILLS]
    found += [p.stem for kind in ("agents", "commands") for p in (CLAUDE / kind).rglob("*.md")]
    found += [p.name for p in (ROOT / ".github" / "workflows").glob("*.y*ml")]
    settings = CLAUDE / "settings.json"
    if settings.exists():
        found += list(json.loads(settings.read_text(encoding="utf-8")).get("hooks", {}))
    if (ROOT / ".mcp.json").exists():
        found += list(json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8")).get("mcpServers", {}))
    return found


@pytest.mark.parametrize("name", parts())
def test_the_readme_lists_it(name):
    assert f"`{name}`" in SECTION or f"[{name}]" in SECTION, f"Add {name} to 'AI harness and toolkit' in README.md"


def test_the_readme_lists_nothing_that_is_gone():
    links = re.findall(r"\]\(([^)#]+)\)", SECTION)
    assert links and [x for x in links if not (ROOT / x).exists()] == []
    assert {x for x in re.findall(r"`/([a-z-]+)`", SECTION)} - {"code-review"} == {p.name for p in SKILLS}


def test_the_diagram_shows_the_written_steps():
    steps = re.findall(r"^(\d+)\. \*\*(.+?)\.\*\*", (ROOT / "docs" / "SDLC.md").read_text(encoding="utf-8"), re.M)
    drawn = re.findall(r">(\d+)\. ([^<]+)</text>", (ROOT / "docs" / "sdlc.svg").read_text(encoding="utf-8"))
    assert steps and drawn == steps, "Steps changed in docs/SDLC.md: change docs/sdlc.svg too"


@pytest.mark.parametrize("folder", SKILLS, ids=lambda p: p.name)
def test_skill_format(folder):
    assert "SKILL.md" in [p.name for p in folder.iterdir()] and not (folder / "README.md").exists()
    text = (folder / "SKILL.md").read_text(encoding="utf-8")
    _, head, body = text.split("---\n", 2)
    meta = yaml.safe_load(head)
    assert meta["name"] == folder.name and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", folder.name)
    assert not re.search("claude|anthropic", folder.name)
    assert 50 < len(meta["description"]) < 1024 and "Use when" in meta["description"] and not re.search("[<>]", head)
    assert len(body.split()) < 5000
    linked = re.findall(r"\]\(([^):#]+)\)", body) + re.findall(r"\$\{CLAUDE_SKILL_DIR\}/([\w./-]+\w)", body)
    assert [x for x in linked if not (folder / x).exists()] == []
    texts = body + "".join(p.read_text(encoding="utf-8") for p in folder.glob("reference*/*.md"))
    unlinked = [p.name for p in (folder / "assets").glob("*.*") if p.name not in texts]
    unlinked += [p.name for kind in ("reference", "references", "scripts") for p in (folder / kind).glob("*.*") if p.name not in body]
    assert unlinked == []                # a file the skill never mentions is never read
