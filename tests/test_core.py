from newsroom.classify import classify, extract_amount_usd

from conftest import make_article as art


def test_event_classification():
    assert classify("Google to acquire Israeli cyber startup Wiz for $32 billion")[0] == "exit_acquisition"
    assert classify("חברת סייבר ישראלית נרכשת תמורת 500 מיליון דולר")[0] == "exit_acquisition"
    assert classify("הסטארטאפ גייס 40 מיליון דולר בסבב סדרה ב'")[0] == "funding_round"
    assert classify("Israeli fintech files for IPO on Nasdaq")[0] == "ipo"
    assert classify("Startup lays off 30% of staff")[0] == "distress"


def test_amounts():
    assert extract_amount_usd("raises $40 million") == 40e6
    assert extract_amount_usd("acquired for $1.2 billion") == 1.2e9
    assert extract_amount_usd("גייסה 40 מיליון דולר") == 40e6
    assert extract_amount_usd("no money here") is None


def test_noise_is_dropped_but_business_events_are_kept(signal):
    assert signal(art("Weather forecast: sunny weekend")) is None          # no company, sector or event
    assert signal(art("רכישת בית בתל אביב")) is None
    s = signal(art("Anthropic files for IPO at $60 billion valuation"))      # event, but no TASE link
    assert s is not None and s.event_type == "ipo" and s.links == []
    linked = signal(art("Bezeq files for IPO of its fiber arm"))
    assert linked.score > s.score                                          # a TASE link outranks an unlinked event


def test_big_exit_in_a_sector_outranks_small_funding(signal):
    big = signal(art("Google to acquire Israeli cyber startup Wiz for $32 billion"))
    small = signal(art("Israeli cyber startup raises $3 million seed round"))
    assert big.event_type == "exit_acquisition" and big.score > small.score
    assert any(l.kind == "sector" and l.id == "tech" for l in big.links)


def test_story_dedupe(app, signal):
    a = art("Elbit Systems wins $500 million defense contract")
    s = signal(a)
    app.store.save(a, s)
    app.store.mark_emailed([a.uid])
    assert app.store.is_duplicate_story("Elbit Systems wins $500 million defense contract - report", s.event_type)
    assert not app.store.is_duplicate_story("Startup X raises Series B", "funding_round")
