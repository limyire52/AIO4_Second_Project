"""P4를 팀 API와 같은 경로에서 실행하는 M2 로컬 검증 서버."""
from __future__ import annotations

import argparse
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

law_api = import_module("2_data_search.law_api")
search = import_module("2_data_search.search")
fetch = import_module("2_data_search.fetch")

SITE = Path(__file__).resolve().parent
STATIC = {
    "/": ("p4.html", "text/html"),
    "/p4.html": ("p4.html", "text/html"),
    "/p4.js": ("p4.js", "text/javascript"),
}


def dispatch(path: str, query: str) -> tuple[int, dict]:
    if path not in {"/v1/laws/search", "/v1/precedents"}:
        return HTTPStatus.NOT_FOUND, law_api.response("error", error="지원하지 않는 경로입니다.")
    params = parse_qs(query, keep_blank_values=True)
    q = params.get("q", [""])[0]
    if len(q) > 2000:
        return HTTPStatus.BAD_REQUEST, law_api.response("error", error="검색어는 2,000자 이하여야 합니다.")
    if path == "/v1/laws/search":
        default_date = law_api.today_in_korea().isoformat()
        reference_date = params.get("reference_date", [default_date])[0]
        return HTTPStatus.OK, search.search_law_articles(q, reference_date)
    raw_limit = params.get("limit", ["5"])[0]
    if raw_limit not in {str(limit) for limit in range(1, 101)}:
        return HTTPStatus.BAD_REQUEST, law_api.response("error", error="limit는 1~100 사이의 정수여야 합니다.")
    reference_date = params.get("reference_date", [""])[0] or None
    return HTTPStatus.OK, fetch.search_precedents(q, int(raw_limit), reference_date)


class P4Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path in STATIC:
            filename, content_type = STATIC[url.path]
            self.send(HTTPStatus.OK, content_type, (SITE / filename).read_bytes())
            return
        status, data = dispatch(url.path, url.query)
        self.send(status, "application/json", json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        # 검색어가 포함된 쿼리 문자열은 액세스 로그에 남기지 않는다.
        self.log_message("%s %s %s", self.command, urlsplit(self.path).path, code)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), P4Handler) as server:
        print(f"P4: http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == "__main__":
    main()
