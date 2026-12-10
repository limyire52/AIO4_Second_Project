"""Opt-in document handoff to the existing M1 upload and analysis endpoints."""
from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory, mkdtemp

from . import document_formats as formats
from .law_api import response


def _prepare_one(source, batch, position, legacy_converter):
    entry = {"index": position, "filename": source.name, "original_extension": source.suffix.lower()}
    try:
        with TemporaryDirectory(prefix="convert-", dir=batch) as folder:
            work = Path(folder)
            local = work / ("source" + entry["original_extension"])
            formats.snapshot(source, local)
            converted = formats.convert(local, entry["original_extension"], work, legacy_converter)
            target = formats.publish(converted, batch / f"document-{position}")
    except formats.DocumentError as error:
        return {**entry, "status": "needs_input", "code": error.code, "message": str(error)}
    except OSError:
        return {**entry, "status": "error", "code": "file_io", "message": "입력 파일이나 변환 결과를 읽고 쓸 수 없습니다."}
    except Exception:
        # Optional libraries may expose unrelated exception types; never include file bytes or paths from their errors.
        return {**entry, "status": "error", "code": "decode_failed", "message": "파일이 손상되었거나 설치된 판독기가 이 버전을 열지 못했습니다."}
    return {
        **entry, "status": "prepared", "source_format": converted.format, "source_version": converted.version,
        "upload_path": str(target), "upload_extension": target.suffix, "warnings": list(converted.notes),
        "sheets": list(converted.sheets),
    }


def prepare_documents(paths, output_dir, *, legacy_converter=None):
    """Prepare local files. The optional converter receives (source, output_pdf) Paths."""
    paths = [Path(path) for path in paths]
    if not paths:
        return response("missing_input", missing=["files"])
    try:
        output = Path(output_dir).resolve()
        output.mkdir(parents=True, exist_ok=True)
        batch = Path(mkdtemp(prefix="document-batch-", dir=output))
    except OSError:
        return response("error", error="변환 결과 폴더를 만들 수 없습니다.")
    items = [_prepare_one(path, batch, index, legacy_converter) for index, path in enumerate(paths, 1)]
    data = {"batch_dir": str(batch), "documents": items, "all_prepared": all(row["status"] == "prepared" for row in items)}
    if any(row["status"] == "prepared" for row in items):
        return response("success", data=data)
    if any(row["status"] == "error" for row in items):
        return response("error", data=data, error="분석에 전달할 수 있는 파일을 만들지 못했습니다.")
    return response("missing_input", data=data, missing=["documents: 형식·버전별 안내 확인"])


def _analysis_metadata(question, reference_date):
    if not isinstance(question, str) or not question.strip() or len(question) > 2000:
        raise ValueError("분석 질문을 1~2000자로 입력하세요.")
    try:
        valid_date = date.fromisoformat(reference_date).isoformat() == reference_date
    except (TypeError, ValueError):
        valid_date = False
    if not valid_date:
        raise ValueError("기준일을 YYYY-MM-DD 형식으로 입력하세요.")
    return {"question": question, "reference_date": reference_date}


def build_analysis_request(question, reference_date, uploads):
    """Translate successful /v1/files responses into the existing /v1/analyze request."""
    request = _analysis_metadata(question, reference_date)
    tokens = {}
    for upload in uploads:
        file_id, token = upload.get("file_id"), upload.get("access_token")
        if (upload.get("status") != "success" or not isinstance(file_id, str)
                or not re.fullmatch(r"[0-9a-f]{32}", file_id) or file_id in tokens
                or not isinstance(token, str) or not token.strip()):
            raise ValueError("각 문서의 성공한 업로드 응답과 접근 토큰이 필요합니다.")
        tokens[file_id] = token
    if not tokens:
        raise ValueError("먼저 분석할 문서를 업로드하세요.")
    return {**request, "file_ids": list(tokens), "file_access_tokens": tokens}


def analyze_prepared(preparation, *, question, reference_date, upload_file, analyze):
    """Use caller-owned API callbacks. Never analyze a partially prepared or uploaded batch."""
    items = preparation.get("data", {}).get("documents", [])
    if not items or any(item["status"] != "prepared" for item in items):
        return response("missing_input", missing=["documents: 모든 대상 문서의 준비 결과 확인"])
    try:
        _analysis_metadata(question, reference_date)
    except ValueError as error:
        return response("missing_input", missing=[str(error)])
    uploads = []
    for item in items:
        try:
            upload = upload_file(item["upload_path"])
            request = build_analysis_request(question, reference_date, [*uploads, upload])
        except Exception:
            return response("error", data={"uploaded_ids": [result["file_id"] for result in uploads],
                                          "failed_index": item["index"]}, error="문서 업로드가 완료되지 않았습니다.")
        uploads.append(upload)
    try:
        result = analyze(request)
    except Exception:
        return response("error", data={"uploaded_ids": request["file_ids"]}, error="팀 분석 API 호출에 실패했습니다.")
    if not isinstance(result, dict) or result.get("status") not in {
        "completed", "partial", "needs_input", "out_of_scope", "failed",
    }:
        return response("error", error="팀 분석 API의 응답 형식을 확인하세요.")
    if result["status"] == "failed":
        return response("error", data={"analysis": result}, error="팀 분석 API가 분석 실패를 반환했습니다.")
    return response("success", data={"analysis": result})


def executable_pdf_converter(executable):
    """Bind a local wrapper that accepts the input path and the output PDF path."""
    path = Path(executable).resolve(strict=True)
    if not path.is_file() or (os.name == "nt" and path.suffix.lower() != ".exe"):
        raise ValueError("설치된 PDF 변환 실행 파일의 경로를 지정하세요.")

    def run(source, target):
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        subprocess.run(
            [str(path), str(source), str(target)], cwd=target.parent, timeout=60, check=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options,
        )

    return run


def libreoffice_pdf_converter(executable):
    """Bind an installed soffice executable to a separate profile for each conversion."""
    path = Path(executable).resolve(strict=True)
    if not path.is_file() or path.name.lower() not in {"soffice", "soffice.com", "soffice.exe"}:
        raise ValueError("LibreOffice soffice 실행 파일의 경로를 지정하세요.")

    def run(source, target):
        profile = target.parent / "profile"
        user = profile / "user"
        user.mkdir(parents=True)
        (user / "registrymodifications.xcu").write_text(
            '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
            '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>'
            '</item></oor:items>', encoding="utf-8",
        )
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        subprocess.run(
            [str(path), f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore",
             "--convert-to", "pdf", "--outdir", str(target.parent), str(source)],
            cwd=target.parent, timeout=60, check=True, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options,
        )
        source.with_suffix(".pdf").replace(target)

    return run


def _hwpai_hwpx_converter(directory, options):
    root = Path(directory).resolve(strict=True)
    python = root / "python" / "python.exe"
    node = root / "node" / "node.exe"
    if not all(file.is_file() for file in (python, node, root / "app" / "hwpai" / "__main__.py")):
        raise ValueError("Windows 휴대용 HWP AI Adapter를 푼 폴더를 지정하세요.")

    def convert(source, work):
        output = work / "hwpai"
        environment = {key: value for key, value in os.environ.items()
                       if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC"}}
        environment.update(HWPAI_NODE=str(node), HWPAI_SENS_STORE="0", PYTHONUTF8="1")
        subprocess.run(
            [str(python), "-m", "hwpai", "convert", str(source), "--out", str(output),
             "--engine", "rhwp-wasm", "--timeout", "40", "--no-quarantine-copy"],
            cwd=work, env=environment, timeout=60, check=True, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options,
        )
        hwpx = output / source.with_suffix(".hwpx").name
        if not hwpx.is_file() or hwpx.is_symlink() or hwpx.stat().st_size > formats.MAX_BYTES:
            raise ValueError("HWP 2.x 변환기가 읽을 수 있는 HWPX를 만들지 못했습니다.")
        return hwpx

    return convert


def ieumoffice_pdf_converter(executable, *, hwpai_root=None):
    """Bind the Windows IeumOffice CLI and an optional HWP 2.0/2.1 reader."""
    path = Path(executable).resolve(strict=True)
    cli = path.parent / "resources" / "cli" / "genoffice.cjs"
    if not path.is_file() or path.name.lower() != "ieumoffice.exe" or not cli.is_file():
        raise ValueError("CLI가 포함된 이음오피스의 IeumOffice.exe 경로를 지정하세요.")
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    convert_hwp2 = _hwpai_hwpx_converter(hwpai_root, options) if hwpai_root is not None else None

    def convert(source, target):
        result = subprocess.run(
            [str(path), str(cli), "convert", str(source), "--to", target.suffix[1:], "--out", str(target), "--json"],
            cwd=target.parent, env={**os.environ, "ELECTRON_RUN_AS_NODE": "1"}, timeout=60, check=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8", **options,
        )
        if json.loads(result.stdout).get("status") != "ok" or not target.is_file():
            raise ValueError("이음오피스가 변환 결과를 만들지 못했습니다.")

    def run(source, target):
        if source.suffix in {".doc", ".dot"}:
            imported = target.parent / "imported.docx"
            convert(source, imported)
            source = imported
        elif (convert_hwp2 is not None and source.suffix == ".hwp"
              and formats.read_prefix(source, 23) in {b"HWP Document File V2.00", b"HWP Document File V2.10"}):
            # Rebuild the body before PDF export so the analysis receives searchable text.
            hwpx = convert_hwp2(source, target.parent)
            source = formats.convert(hwpx, ".hwpx", target.parent, None).path
        convert(source, target)

    return run


def main():
    parser = argparse.ArgumentParser(description="기존 M1/M3에서 읽을 수 있는 업로드 파일을 로컬에서 준비합니다.")
    parser.add_argument("paths", nargs="+", help="준비할 문서의 로컬 경로")
    parser.add_argument("--output-dir", required=True, help="변환 배치의 결과 폴더")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--legacy-converter", help="입력 파일과 출력 PDF 경로를 받는 로컬 실행 파일")
    options.add_argument("--libreoffice", help="설치된 LibreOffice soffice 실행 파일")
    options.add_argument("--ieumoffice", help="설치된 이음오피스의 IeumOffice.exe 경로")
    parser.add_argument("--hwpai-root", help="--ieumoffice와 함께 쓸 Windows 휴대용 HWP AI Adapter 폴더")
    args = parser.parse_args()
    if args.hwpai_root and not args.ieumoffice:
        parser.error("--hwpai-root에는 --ieumoffice가 필요합니다.")
    try:
        converter = executable_pdf_converter(args.legacy_converter) if args.legacy_converter else None
        if args.libreoffice:
            converter = libreoffice_pdf_converter(args.libreoffice)
        if args.ieumoffice:
            converter = ieumoffice_pdf_converter(args.ieumoffice, hwpai_root=args.hwpai_root)
    except (OSError, ValueError):
        parser.error("등록할 변환 실행 파일의 경로를 확인하세요.")
    result = prepare_documents(args.paths, args.output_dir, legacy_converter=converter)
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result.get("data", {}).get("all_prepared") else 1


if __name__ == "__main__":
    raise SystemExit(main())
