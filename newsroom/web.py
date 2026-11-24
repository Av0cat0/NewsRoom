"""The web UI: a filterable news grid, an archive grid, and a small JSON API. Runs inside the service process."""
from __future__ import annotations
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file

from .storage import Store

log = logging.getLogger("newsroom.web")
HERE = Path(__file__).resolve().parent
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}


def create_app(store: Store, cfg: dict) -> Flask:
    app = Flask(__name__)
    lock = threading.Lock()          # one SQLite connection shared by the request threads
    web = cfg.get("web") or {}

    @app.before_request
    def guard():
        # Local-only tool with no login: refuse DNS-rebinding hosts, and make state changes JSON-only
        # (a cross-site <form> post cannot send application/json without a CORS preflight).
        if request.host.rsplit(":", 1)[0] not in LOCAL_HOSTS and not web.get("allow_any_host"):
            abort(403)
        if request.method == "POST" and not request.is_json:
            abort(415)

    @app.get("/")
    def index():
        return send_file(HERE / "static" / "index.html", mimetype="text/html")

    @app.get("/api/status")
    def status():
        with lock:
            last = store.get_meta("last_poll")
            return jsonify(last_poll=last or None, last_poll_new=int(store.get_meta("last_poll_new", "0") or 0),
                           poll_minutes=int(store.get_meta("poll_minutes", str(cfg.get("poll_minutes", 5))) or 5),
                           refresh_seconds=int(web.get("refresh_seconds", 60)),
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
            done = [u for u in _uids() if store.unarchive(u)]
        return jsonify(restored=done)

    return app


def serve(cfg: dict, db_path: str) -> None:
    from werkzeug.serving import make_server

    web = cfg.get("web") or {}
    host, port = web.get("host", "127.0.0.1"), int(web.get("port", 8765))
    app = create_app(Store(db_path), cfg)
    server = make_server(host, port, app, threaded=True)
    log.info("Web UI: http://%s:%s/", "localhost" if host == "127.0.0.1" else host, port)
    server.serve_forever()
