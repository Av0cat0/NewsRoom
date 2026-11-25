"""Per-news summaries. One rule runs through this module: a summary never exceeds MAX_WORDS words.

Models count tokens, not words, so asking nicely is no guarantee. The limit is enforced in layers:
  1. the prompt asks for TARGET_WORDS, a margin below the limit;
  2. max_tokens caps runaway output (it cuts mid-sentence, so it is a backstop and not the limit);
  3. the answer is counted with word_count(); over the limit -> one retry that tells the model its own count;
  4. fit() trims whatever is still too long, at a sentence boundary when it can.
A Summary cannot even be constructed above the limit, so nothing longer can be stored or shown.
Summaries come from the article's own text only (page, else the feed's excerpt), never from the headline alone."""
from __future__ import annotations
import html.parser
import ipaddress
import json
import logging
import os
import re
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from .sources import UA

log = logging.getLogger("newsroom.summarize")

MAX_WORDS = 110                        # the ceiling: no summary is ever longer. Change the limit here only.
TARGET_WORDS = round(MAX_WORDS * 0.8)  # what the model is asked for: a margin, so an ordinary overshoot still fits
RETRY_WORDS = round(MAX_WORDS * 0.7)   # asked for after an overshoot, to land clearly under the ceiling
MIN_SOURCE_WORDS = 25    # less text than this is not worth summarizing
MAX_SOURCE_CHARS = 6000  # article text sent to the model (a news story's facts are in its opening)
MAX_TOKENS = 600        # backstop only: Hebrew needs several tokens per word, so this is far above 110 words
MAX_PAGE_BYTES = 1_500_000
FETCH_TIMEOUT = 8.0      # seconds per request; a button click should not hang on a slow site

SYSTEM = (
    "You summarize one news item for an investor's dashboard. Reply with a single plain paragraph of at most "
    f"{TARGET_WORDS} words: what happened, who is involved and the figures that matter. No heading, no bullet "
    "points, no opening such as 'This article'. Use only what the text says and add no background of your own. "
    "Write in the language of the headline. If the text says little beyond the headline, say so in one sentence.")


def word_count(text: str) -> int:
    """Words as `wc -w` and word processors count them: runs of non-space characters. Same for Hebrew."""
    return len(text.split())


_SENTENCE_END = re.compile(r"[.!?…]+[\"'”’)\]]*(?=\s|$)")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+")


def fit(text: str, limit: int = MAX_WORDS) -> str:
    """Text with at most `limit` words: unchanged if it fits, else cut at the last sentence end that keeps at
    least half of the limit, else at the limit itself with an ellipsis."""
    words = text.split()
    if len(words) <= limit:
        return " ".join(words)
    cut = " ".join(words[:limit])
    ends = [m.end() for m in _SENTENCE_END.finditer(cut)]
    if ends and word_count(cut[:ends[-1]]) >= limit // 2:
        return cut[:ends[-1]].strip()
    return cut.rstrip(" ,;:-–—") + "…"


def lead_summary(text: str, target: int = TARGET_WORDS) -> str:
    """No model needed: the opening sentences, which carry the facts of a news story, up to `target` words."""
    out: list[str] = []
    used = 0
    for sentence in _SENTENCE_SPLIT.split(" ".join(text.split())):
        n = word_count(sentence)
        if used + n > target:
            if not out:                       # one very long opening sentence
                out.append(fit(sentence, target))
            break
        out.append(sentence)
        used += n
    return " ".join(out)


@dataclass(frozen=True)
class Summary:
    text: str
    source: str            # "llm:<model>" or "extract" (opening sentences, no model)

    def __post_init__(self):
        if word_count(self.text) > MAX_WORDS:      # the tripwire behind fit(): never reachable unless fit() breaks
            raise ValueError(f"summary has {word_count(self.text)} words, the limit is {MAX_WORDS}")

    @property
    def words(self) -> int:
        return word_count(self.text)


class Summarizer:
    """Claude when ANTHROPIC_API_KEY is set (config summarize.llm: auto), else the opening sentences."""

    def __init__(self, cfg: dict | None, client=None):
        s = (cfg or {}).get("summarize") or {}
        self.model = s.get("model", "claude-haiku-5-5")
        self.client = client
        if client is None and s.get("llm", "auto") != "off" and os.environ.get("ANTHROPIC_API_KEY"):
            try:
                import anthropic
                self.client = anthropic.Anthropic()
            except Exception:  # noqa: BLE001 - the SDK is optional; the extractive summary still works
                log.warning("anthropic SDK unavailable; summaries will be the article's opening sentences.")

    def summarize(self, title: str, text: str) -> Summary:
        text = text[:MAX_SOURCE_CHARS]
        draft = self._ask(title, text) if self.client else None
        if draft:
            return Summary(fit(draft), f"llm:{self.model}")
        return Summary(fit(lead_summary(text)), "extract")

    def _ask(self, title: str, text: str) -> str | None:
        import anthropic
        messages = [{"role": "user", "content": f"Headline: {title}\n\nText:\n{text}"}]
        try:
            for attempt in range(2):
                resp = self.client.messages.create(model=self.model, max_tokens=MAX_TOKENS, system=SYSTEM,
                                                   messages=messages)
                if resp.stop_reason == "refusal":
                    return None
                out = " ".join(b.text for b in resp.content if b.type == "text").strip()
                n = word_count(out)
                if n <= MAX_WORDS or attempt == 1:
                    return out                # an overshoot on the second try is trimmed by fit()
                messages += [{"role": "assistant", "content": out},
                             {"role": "user", "content": f"That is {n} words. Rewrite it in at most {RETRY_WORDS} "
                                                         "words, keeping the key facts."}]
        except anthropic.APIError as exc:
            log.warning("LLM summary failed (%s); using the opening sentences.", exc)
        return None


# ---- getting the article text -------------------------------------------------------------------
# <form> is not skipped: ASP.NET sites (Globes) wrap the whole page, article included, in one.
_SKIP = {"script", "style", "noscript", "template", "nav", "header", "footer", "aside", "svg", "figure", "button"}


def _article_bodies(node) -> list[str]:
    """Every `articleBody` string in a parsed JSON-LD document (it may be nested in a list or an @graph)."""
    if isinstance(node, dict):
        own = [node["articleBody"]] if isinstance(node.get("articleBody"), str) else []
        return own + [b for v in node.values() if isinstance(v, (dict, list)) for b in _article_bodies(v)]
    if isinstance(node, list):
        return [b for v in node for b in _article_bodies(v)]
    return []


class _Page(html.parser.HTMLParser):
    """Reads what a page says about its own article: JSON-LD `articleBody` (the structured copy sites publish for
    search engines), and <p> text, keeping paragraphs inside <article> apart. Skips menus, scripts and captions."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = self.article = 0
        self.p: list[str] | None = None
        self.ld: list[str] | None = None
        self.bodies: list[str] = []
        self.inside: list[str] = []
        self.outside: list[str] = []

    def _flush(self):
        if self.p is not None:
            text = " ".join("".join(self.p).split())
            if word_count(text) >= 6:                      # shorter lines are bylines, captions, buttons
                (self.inside if self.article else self.outside).append(text)
        self.p = None

    def _end_ld(self):
        try:
            self.bodies += _article_bodies(json.loads("".join(self.ld)))
        except ValueError:
            pass                                            # a page with broken JSON-LD still has its paragraphs
        self.ld = None

    def handle_starttag(self, tag, attrs):
        if tag == "script" and "ld+json" in (dict(attrs).get("type") or ""):
            self.ld = []
        if tag in _SKIP:
            self._flush()
            self.skip += 1
        elif tag == "article":
            self.article += 1
        elif tag == "p":
            self._flush()                                   # an unclosed <p> ends where the next one starts
            if not self.skip:
                self.p = []

    def handle_endtag(self, tag):
        if tag == "script" and self.ld is not None:
            self._end_ld()
        if tag in _SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "article":
            self._flush()
            self.article = max(0, self.article - 1)
        elif tag == "p":
            self._flush()

    def handle_data(self, data):
        if self.ld is not None:
            self.ld.append(data)
        elif self.p is not None and not self.skip:
            self.p.append(data)


def html_to_text(page: str) -> str:
    """The article text of an HTML page: JSON-LD `articleBody` if it has one, else the paragraphs inside <article>,
    else all paragraphs."""
    parser = _Page()
    parser.feed(page)
    parser.close()
    parser._flush()
    body = " ".join(max(parser.bodies, key=word_count, default="").split())
    if word_count(body) >= MIN_SOURCE_WORDS:
        return body[:MAX_SOURCE_CHARS]
    paras = parser.inside if word_count(" ".join(parser.inside)) >= MIN_SOURCE_WORDS else parser.inside + parser.outside
    return " ".join(paras)[:MAX_SOURCE_CHARS]


def _is_public(host: str) -> bool:
    """False for localhost, private and link-local addresses: the URL comes from a feed, not from us."""
    try:
        infos = socket.getaddrinfo(host, None)
        return bool(infos) and all(ipaddress.ip_address(i[4][0].split("%")[0]).is_global for i in infos)
    except (OSError, ValueError):
        return False


def fetch_article_text(url: str) -> str:
    """Best-effort text of the article page; '' when it cannot be read (blocked, not HTML, an aggregator's
    redirect page, ...). Honest client, no tricks to get past a site that refuses automated readers."""
    try:
        with httpx.Client(timeout=FETCH_TIMEOUT, follow_redirects=False,
                          headers={"User-Agent": UA, "Accept": "text/html"}) as client:
            for _ in range(5):                                   # follow a few redirects, checking every hop
                parts = urlsplit(url)
                if parts.scheme not in ("http", "https") or not parts.hostname or not _is_public(parts.hostname):
                    return ""
                with client.stream("GET", url) as r:
                    if r.is_redirect and r.headers.get("location"):
                        url = urljoin(url, r.headers["location"])
                        continue
                    if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
                        return ""
                    raw = b""
                    for chunk in r.iter_bytes():
                        raw += chunk
                        if len(raw) > MAX_PAGE_BYTES:
                            break
                    return html_to_text(raw.decode(r.charset_encoding or "utf-8", errors="replace"))
    except (httpx.HTTPError, ValueError, LookupError) as exc:   # LookupError: a charset Python does not know
        log.info("Could not read %s: %s", url[:80], exc)
    return ""


def gather_text(url: str, feed_excerpt: str | None) -> tuple[str, str]:
    """(text, basis): the article page if it can be read, else the feed's own excerpt, else nothing."""
    page = fetch_article_text(url)
    if word_count(page) >= MIN_SOURCE_WORDS:
        return page, "article"
    excerpt = " ".join((feed_excerpt or "").split())
    if word_count(excerpt) >= MIN_SOURCE_WORDS:
        return excerpt, "feed"
    return "", ""
