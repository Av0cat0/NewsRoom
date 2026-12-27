from newsroom.tase import open_articles, upcoming_articles


def up(*items):
    return {"getUpcomingOfferingData": {"result": list(items)}}


def item(name, new, sec, **kw):
    return {"mayaReportId": 1, "companyName": name, "isTheCompanyNew": new, "draftTitle": kw.get("draft"),
            "linkToProspectus": None, "newCompanyType": kw.get("nct"),
            "securitiesTypes": [{"securityType": s} for s in sec]}


def test_new_equity_company_scores_as_ipo(signal):
    (a,) = upcoming_articles(up(item("ACME", True, ["Share", "Warrant"], draft="Draft Prospectus")), 1.2)
    s = signal(a)
    assert s.event_type == "ipo" and s.score >= 85
    assert "ACME" in a.title and "Draft Prospectus" in a.title


def test_follow_on_equity_and_bonds_score_lower(signal):
    equity, = upcoming_articles(up(item("OLDCO", False, ["Share"])), 1.2)
    bond, = upcoming_articles(up(item("BANKCO", False, ["Bond"])), 1.2)
    ipo, = upcoming_articles(up(item("NEWCO", True, ["Share"])), 1.2)
    assert signal(ipo).score > signal(equity).score > signal(bond).score


def test_stage_change_gives_a_new_article_id():
    a1, = upcoming_articles(up(item("ACME", True, ["Share"], draft="Draft Prospectus")), 1.2)
    a2, = upcoming_articles(up(item("ACME", True, ["Share"], draft="Prospectus for Completion")), 1.2)
    assert a1.uid != a2.uid


def test_known_issuer_links_to_seed_company_and_unknown_issuer_is_added(app, signal):
    known, = upcoming_articles(up(item("BEZEQ", False, ["Bond"])), 1.2)
    assert ("company", "bezeq") in {(l.kind, l.id) for l in app.linker.link(known)}

    unknown, = upcoming_articles(up(item("SOMEPROPERTIES LTD", True, ["Share"])), 1.2)
    assert app.universe.resolve(unknown.issuer) is None
    s = signal(unknown)                                   # evaluate() registers the unknown issuer
    cid = app.universe.resolve(unknown.issuer)
    assert s is not None and ("company", cid) in {(l.kind, l.id) for l in s.links}
    assert app.store.db.execute("SELECT origin FROM companies WHERE id=?", (cid,)).fetchone()[0] == "tase_api"


def test_open_equity_offering(signal):
    data = {"getOpenOfferingData": {"result": [
        {"issuerName": "ACME", "isTheCompanyNew": False, "offeringType": "Price", "offerNumber": 7,
         "offerEndsAt": "2026-11-20T16:30:00", "linkToOfferReport": None, "securities": [{"securityFullTypeCode": "0101"}]},
        {"issuerName": "BANK", "isTheCompanyNew": False, "offeringType": "Uniform Proposal", "offerNumber": 8,
         "offerEndsAt": "2026-11-20T16:30:00", "linkToOfferReport": None, "securities": [{"securityFullTypeCode": "0501"}]}]}}
    eq, bond = open_articles(data, 1.2)
    assert eq.preset[0] == "public_offering" and eq.preset[1] > bond.preset[1]
