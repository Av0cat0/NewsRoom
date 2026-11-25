"""Build the single update email: what is new this poll + a 24h report grouped by sector."""
from __future__ import annotations
import html
from collections import defaultdict

from .storage import tokens

LABELS = {
    "exit_acquisition": "EXIT/M&A", "ipo": "IPO", "public_offering": "OFFERING", "funding_round": "FUNDING",
    "market_entry": "MARKET ENTRY", "phase_change": "PHASE CHANGE", "distress": "DISTRESS", "vc_fund": "VC FUND",
    "general_news": "NEWS",
}


def _pts(r) -> int:
    """Score on the 1-100 scale (databases from before it store a REAL, so round)."""
    return round(r["score"] or 0)


def _money(v):
    if not v:
        return ""
    return f"${v / 1e9:.1f}B" if v >= 1e9 else f"${v / 1e6:.0f}M"


def cluster(rows, ents: dict, threshold: float = 0.55):
    """Group near-identical headlines (same story, several outlets) -> [(lead_row, [other_rows])].
    Headlines naming different companies are never merged, however similar their wording."""
    def companies(r):
        return {c["name"] for c in ents[r["uid"]]["companies"] if c["relation"] == "direct"}

    groups: list[tuple[dict, set[str], set[str], list]] = []
    for r in rows:  # rows arrive best-score-first, so the lead is the strongest version
        t, cs = tokens(r["title"]), companies(r)
        for lead, lt, lcs, others in groups:
            if t and lt and len(t & lt) / len(t | lt) >= threshold and not (cs and lcs and not (cs & lcs)):
                others.append(r)
                break
        else:
            groups.append((r, t, cs, []))
    return [(lead, others) for lead, _t, _c, others in groups]


def _tags(ents: dict) -> tuple[str, str]:
    """(companies text, sectors text) with indirect links marked."""
    def fmt(items):
        return ", ".join(i["name"] + ("" if i["relation"] == "direct" else " (indirect)") for i in items)
    return fmt(ents["companies"]), fmt(ents["sectors"])


def _primary_sector(ents: dict) -> str:
    direct = [s["name"] for s in ents["sectors"] if s["relation"] == "direct"]
    return (direct or [s["name"] for s in ents["sectors"]] or ["Other market news (no TASE link)"])[0]


def _why_lines(ents: dict) -> list[str]:
    return [f"{i['name']} [{i['relation']}]: {i['reason']}" for i in ents["companies"] + ents["sectors"]
            if i["relation"] == "indirect"][:3]


def build_update(new_rows, report_rows, ents: dict, report_hours: int = 24) -> tuple[str, str, str]:
    """-> (subject, plain text, html)."""
    new_clusters = cluster(new_rows, ents)
    lead = new_clusters[0][0]
    top_companies = [c["name"] for c in ents[lead["uid"]]["companies"] if c["relation"] == "direct"][:2]
    subject = f"NewsRoom: {len(new_clusters)} new" + (f" - {', '.join(top_companies)}" if top_companies else "") \
        + f" - {lead['title'][:80]}"

    text, body = [f"NEW IN THE LAST POLL ({len(new_clusters)})", ""], ["<h2 style='margin:0 0 8px'>New this poll</h2>"]
    for r, others in new_clusters:
        e = ents[r["uid"]]
        comp, sect = _tags(e)
        label, amt = LABELS.get(r["event_type"], r["event_type"]), _money(r["amount_usd"])
        extra = f" (+{len(others)} more outlet{'s' if len(others) > 1 else ''})" if others else ""
        text += [f"[{label}] {r['title']}{extra}", f"  score {_pts(r)}/100 | {r['source']}" + (f" | {amt}" if amt else ""),
                 f"  Companies: {comp or '-'}", f"  Sectors: {sect or '-'}", *[f"  ~ {w}" for w in _why_lines(e)],
                 f"  {r['url']}", ""]
        body.append(
            f"<div style='margin:0 0 14px'><b>[{label}]</b> <a href='{html.escape(r['url'])}'>{html.escape(r['title'])}</a>"
            f"{html.escape(extra)}<br><small>score {_pts(r)}/100 &middot; {html.escape(r['source'])}"
            f"{' &middot; ' + amt if amt else ''}<br>Companies: {html.escape(comp or '-')}<br>Sectors: {html.escape(sect or '-')}"
            + "".join(f"<br><i>{html.escape(w)}</i>" for w in _why_lines(e)) + "</small></div>")

    # ---- 24h report, grouped by primary sector -----------------------------------------------
    by_sector: dict[str, list] = defaultdict(list)
    for r in report_rows:
        by_sector[_primary_sector(ents[r["uid"]])].append(r)
    order = sorted(by_sector, key=lambda s: -sum(x["score"] or 0 for x in by_sector[s]))
    total = sum(len(cluster(by_sector[s], ents)) for s in order)
    text += ["=" * 60, f"LAST {report_hours} HOURS - {total} stories across {len(order)} sectors", ""]
    body.append(f"<hr><h2 style='margin:16px 0 4px'>Last {report_hours} hours</h2>"
                f"<p style='margin:0 0 8px'><small>{total} stories across {len(order)} sectors</small></p>")
    for s in order:
        groups = cluster(by_sector[s], ents)
        text += [f"## {s} ({len(groups)})"]
        body.append(f"<h3 style='margin:14px 0 4px'>{html.escape(s)} <small>({len(groups)})</small></h3><ul style='margin:0;padding-left:18px'>")
        for r, others in groups:
            comp, _sect = _tags(ents[r["uid"]])
            label = LABELS.get(r["event_type"], r["event_type"])
            extra = f" +{len(others)}" if others else ""
            text.append(f"- [{label} {_pts(r)}] {r['title']}{extra}" + (f"  <{comp}>" if comp else "") + f"\n  {r['url']}")
            body.append(f"<li><b>{label}</b> ({_pts(r)}) <a href='{html.escape(r['url'])}'>{html.escape(r['title'])}</a>"
                        f"{html.escape(extra)}" + (f" <small>- {html.escape(comp)}</small>" if comp else "") + "</li>")
        text.append("")
        body.append("</ul>")
    return subject, "\n".join(text), "".join(body)
