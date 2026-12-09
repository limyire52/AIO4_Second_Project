"""기존 M2 인증 설정으로 로컬 Korean Law MCP를 실행한다."""
from importlib import import_module
import os
from pathlib import Path
import subprocess
import sys


def main() -> int:
    module = Path(__file__).resolve().parents[1]
    runtime = module / ".mcp-runtime"
    server = runtime / "node_modules" / "korean-law-mcp" / "build" / "index.js"
    if not server.is_file():
        print("Korean Law MCP 런타임을 설치한 뒤 다시 실행하세요.", file=sys.stderr)
        return 1

    sys.path.insert(0, str(module.parent))
    api = import_module("2_data_search.law_api")
    try:
        oc = api._read_oc()
    except api.LawAPIError as error:
        print(error, file=sys.stderr)
        return 1
    if not oc:
        print("Korean Law MCP 실행에는 M2 LAW_API_OC 설정이 필요합니다.", file=sys.stderr)
        return 1

    environment = {**os.environ, "LAW_OC": oc}
    environment.pop("LAW_API_OC", None)
    return subprocess.call(["node", str(server)], cwd=runtime, env=environment)


if __name__ == "__main__":
    raise SystemExit(main())
