"""The web UI: a filterable news grid, a highlights grid, an archive grid, and a small JSON API. Runs inside the
service process. The portfolio dashboard (newsroom/portfolio) is added to the same app."""
from __future__ import annotations
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file

from . import summarize
from .portfolio.api import create_blueprint
from .portfolio.service import PortfolioService
from .storage import Store

log = logging.getLogger("newsroom.web")
HERE = Path(__file__).resolve().parent
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}


def create_app(store: Store, cfg: dict, summarizer: summarize.Summarizer | None = None,
               portfolio: PortfolioService | None = None) -> Flask:
    app = Flask(__name__)
    lock = threading.Lock()          # one SQLite connection shared by the request threads
    web = cfg.get("web") or {}
    hours = float(cfg.get("auto_archive_hours", 48))
    summarizer = summarizer or summarize.Summarizer(cfg)

    @app.before_request
    def guard():
        # Local-only tool with no login: refuse DNS-rebinding hosts, and make state changes JSON-only
        # (a cross-site <form> post cannot send application/json without a CORS preflight).
        if request.host.rsplit(":", 1)[0] not in LOCAL_HOSTS and not web.get("allow_any_host"):
            abort(403)
        if request.method == "POST" and not request.is_json:
            abort(415)

    if portfolio:
        app.register_blueprint(create_blueprint(portfolio))

    @app.get("/")
    def index():
        return send_file(HERE / "static" / "index.html", mimetype="text/html")

    @app.get("/api/status")
    def status():
        with lock:
            last = store.get_meta("last_poll")
            return jsonify(last_poll=last or None, last_poll_new=int(store.get_meta("last_poll_new", "0") or 0),
                           poll_minutes=int(store.get_meta("poll_minutes", str(cfg.get("poll_minutes", 5))) or 5),
                           refresh_seconds=int(web.get("refresh_seconds", 60)), auto_archive_hours=hours,
                           summary_max_words=summarize.MAX_WORDS,
                           now=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           llm=store.db.execute("SELECT 1 FROM advice WHERE source LIKE 'llm:%' LIMIT 1").fetchone() is not None)

    @app.get("/api/news")
    def news():
        days = min(max(request.args.get("days", default=7, type=float), 0.04), 90)
        noise = request.args.get("noise", "0") == "1"
        with lock:
            rows = store.grid_rows(days=days, include_noise=noise)
            archived = store.db.execute("SELECT COUNT(*) FROM archived_articles").fetchone()[0]
        return jsonify(rows=rows, archived_count=archived)

    @app.get("/api/highlights")
    def highlights():
        with lock:
            return jsonify(rows=store.highlighted_rows())

    @app.get("/api/search")
    def search():
        with lock:
            return jsonify(rows=store.search_rows(request.args.get("q", "")))

    @app.get("/api/archive")
    def archive_list():
        with lock:
            return jsonify(rows=store.archived_rows())

    def _uids() -> list[str]:
        body = request.get_json(silent=True) or {}
        uids = body.get("uids") or ([body["uid"]] if body.get("uid") else [])
        if not isinstance(uids, list) or not all(isinstance(u, str) for u in uids) or len(uids) > 500:
            abort(400)
        return uids

    @app.post("/api/archive")
    def archive():
        with lock:
            done = [u for u in _uids() if store.archive(u)]
        return jsonify(archived=done)

    @app.post("/api/unarchive")
    def unarchive():
        with lock:
            to = {u: dest for u in _uids() if (dest := store.unarchive(u, hours))}
        return jsonify(restored=list(to), to=to)         # to[uid]: 'news', or 'highlights' for news older than the limit

    @app.post("/api/highlight")
    def highlight():
        with lock:
            done = [u for u in _uids() if store.highlight(u)]
        return jsonify(highlighted=done)

    @app.post("/api/unhighlight")
    def unhighlight():
        with lock:
            to = {u: dest for u in _uids() if (dest := store.unhighlight(u, hours))}
        return jsonify(unhighlighted=list(to), to=to)    # to[uid]: 'news', or 'archive' for news older than the limit

    @app.post("/api/summarize")
    def summarize_news():
        uids = _uids()
        if len(uids) != 1:
            abort(400)
        uid = uids[0]
        with lock:
            row = store.article_for_summary(uid)
            cached = store.summaries_for([uid]).get(uid)
        if row is None:
            abort(404)
        if cached:
            return jsonify(summary=cached)
        # Network and model calls run outside the store lock: they take seconds and other requests must not wait.
        text, basis = summarize.gather_text(row["url"], row["body"])
        if not text:
            return jsonify(summary=None, reason="no_text")       # nothing to summarize; not cached, so a retry works
        try:
            s = summarizer.summarize(row["title"], text)
        except Exception:  # noqa: BLE001 - the button shows a plain message; the details go to the log
            log.exception("Summary failed for %s", row["title"][:60])
            return jsonify(summary=None, reason="error"), 502
        with lock:
            saved = store.save_summary(uid, s.text, s.words, s.source, basis)
        return jsonify(summary=saved)

    return app


def serve(cfg: dict, db_path: str, portfolio: PortfolioService | None = None) -> None:
    from werkzeug.serving import make_server

    web = cfg.get("web") or {}
    host, port = web.get("host", "127.0.0.1"), int(web.get("port", 8765))
    app = create_app(Store(db_path), cfg, portfolio=portfolio)
    server = make_server(host, port, app, threaded=True)
    log.info("Web UI: http://%s:%s/", "localhost" if host == "127.0.0.1" else host, port)
    server.serve_forever()
