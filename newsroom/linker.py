"""Link a news article to TASE-listed companies and sectors (directly or indirectly)."""
from __future__ import annotations
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .models import Article, Link
from .universe import Universe, norm


@dataclass
class Taxonomy:
    sectors: dict[str, tuple[str, str]]                  # id -> (en, he)
    keywords: list[tuple[str, re.Pattern]]               # sector id, regex
    macro: list[tuple[str, re.Pattern, list[str], str]]  # name, regex, sector ids, reason


def _keyword_regex(p: str) -> re.Pattern:
    """Plain keywords match at a word start only (so 'מזון' is not found inside 'אמזון', nor 'תרופ' in
    'אנתרופיק'); Hebrew allows attached prefixes (ה/ב/ל/מ/ו/ש/כ) and any ending. Patterns containing
    regex syntax are used as written."""
    if any(c in p for c in "\\|[(?"):
        return re.compile(p, re.I)
    n = re.escape(norm(p))
    if "א" <= n[0] <= "ת":
        return re.compile(f"(?<![א-ת])[והבלמשכ]{{0,2}}{n}")
    return re.compile(f"(?<![a-z0-9]){n}", re.I)


def load_taxonomy(path: str | Path) -> Taxonomy:
    with open(path, encoding="utf-8") as f:
        d = yaml.safe_load(f)
    sectors = {k: (v["en"], v.get("he", "")) for k, v in d["sectors"].items()}
    kws = []
    for sid, pats in d.get("keywords", {}).items():
        if sid not in sectors:
            raise ValueError(f"sectors.yaml: unknown sector id {sid!r} under keywords")
        kws += [(sid, _keyword_regex(p)) for p in pats]
    macro = []
    for m in d.get("macro", []):
        bad = [s for s in m["sectors"] if s not in sectors]
        if bad:
            raise ValueError(f"sectors.yaml: unknown sector ids {bad} in macro rule {m['name']!r}")
        macro.append((m["name"], re.compile(m["pattern"], re.I), m["sectors"], m["reason"]))
    return Taxonomy(sectors, kws, macro)


class Linker:
    def __init__(self, universe: Universe, taxonomy: Taxonomy):
        self.u = universe
        self.t = taxonomy

    def link(self, a: Article) -> list[Link]:
        text = f"{a.title}. {a.summary}"
        low = norm(text)
        links: dict[tuple[str, str], Link] = {}

        def put(kind: str, id_: str, name: str, relation: str, reason: str) -> None:
            key = (kind, id_)
            old = links.get(key)
            if old is None or (old.relation == "indirect" and relation == "direct"):
                links[key] = Link(kind, id_, name, relation, reason)

        def cname(cid: str) -> str:
            return self.u.companies[cid].name_en

        direct: dict[str, str] = {}
        for cid, alias in self.u.match(text):
            where = "title" if norm(alias) in norm(a.title) else "summary"
            direct[cid] = f"named in {where} ('{alias}')"
        if a.issuer and (cid := self.u.resolve(a.issuer)):
            direct.setdefault(cid, "issuer of a TASE offering")

        for cid, why in direct.items():
            c = self.u.companies[cid]
            put("company", cid, c.name_en, "direct", why)
            if c.sector_id:
                put("sector", c.sector_id, self.t.sectors.get(c.sector_id, (c.sector_id, ""))[0], "direct",
                    f"sector of {c.name_en}" + (" (inferred from name)" if c.origin == "tase_api" else ""))
            if c.parent_id and c.parent_id in self.u.companies:
                put("company", c.parent_id, cname(c.parent_id), "indirect", f"holds/controls {c.name_en}")
            for child in self.u.children(cid):
                put("company", child, cname(child), "indirect", f"held/controlled by {c.name_en}")

        for sid, rx in self.t.keywords:
            if (m := rx.search(low)):
                put("sector", sid, self.t.sectors[sid][0], "direct", f"sector keyword '{m.group(0)}'")
        for name, rx, sids, reason in self.t.macro:
            if rx.search(low):
                for sid in sids:
                    put("sector", sid, self.t.sectors[sid][0], "indirect", f"{name}: {reason}")
        return list(links.values())
