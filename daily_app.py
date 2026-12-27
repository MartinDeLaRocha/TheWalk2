"""WSGI app for the hosted, text-only daily TheWalk dashboard."""

from http import HTTPStatus
from pathlib import Path
from urllib.parse import unquote, urlsplit
import json
import mimetypes
import os

from daily_walk import DailyWalkError, DailyWalkState, rest_map_image_url


ROOT = Path(__file__).resolve().parent
DAILY_STATIC_DIR = ROOT / "static" / "daily"
MAX_BODY_BYTES = 16_384


def _response(start_response, status, body, content_type="application/json; charset=utf-8", headers=None):
    if isinstance(body, str):
        body = body.encode("utf-8")
    response_headers = [
        ("Content-Type", content_type),
        ("Content-Length", str(len(body))),
        ("X-Content-Type-Options", "nosniff"),
        ("Cache-Control", "no-store" if content_type.startswith("application/json") else "no-cache"),
    ]
    if headers:
        response_headers.extend(headers)
    start_response(f"{status} {HTTPStatus(status).phrase}", response_headers)
    return [body]


def _json_response(start_response, status, payload):
    return _response(start_response, status, json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def create_application(state_service=None, static_dir=None):
    """Create an injectable WSGI app for production and isolated tests."""
    state_service = state_service or DailyWalkState(map_image_loader=rest_map_image_url)
    static_root = Path(static_dir or DAILY_STATIC_DIR).resolve()

    def application(environ, start_response):
        method = str(environ.get("REQUEST_METHOD", "GET")).upper()
        path = unquote(urlsplit(environ.get("PATH_INFO", "/")).path or "/")
        if method not in ("GET", "HEAD", "POST"):
            return _json_response(start_response, 405, {"error": "Method not allowed"})

        if method in ("GET", "HEAD") and path in ("/", "/index.html"):
            target = static_root / "index.html"
            return _serve_file(target, static_root, start_response, method)

        if method in ("GET", "HEAD") and path in ("/static/daily/app.js", "/static/daily/styles.css"):
            target = static_root / Path(path).name
            return _serve_file(target, static_root, start_response, method)

        if method == "GET" and path == "/api/health":
            return _json_response(start_response, 200, {"status": "ok", "service": "TheWalk Text Daily"})

        if method == "GET" and path == "/api/state":
            try:
                return _json_response(start_response, 200, state_service.snapshot())
            except Exception as exc:
                return _json_response(start_response, 502, {"error": str(exc)})

        if method == "POST" and path in ("/api/settings", "/api/retry-route"):
            try:
                length = int(environ.get("CONTENT_LENGTH") or "0")
            except ValueError:
                return _json_response(start_response, 400, {"error": "Invalid content length"})
            if length < 0 or length > MAX_BODY_BYTES:
                return _json_response(start_response, 413, {"error": "Request body is too large"})
            try:
                raw = environ["wsgi.input"].read(length) if length else b"{}"
                payload = json.loads(raw.decode("utf-8"))
            except (KeyError, UnicodeDecodeError, json.JSONDecodeError):
                return _json_response(start_response, 400, {"error": "Request body must be valid JSON"})
            if not isinstance(payload, dict):
                return _json_response(start_response, 400, {"error": "Request body must be a JSON object"})
            try:
                if path == "/api/settings":
                    return _json_response(start_response, 200, state_service.update_settings(payload))
                return _json_response(start_response, 200, state_service.retry_generation())
            except ValueError as exc:
                return _json_response(start_response, 400, {"error": str(exc)})
            except Exception as exc:
                return _json_response(start_response, 502, {"error": str(exc)})

        if path.startswith("/static/daily/") and method in ("GET", "HEAD"):
            relative = path.removeprefix("/static/daily/")
            target = (static_root / relative).resolve()
            return _serve_file(target, static_root, start_response, method)

        return _json_response(start_response, 404, {"error": "Not found"})

    return application


def _serve_file(target, root, start_response, method):
    root = Path(root).resolve()
    target = Path(target).resolve()
    if target != root and root not in target.parents:
        return _json_response(start_response, 404, {"error": "Not found"})
    if not target.is_file():
        return _json_response(start_response, 404, {"error": "Not found"})
    body = target.read_bytes()
    content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
        content_type += "; charset=utf-8"
    return _response(start_response, 200, b"" if method == "HEAD" else body, content_type)


application = None if os.environ.get("VERCEL") == "1" else create_application()


def main():
    from wsgiref.simple_server import make_server
    server_application = application or create_application()
    with make_server("127.0.0.1", 8766, server_application) as server:
        print("TheWalk Text Daily is running at http://127.0.0.1:8766")
        server.serve_forever()


if __name__ == "__main__":
    main()
