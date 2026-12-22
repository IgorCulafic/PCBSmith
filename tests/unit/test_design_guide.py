"""The design guide and its part sheet must stay usable: current facts, links that exist."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs" / "how-to-design-a-pcb.md"


def _part_facts():
    spec = importlib.util.spec_from_file_location("part_facts", ROOT / "tools" / "part_facts.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_part_sheet_matches_the_cards():
    assert (ROOT / "docs" / "part-facts.md").read_text(encoding="utf-8") == _part_facts().render()


def test_part_sheet_lists_every_pin(tmp_path):
    source = json.loads((ROOT / "ai_assets/components/AO3400A.json").read_text(encoding="utf-8"))
    source["pins"][0]["note"] = "a | b"
    source["support_status"] = "draft"
    (tmp_path / "x.json").write_text(json.dumps(source), encoding="utf-8")
    text = _part_facts().render(tmp_path)
    assert "| 1 | G | required | a / b |" in text
    assert "| 2 | S |" in text and "| 3 | D |" in text
    assert "Confirm before use" in text


PAGES = sorted((ROOT / "docs" / "design-guide").glob("*.md"))


def _anchors(text: str) -> set[str]:
    return {
        re.sub(r"[^\w\- ]", "", line.lstrip("# ").lower()).strip().replace(" ", "-")
        for line in text.splitlines()
        if line.startswith("#")
    }


@pytest.mark.parametrize("page", [GUIDE, *PAGES], ids=lambda p: p.stem)
def test_guide_links_and_anchors_exist(page):
    targets = re.findall(r"\]\(([^)]+)\)", page.read_text(encoding="utf-8"))
    assert targets
    for target in (t for t in targets if not t.startswith("http")):
        name, _, anchor = target.partition("#")
        file = (page.parent / name).resolve() if name else page
        assert file.exists(), target
        if anchor:
            assert anchor in _anchors(file.read_text(encoding="utf-8")), target


def test_every_detail_page_is_reachable_and_the_core_stays_short():
    core = GUIDE.read_text(encoding="utf-8")
    assert len(PAGES) > 20
    for page in PAGES:
        assert f"design-guide/{page.name})" in core, page.name
    assert len(core.split()) < 2500
