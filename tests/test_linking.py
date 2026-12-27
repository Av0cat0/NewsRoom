from conftest import make_article as art


def links(app, title, summary=""):
    return {(l.kind, l.id): l for l in app.linker.link(art(title, summary))}


def test_direct_company_hebrew_and_english(app):
    assert links(app, "בנק לאומי דיווח על רווח של מיליארד שקל")[("company", "leumi")].relation == "direct"
    assert links(app, "Bezeq shares jump after Q3 results")[("company", "bezeq")].relation == "direct"
    assert ("company", "elbit") in links(app, "אלביט מערכות זכתה בחוזה חדש")


def test_hebrew_prefixes(app):
    assert ("company", "teva") in links(app, "המניה של טבע עולה, אחרי שטבע דיווחה על דוחות")
    assert ("company", "shufersal") in links(app, "הלקוחות של שופרסל מתלוננים על המחירים")


def test_sector_follows_from_company(app):
    ls = links(app, "Bank Hapoalim raises dividend")
    assert ls[("sector", "banks")].relation == "direct"


def test_ambiguous_names_need_market_context(app):
    assert ("company", "leumi") not in links(app, "הטבות מביטוח לאומי לגמלאים")          # social security
    assert ("company", "nova") not in links(app, "מסיבת נובה: יום הזיכרון לנרצחים")        # Nova festival
    assert ("company", "leumi") in links(app, "מניית לאומי זינקה אחרי הדוחות")             # with market context
    assert ("company", "nice") not in links(app, "What a nice day for a walk")             # all-caps tickers are case-sensitive
    assert ("company", "nice") in links(app, "NICE launches new AI platform")


def test_parent_and_subsidiary_are_indirect(app):
    ls = links(app, "Matrix IT wins government tender")
    assert ls[("company", "matrix")].relation == "direct"
    assert ls[("company", "formula")].relation == "indirect"      # parent
    ls = links(app, "Israel Corp reports quarterly profit")
    assert ls[("company", "icl")].relation == "indirect" and ls[("company", "zim")].relation == "indirect"


def test_sector_keywords_and_macro_rules(app):
    ls = links(app, "Israeli cyber startup raises $60M")
    assert ls[("sector", "tech")].relation == "direct"
    ls = links(app, "בנק ישראל הותיר את הריבית ללא שינוי")
    assert ls[("sector", "banks")].relation == "indirect" and ls[("sector", "real_estate")].relation == "indirect"
    assert "interest-rate" in ls[("sector", "banks")].reason.lower()


def test_unrelated_news_has_no_links(app):
    assert links(app, "Weather forecast: sunny weekend") == {}


def test_indirect_only_scores_below_direct(app, signal):
    direct = signal(art("Israeli cyber startup raises $60M"))
    macro = signal(art("בנק ישראל הותיר את הריבית ללא שינוי"))
    assert macro.score < direct.score
    assert macro.score < app.cfg["email_min_score"] <= signal(art("Bezeq launches new fiber plan")).score


def test_hebrew_keywords_match_word_starts_only(app):
    assert ("sector", "pharma_health") not in links(app, "הנפקת אנתרופיק מעמידה למבחן את כלכלת הבינה המלאכותית")  # תרופ in אנתרופיק
    assert ("sector", "food_bev") not in links(app, "רכישת דקארט על ידי אמזון תיחתם בימים הקרובים")           # מזון in אמזון
    assert ("sector", "food_bev") in links(app, "עליית מחירי המזון בישראל")


def test_unknown_issuer_gets_an_inferred_sector(app, signal):
    from newsroom.tase import upcoming_articles
    from test_tase import item, up
    a, = upcoming_articles(up(item("GREEN PROPERTIES LTD", True, ["Share"])), 1.2)
    s = signal(a)
    sector = [l for l in s.links if l.kind == "sector"][0]
    assert sector.id == "real_estate" and "inferred" in sector.reason


def test_teva_is_not_nature_or_a_coin(app):
    for title in ("הדולר כבר שווה 3 מיליון ריאל: קריסת המטבע", "שוק המניות ירד כשהמטבע נחלש", "עגל נגוע בכלבת אותר בשמורת טבע",
                  "יוצאים לטייל בטבע: 6 מסלולים", "המשתלה מכניסה את הטבע הביתה"):
        assert ("company", "teva") not in links(app, title), title
    for title in ("טבע מעלה את מחירי נוטרילון", "הוכרז סכסוך עבודה בטבע, 150 עובדים יפוטרו", "מניית טבע זינקה"):
        assert ("company", "teva") in links(app, title), title
