"""The summary button: whatever the model does, a summary is never longer than 110 words."""
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from newsroom import summarize
from newsroom.summarize import MAX_WORDS, Summarizer, Summary, fit, lead_summary, word_count
from newsroom.web import create_app

from conftest import fill, make_article as art


def words(n, per=10):
    """n words in sentences of `per` words."""
    return " ".join(f"w{i}" + ("." if (i + 1) % per == 0 else "") for i in range(n))


class Scripted:
    """Stands in for the Anthropic client and answers with the given texts, one per call."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append({**kw, "messages": list(kw["messages"])})        # the list is extended between calls
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        text, stop = reply if isinstance(reply, tuple) else (reply, "end_turn")
        return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=text)])


def summarizer(*replies, cfg=None):
    return Summarizer(cfg or {}, client=Scripted(*replies))


# ---- the limit itself --------------------------------------------------------------------------
def test_words_are_counted_like_wc():
    assert word_count("a  b\nc\t d") == 4 and word_count("") == 0
    assert word_count("טבע זינקה אחרי אישור ה-FDA") == 5


@pytest.mark.parametrize("n", [0, 1, 50, 109, 110, 111, 300, 5000])
def test_fit_never_exceeds_the_limit(n):
    out = fit(words(n))
    assert word_count(out) <= MAX_WORDS
    if n <= MAX_WORDS:
        assert out == words(n)                                    # a text that fits is left alone


def test_fit_cuts_at_a_sentence_end_when_it_can():
    out = fit(words(200))
    assert word_count(out) == 110 and out.endswith(".")
    assert fit("one two three. " + "x " * 300).endswith("…")      # the only sentence end is too early to be worth it
    assert word_count(fit(" ".join(["x"] * 400))) == 110 and fit(" ".join(["x"] * 400)).endswith("…")


def test_fit_handles_hebrew_and_odd_whitespace():
    assert word_count(fit("שלום עולם\n\n" * 200)) <= MAX_WORDS
    assert fit("  a \n b\t\tc  ") == "a b c"


def test_a_summary_over_the_limit_cannot_exist():
    with pytest.raises(ValueError):
        Summary(words(MAX_WORDS + 1), "extract")
    assert Summary(words(MAX_WORDS), "extract").words == MAX_WORDS


# ---- the summarizer ----------------------------------------------------------------------------
def test_without_a_model_the_opening_sentences_are_used():
    s = Summarizer({}).summarize("Headline", words(300))
    assert s.source == "extract" and 0 < s.words <= summarize.TARGET_WORDS
    assert s.text.startswith("w0 w1") and s.text.endswith(".")
    one_huge_sentence = Summarizer({}).summarize("Headline", " ".join(["x"] * 400))
    assert one_huge_sentence.words <= summarize.TARGET_WORDS


def test_a_key_in_the_environment_turns_the_model_on_unless_config_says_off(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert Summarizer({}).client is not None
    assert Summarizer({"summarize": {"llm": "off"}}).client is None


def test_model_answer_within_the_limit_is_used_as_is():
    s = summarizer(words(80), cfg={"summarize": {"model": "claude-haiku-5-5"}})
    out = s.summarize("Nvidia CEO returns", "Some article text about Nvidia. " * 5)
    assert out.source == "llm:claude-haiku-5-5" and out.words == 80
    call = s.client.calls[0]
    assert call["max_tokens"] == summarize.MAX_TOKENS and call["model"] == "claude-haiku-5-5"
    assert f"{summarize.TARGET_WORDS} words" in call["system"]                 # asks for less than the limit
    assert "Nvidia CEO returns" in call["messages"][0]["content"] and "Some article text" in call["messages"][0]["content"]


def test_an_overshoot_is_retried_once_with_the_count_fed_back():
    s = summarizer(words(150), words(70))
    out = s.summarize("h", "text " * 50)
    assert out.words == 70 and len(s.client.calls) == 2
    retry = s.client.calls[1]["messages"]
    assert [m["role"] for m in retry] == ["user", "assistant", "user"]
    assert "That is 150 words" in retry[-1]["content"] and str(summarize.RETRY_WORDS) in retry[-1]["content"]


def test_a_model_that_keeps_overshooting_is_trimmed():
    s = summarizer(words(150), words(400))
    out = s.summarize("h", "text " * 50)
    assert len(s.client.calls) == 2 and 0 < out.words <= MAX_WORDS and out.source.startswith("llm:")


def test_model_failures_fall_back_to_the_opening_sentences():
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    for reply in (anthropic.APIConnectionError(request=request), (words(50), "refusal"), ""):
        out = summarizer(reply).summarize("h", words(200))
        assert out.source == "extract" and out.words <= MAX_WORDS


# ---- reading the article -----------------------------------------------------------------------
PAGE = """<html><head><title>x</title><script>var p = "<p>script text that is long enough to count as a paragraph</p>";</script></head>
<body><nav><p>Home news sports weather and the rest of the menu text here</p></nav>
<article><h1>Title</h1><p>By the desk</p>
<p>Acme Ltd said on Monday that it had agreed to acquire a smaller rival for $40 million in cash.</p>
<p>The deal is expected to close in the first quarter, subject to regulatory approval from the authorities.</p>
<aside><p>Related: ten other stories you might enjoy reading after this particular one</p></aside>
<figure><p>Caption: the Acme headquarters in Tel Aviv photographed on Sunday morning</p></figure></article>
<footer><p>Copyright notice and the long list of legal terms of the website operator</p></footer></body></html>"""


def test_html_to_text_keeps_the_article_and_drops_the_page_furniture():
    text = summarize.html_to_text(PAGE)
    assert "agreed to acquire a smaller rival" in text and "subject to regulatory approval" in text
    for junk in ("script text", "menu", "Related:", "Caption", "Copyright", "By the desk"):
        assert junk not in text


def test_html_to_text_without_an_article_tag_uses_the_paragraphs():
    text = summarize.html_to_text("<div><p>First paragraph with enough words in it to be kept.</p><p>unclosed paragraph that is also long enough to keep")
    assert "First paragraph" in text and "unclosed paragraph" in text


def test_a_page_wrapped_in_a_form_is_still_read():
    """ASP.NET sites (Globes) put the whole page, article included, inside one <form>."""
    page = ("<html><body><form action='x'><div class='top'><p>Subscribe now for full access to every article here today</p></div>"
            "<article><p>The chip maker said on Tuesday that its chief executive had returned to the post after eleven days away.</p>"
            "<p>The board met on Monday evening and approved the decision unanimously, according to a statement.</p></article>"
            "</form></body></html>")
    text = summarize.html_to_text(page)
    assert "chief executive had returned" in text and "board met on Monday" in text
    assert "Subscribe now" not in text                      # outside <article>: left out when the article has enough text


def test_json_ld_article_body_is_used_when_the_page_has_no_paragraphs():
    """Ynet renders its text without <p> tags but publishes it as structured data for search engines."""
    body = " ".join(f"word{i}" for i in range(60))
    graph = '{"@context":"https://schema.org","@graph":[{"@type":"WebPage"},{"@type":"NewsArticle","articleBody":"%s"}]}' % body
    page = f"<html><head><script type='application/ld+json'>{graph}</script></head><body><div>no paragraphs here</div></body></html>"
    assert summarize.html_to_text(page) == body
    broken = "<script type='application/ld+json'>{not json</script><p>A paragraph that is long enough to be kept as text.</p>"
    assert "A paragraph" in summarize.html_to_text(broken)         # broken JSON-LD must not lose the paragraphs


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/x", "http://127.0.0.1:9/", "http://localhost/",
                                 "http://192.168.1.1/", "http://[::1]/", "not a url", ""])
def test_only_public_web_pages_are_fetched(url):
    assert summarize.fetch_article_text(url) == ""


def test_gather_text_prefers_the_page_then_the_feed_excerpt(monkeypatch):
    monkeypatch.setattr(summarize, "fetch_article_text", lambda url: words(40))
    assert summarize.gather_text("https://x/a", "short") == (words(40), "article")
    monkeypatch.setattr(summarize, "fetch_article_text", lambda url: "too short")
    assert summarize.gather_text("https://x/a", words(30)) == (words(30), "feed")
    assert summarize.gather_text("https://x/a", "too short too") == ("", "")
    assert summarize.gather_text("https://x/a", None) == ("", "")


# ---- the button's endpoint ---------------------------------------------------------------------
@pytest.fixture()
def teva(app, client, monkeypatch):
    a = art("Teva shares jump after FDA approval", minutes_ago=2, summary=words(40))
    fill(app, monkeypatch, a)
    return a


def test_summarize_returns_at_most_110_words_and_caches_it(app, client, teva, monkeypatch):
    fetched = []
    monkeypatch.setattr(summarize, "fetch_article_text", lambda url: fetched.append(url) or words(600))
    res = client.post("/api/summarize", json={"uid": teva.uid})
    s = res.get_json()["summary"]
    assert res.status_code == 200 and 0 < s["words"] <= MAX_WORDS and word_count(s["text"]) == s["words"]
    assert s["source"] == "extract" and s["basis"] == "article"

    again = client.post("/api/summarize", json={"uid": teva.uid}).get_json()["summary"]
    assert again["text"] == s["text"] and len(fetched) == 1                    # cached: no second fetch
    row = next(r for r in client.get("/api/news").get_json()["rows"] if r["uid"] == teva.uid)
    assert row["summary"]["text"] == s["text"]                                  # rows carry it, so a reload keeps it

    client.post("/api/archive", json={"uid": teva.uid})
    assert client.get("/api/archive").get_json()["rows"][0]["summary"]["text"] == s["text"]
    client.post("/api/highlight", json={"uid": teva.uid})
    assert client.get("/api/highlights").get_json()["rows"][0]["summary"]["text"] == s["text"]


def test_a_model_that_overshoots_still_gives_at_most_110_words(app, client, teva, monkeypatch):
    monkeypatch.setattr(summarize, "fetch_article_text", lambda url: words(600))
    c = create_app(app.store, app.cfg, summarizer(words(300), words(300))).test_client()
    s = c.post("/api/summarize", json={"uid": teva.uid}).get_json()["summary"]
    assert s["words"] <= MAX_WORDS and s["source"].startswith("llm:")
    stored = app.store.db.execute("SELECT text, words FROM summaries").fetchall()
    assert len(stored) == 1 and word_count(stored[0]["text"]) == stored[0]["words"] <= MAX_WORDS


def test_the_feed_excerpt_is_the_fallback_when_the_page_cannot_be_read(client, teva, monkeypatch):
    monkeypatch.setattr(summarize, "fetch_article_text", lambda url: "")
    s = client.post("/api/summarize", json={"uid": teva.uid}).get_json()["summary"]
    assert s["basis"] == "feed" and s["words"] <= MAX_WORDS


def test_nothing_to_summarize_is_said_plainly_and_not_cached(app, client, monkeypatch):
    a = art("Teva shares jump after FDA approval", minutes_ago=2)             # no excerpt either
    fill(app, monkeypatch, a)
    monkeypatch.setattr(summarize, "fetch_article_text", lambda url: "")
    res = client.post("/api/summarize", json={"uid": a.uid})
    assert res.status_code == 200 and res.get_json() == {"summary": None, "reason": "no_text"}
    assert app.store.db.execute("SELECT COUNT(*) FROM summaries").fetchone()[0] == 0


def test_a_summarizer_error_is_a_502_and_not_cached(app, client, teva, monkeypatch):
    class Broken(Summarizer):
        def summarize(self, title, text):
            raise RuntimeError("boom")

    monkeypatch.setattr(summarize, "fetch_article_text", lambda url: words(100))
    c = create_app(app.store, app.cfg, Broken({})).test_client()
    res = c.post("/api/summarize", json={"uid": teva.uid})
    assert res.status_code == 502 and res.get_json()["reason"] == "error"
    assert app.store.db.execute("SELECT COUNT(*) FROM summaries").fetchone()[0] == 0


def test_summarize_rejects_bad_requests(client):
    assert client.post("/api/summarize", json={"uid": "nope"}).status_code == 404
    assert client.post("/api/summarize", json={"uids": ["a", "b"]}).status_code == 400
    assert client.post("/api/summarize", json={}).status_code == 400
    assert client.post("/api/summarize", data="uid=x").status_code == 415


def test_status_reports_the_limit(client):
    assert client.get("/api/status").get_json()["summary_max_words"] == MAX_WORDS
