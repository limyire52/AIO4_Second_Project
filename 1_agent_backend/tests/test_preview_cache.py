"""Regression checks for file-bound extraction reuse and source preview matching."""
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

cache = import_module("1_agent_backend.api.extraction_cache")
preview = import_module("1_agent_backend.api.document_preview")


def test_cached_result_is_bound_to_file_hash_and_masking(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "upload_dir", lambda: tmp_path)
    file_id = "a" * 32
    source = tmp_path / f"{file_id}.png"
    source.write_bytes(b"first")
    result = {"status": "success", "data": {"masked": True, "facts": [{"raw_text": "기본급"}]}}
    cache.save_extraction(file_id, source, result)
    assert cache.load_extraction(file_id, source) == result
    source.write_bytes(b"changed")
    assert cache.load_extraction(file_id, source) is None
    cache.save_extraction(file_id, source, {"status": "success", "data": {"masked": False}})
    assert cache.load_extraction(file_id, source) is None


def test_preview_boxes_only_for_unique_exact_match(monkeypatch):
    monkeypatch.setattr(preview, "page_image", lambda path, page: Image.new("RGB", (100, 100)))
    output = SimpleNamespace(txts=["기본급:", "2,500,000원"],
                             boxes=[[(10, 10), (40, 10), (40, 20), (10, 20)],
                                    [(45, 10), (90, 10), (90, 20), (45, 20)]])
    monkeypatch.setattr(preview, "_readers", lambda: SimpleNamespace(_engine=lambda: lambda image: output))
    boxes = preview.evidence_boxes(Path("ignored.png"), 1, "기본급: 2500000원")
    assert len(boxes) == 2
    assert boxes[0]["x"] == 0.1
    assert preview.evidence_boxes(Path("ignored.png"), 1, "연장수당") == []
    output.txts = ["기본급: 2500000원", "기본급: 2500000원"]
    assert preview.evidence_boxes(Path("ignored.png"), 1, "기본급: 2500000원") == []


def test_docx_preview_renders_extracted_blocks_and_marks_evidence():
    sample = Path(__file__).resolve().parents[2] / "3_analytics" / "samples" / "privacy_contract.docx"
    extract = import_module("1_agent_backend.agent.tools").get_registered_tools()["extract_document_facts"]
    result = extract("sample", str(sample))
    fact = result["data"]["facts"][0]
    image = preview.page_png(sample, fact["page"])
    assert image.startswith(b"\x89PNG")
    assert len(preview.evidence_boxes(sample, fact["page"], fact["raw_text"])) == 1
    with pytest.raises(ValueError):
        preview.page_image(sample, 1000)


def test_digital_pdf_uses_embedded_character_positions():
    sample = Path(__file__).resolve().parents[2] / "3_analytics" / "tests" / "fixtures" / "contract.pdf"
    extract = import_module("1_agent_backend.agent.tools").get_registered_tools()["extract_document_facts"]
    fact = extract("sample", str(sample))["data"]["facts"][0]
    boxes = preview._pdf_text_boxes(sample, fact["page"], fact["raw_text"])
    assert boxes and all(0 <= box["x"] <= 1 and 0 <= box["y"] <= 1 for box in boxes)


def test_pdf_preview_marks_unique_source_values_on_the_selected_page(tmp_path):
    import pymupdf

    source = tmp_path / "roster.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 72), "2026-12-14 09:00 18:00 12:00-13:00")
        pdf.save(source)
    terms = ["2026-12-14", "09:00", "18:00", "12:00-13:00"]
    boxes = preview.evidence_boxes(source, 1, "09:00 18:00", terms)
    assert len(boxes) == len(terms)
    assert all(0 <= box["x"] < 1 and 0 <= box["y"] < 1 for box in boxes)
    assert preview.evidence_boxes(source, 1, "not in document", ["not in document"]) == []


def test_repeated_roster_time_marks_only_the_verified_pdf_cell(tmp_path, monkeypatch):
    import pymupdf
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    source = tmp_path / 'roster.pdf'
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=300)
        xs, ys = (50, 150, 320, 490), (50, 90, 150)
        for x in xs:
            page.draw_line((x, ys[0]), (x, ys[-1]))
        for y in ys:
            page.draw_line((xs[0], y), (xs[-1], y))
        for x, y, text in ((60, 75, 'Name'), (160, 75, '12/14'), (330, 75, '12/15'),
                           (60, 115, 'Worker'), (160, 115, '09:00-18:00'),
                           (330, 115, '09:00-18:00')):
            page.insert_text((x, y), text)
        pdf.save(source)
    assert preview._pdf_text_boxes(source, 1, '09:00-18:00') == []
    first = preview.roster_pdf_cell_boxes(source, 1, '09:00-18:00', 'pdf/1/table1', 'B2')
    second = preview.roster_pdf_cell_boxes(source, 1, '09:00-18:00', 'pdf/1/table1', 'C2')
    assert len(first) == len(second) == 1 and first[0]['x'] < second[0]['x']
    assert preview.roster_pdf_cell_boxes(source, 1, 'wrong text', 'pdf/1/table1', 'B2') == []
    assert preview.roster_pdf_cell_boxes(source, 1, '09:00-18:00', 'pdf/2/table1', 'B2') == []

    router_module = import_module('1_agent_backend.api.router')
    monkeypatch.setattr(router_module, 'authorized_file',
                        lambda file_id, token: source if token == 'allowed' else None)
    app = FastAPI()
    app.include_router(router_module.router)
    location = TestClient(app).post('/v1/files/' + 'c' * 32 + '/locations/1',
        headers={'X-M1-File-Token': 'allowed'},
        json={'text': '09:00-18:00', 'terms': ['09:00-18:00'],
              'source_part': 'pdf/1/table1', 'source_cell': 'B2'})
    assert location.status_code == 200 and location.json() == {'boxes': first, 'matched': True}


def test_m1_reuses_upload_extraction(tmp_path, monkeypatch):
    graph = import_module("1_agent_backend.agent.graph")
    monkeypatch.setattr(cache, "upload_dir", lambda: tmp_path)
    file_id = "b" * 32
    path = tmp_path / f"{file_id}.png"
    path.write_bytes(b"unchanged")
    monkeypatch.setattr(graph, "resolve_file", lambda requested: path if requested == file_id else None)
    calls = []
    result = {"status": "empty", "data": {"masked": True, "kind": "unknown", "facts": []},
              "sources": [], "missing_inputs": [], "error": None}
    def extract(**kwargs):
        calls.append(kwargs)
        return result
    tools = {"extract_document_facts": extract}
    for _ in range(2):
        response = {"missing_inputs": [], "documents": [], "summary_items": []}
        graph._extract_documents({"file_ids": [file_id]}, tools, {}, response, cache_enabled=True)
        assert len(response["documents"]) == 1
    assert len(calls) == 1


def test_preview_routes_require_file_token(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    router_module = import_module("1_agent_backend.api.router")
    app = FastAPI()
    app.include_router(router_module.router)
    monkeypatch.setattr(router_module, "authorized_file",
                        lambda file_id, token: Path("sample.png") if token == "allowed" else None)
    monkeypatch.setattr(router_module, "page_png", lambda path, page: b"png")
    monkeypatch.setattr(router_module, "evidence_boxes", lambda path, page, text: [{"x": 0.1}])
    client = TestClient(app)
    base = "/v1/files/" + "c" * 32
    assert client.get(base + "/pages/1").status_code == 403
    image = client.get(base + "/pages/1", headers={"X-M1-File-Token": "allowed"})
    assert image.status_code == 200 and image.content == b"png"
    assert client.post(base + "/locations/1", json={"text": "기본급"}).status_code == 403
    location = client.post(base + "/locations/1", json={"text": "기본급"},
                           headers={"X-M1-File-Token": "allowed"})
    assert location.json()["matched"] is True


def test_real_upload_reuses_extraction_and_serves_preview(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    app = import_module("dev.app").app
    monkeypatch.setenv("M1_UPLOAD_DIR", str(tmp_path))
    sample = Path(__file__).resolve().parents[2] / "3_analytics" / "samples" / "privacy_contract.png"
    client = TestClient(app)
    with sample.open("rb") as source:
        upload = client.post("/v1/files", files={"file": ("contract.png", source, "image/png")})
    assert upload.status_code == 200
    body = upload.json()
    assert body["status"] == "success"
    file_id, token = body["file_id"], body["access_token"]
    path = tmp_path / f"{file_id}.png"
    extracted = cache.load_extraction(file_id, path)
    assert extracted is not None
    assert client.get(f"/v1/files/{file_id}/pages/1").status_code == 403
    image = client.get(f"/v1/files/{file_id}/pages/1", headers={"X-M1-File-Token": token})
    assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
    if extracted["data"].get("facts"):
        raw_text = extracted["data"]["facts"][0]["raw_text"]
        location = client.post(f"/v1/files/{file_id}/locations/1", json={"text": raw_text},
                               headers={"X-M1-File-Token": token})
        assert location.status_code == 200
        assert isinstance(location.json()["boxes"], list)
    assert client.delete(f"/v1/files/{file_id}", headers={"X-M1-File-Token": token}).status_code == 200
    assert not (tmp_path / f"{file_id}.extraction.json").exists()


def test_real_docx_upload_shows_extracted_image_and_location(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    app = import_module("dev.app").app
    monkeypatch.setenv("M1_UPLOAD_DIR", str(tmp_path))
    sample = Path(__file__).resolve().parents[2] / "3_analytics" / "samples" / "privacy_contract.docx"
    client = TestClient(app)
    with sample.open("rb") as source:
        upload = client.post("/v1/files", files={"file": ("contract.docx", source,
                                                           "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    body = upload.json()
    assert upload.status_code == 200 and body["status"] == "success"
    file_id, token = body["file_id"], body["access_token"]
    extracted = cache.load_extraction(file_id, tmp_path / f"{file_id}.docx")
    assert extracted is not None
    fact = extracted["data"]["facts"][0]
    headers = {"X-M1-File-Token": token}
    page = fact["page"]
    image = client.get(f"/v1/files/{file_id}/pages/{page}", headers=headers)
    assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
    location = client.post(f"/v1/files/{file_id}/locations/{page}",
                           headers=headers, json={"text": fact["raw_text"]})
    assert location.status_code == 200 and location.json()["matched"] is True
