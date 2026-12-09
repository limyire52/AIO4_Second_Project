"""M1 Mock Agent 확인용 로컬 HTTP 서버. 실제 서비스 진입점이 아니다."""
from __future__ import annotations

import json
import logging
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from pydantic import ValidationError

from ..agent.graph import run_agent

logger = logging.getLogger(__name__)
MAX_BODY_BYTES = 64 * 1024


class MockHandler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: dict[str, Any]) -> None:
        encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send(200, {"status": "ok", "mode": "mock"})
        else:
            self._send(404, {"error": "경로를 찾을 수 없습니다"})

    def do_POST(self) -> None:
        if self.path != "/v1/analyze":
            self._send(404, {"error": "경로를 찾을 수 없습니다"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY_BYTES:
                self._send(413, {"error": "요청 크기가 허용 범위를 벗어났습니다"})
                return
            payload = json.loads(self.rfile.read(length))
            self._send(200, run_agent(payload))
        except (ValueError, TypeError, ValidationError):
            self._send(400, {"error": "요청 형식이 올바르지 않습니다"})
        except Exception as exc:
            logger.error("Mock API 실패: type=%s", type(exc).__name__)
            self._send(500, {"error": "Mock Agent 실행에 실패했습니다"})

    def log_message(self, format: str, *args: Any) -> None:
        _ = (format, args)
        logger.info("Mock API 요청 처리")


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    server = HTTPServer(("127.0.0.1", 8000), MockHandler)
    logger.info("M1 Mock API: http://127.0.0.1:8000")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("M1 Mock API 종료")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
