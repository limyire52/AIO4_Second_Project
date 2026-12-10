"""Optional UI-only test server. Synthetic responses; no Agent or external API.
Run from project root: python -B 4_frontend/tests/i_layout_server.py
"""
import json
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'web'


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or '{}')
        continued = self.path.endswith('/continue')
        result = dict(status='partial' if continued else 'needs_input', session_id='ui-test',
            answer='추가 답변을 반영한 테스트 응답입니다.' if continued else '테스트 서버의 응답입니다. 실제 분석 결과가 아닙니다.',
            missing_inputs=[] if continued else ['테스트 조건을 알려주세요.'],
            matched_issues=[dict(issue_id=1, document_evidence=[], calculations=[dict(
                expected_amount=200 if continued else 100, rows=[['테스트 항목', '200' if continued else '100']],
                formula='테스트 전용 산식')], law_refs=[dict(law='테스트 법령', article='테스트 조항',
                    summary='테스트 서버에서만 사용하는 근거 설명입니다.', verified='verified', url='https://www.law.go.kr')])])
        content = json.dumps(result if continued else {'type':'result', 'data':result}, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json' if continued else 'application/x-ndjson')
        self.end_headers(); self.wfile.write(content+b'\n')


if __name__ == '__main__':
    ThreadingHTTPServer(('127.0.0.1', 8017), Handler).serve_forever()
