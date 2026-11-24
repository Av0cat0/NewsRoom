from datetime import datetime, timedelta, timezone

import pytest

from newsroom.main import App, load_config
from newsroom.models import Article
from newsroom.notify import EmailNotifier
from newsroom.storage import Store


class FakeNotifier(EmailNotifier):
    def __init__(self):
        super().__init__({}, dry_run=True)
        self.sent = []

    def send_update(self, subject, text, body_html):
        self.sent.append((subject, text, body_html))


def make_article(title, summary="", minutes_ago=1, source="t", url=None, credibility=1.0, **kw):
    pub = None if minutes_ago is None else datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return Article(source, title, url or f"https://x/{abs(hash(title))}", pub, summary, credibility, **kw)


@pytest.fixture(autouse=True)
def _no_real_llm(monkeypatch):
    """Tests must never call the Anthropic API, whatever the developer's environment holds."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


@pytest.fixture()
def cfg():
    return load_config()


@pytest.fixture()
def app(tmp_path, cfg):
    return App(cfg, Store(str(tmp_path / "t.db")), FakeNotifier())


@pytest.fixture()
def signal(app):
    return app.evaluate
