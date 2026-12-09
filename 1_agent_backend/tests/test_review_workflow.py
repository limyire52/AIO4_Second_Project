"""Reviewer approval must bind exact inputs and immutable uploaded bytes."""
from __future__ import annotations

import importlib
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from dev.app import app

graph = importlib.import_module("1_agent_backend.agent.graph")
tools_module = importlib.import_module("1_agent_backend.agent.tools")
review_store = importlib.import_module("1_agent_backend.api.review_store")
file_store = importlib.import_module("1_agent_backend.api.file_store")
router = importlib.import_module("1_agent_backend.api.router")
FIXTURE = Path(__file__).resolve().parents[2] / "3_analytics" / "tests" / "fixtures" / "contract.pdf"
LAW_SOURCE = {"law": "근로기준법", "article": "제56조", "summary": "시험 근거",
              "url": "https://www.law.go.kr/법령/근로기준법/제56조",
              "effective_date": "2026-10-08", "verified": "verified"}


class ReviewWorkflowTests(unittest.TestCase):
    def test_authorized_review_enables_only_exact_document_and_inputs(self):
        with tempfile.TemporaryDirectory() as root:
            env = {"M1_UPLOAD_DIR": str(Path(root) / "uploads"),
                   "M1_REVIEW_DIR": str(Path(root) / "reviews"),
                   "M1_REVIEW_API_KEY": "test-review-key"}
            with patch.dict(os.environ, env):
                client = TestClient(app)
                with FIXTURE.open("rb") as source:
                    upload = client.post("/v1/files", files={"file": ("contract.pdf", source, "application/pdf")})
                file_id = upload.json()["file_id"]
                access_token = upload.json()["access_token"]
                payload = {"question": "연장근로수당", "reference_date": "2026-12-07",
                    "file_ids": [file_id], "file_access_tokens": {file_id: access_token}, "confirmed_inputs": {
                        "ordinary_monthly_basis_hours": 200, "overtime_hours": 10,
                        "base_salary_is_monthly_ordinary_wage": True,
                        "ordinary_wage_confirmed": True, "applicability_confirmed": True,
                        "article_56_applies": True, "daytime_overtime_only": True,
                        "confirmed_fact_fields": ["monthly_salary"],
                        "document_review_confirmed": True, "privacy_review_confirmed": True,
                    }}
                review = client.post("/v1/reviews", json={**payload, "reviewer_id": "local-reviewer"},
                                     headers={"X-M1-Review-Key": "test-review-key"})
                self.assertEqual(review.status_code, 200, review.text)
                request = {**payload, "review_id": review.json()["review_id"]}
                self.assertTrue(review_store.valid_review(request["review_id"], request))
                tools = tools_module.get_registered_tools()
                tools["search_law_articles"] = lambda **kwargs: {
                    "status": "success", "data": {"reference_date": "2026-12-07",
                    "analytics_plan": {"calculations": [{"calc_type": "overtime"}]}},
                    "sources": [LAW_SOURCE], "missing_inputs": [], "error": None,
                }
                result = graph.run_agent(request, tools)
                self.assertEqual(result["calculations"][0]["expected_amount"], 187500)
                changed = {**request, "confirmed_inputs": {**request["confirmed_inputs"], "overtime_hours": 11}}
                self.assertFalse(review_store.valid_review(request["review_id"], changed))
                self.assertFalse(graph.run_agent(changed, tools)["calculations"])
                record_path = Path(env["M1_REVIEW_DIR"]) / f"{request['review_id']}.json"
                original_record = record_path.read_text(encoding="utf-8")
                tampered = json.loads(original_record)
                tampered["expires_at"] = "2099-01-01T00:00:00+00:00"
                record_path.write_text(json.dumps(tampered), encoding="utf-8")
                self.assertFalse(review_store.valid_review(request["review_id"], request))
                record_path.write_text(original_record, encoding="utf-8")
                uploaded = Path(env["M1_UPLOAD_DIR"]) / f"{file_id}.pdf"
                uploaded.write_bytes(uploaded.read_bytes() + b"changed")
                self.assertFalse(review_store.valid_review(request["review_id"], request))

    def test_file_token_controls_analyze_and_delete(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {
            "M1_UPLOAD_DIR": str(Path(root) / "uploads"),
            "M1_REVIEW_DIR": str(Path(root) / "reviews"),
        }):
            client = TestClient(app)
            with FIXTURE.open("rb") as source:
                upload = client.post("/v1/files", files={"file": ("contract.pdf", source, "application/pdf")})
            info = upload.json()
            file_id = info["file_id"]
            self.assertTrue(info["access_token"])
            body = {"question": "계약서", "reference_date": "2026-12-07", "file_ids": [file_id]}
            self.assertEqual(client.post("/v1/analyze", json=body).status_code, 403)
            self.assertEqual(client.delete(f"/v1/files/{file_id}").status_code, 403)
            removed = client.delete(f"/v1/files/{file_id}",
                                    headers={"X-M1-File-Token": info["access_token"]})
            self.assertEqual(removed.status_code, 200)
            self.assertFalse((Path(root) / "uploads" / f"{file_id}.pdf").exists())

    def test_expired_upload_is_removed_with_its_metadata(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {
            "M1_UPLOAD_DIR": str(Path(root) / "uploads"),
        }):
            client = TestClient(app)
            with FIXTURE.open("rb") as source:
                info = client.post("/v1/files", files={"file": ("contract.pdf", source, "application/pdf")}).json()
            file_id = info["file_id"]
            metadata_path = Path(root) / "uploads" / f"{file_id}.meta.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            metadata["created_at"] = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
            self.assertIsNone(file_store.authorized_file(file_id, info["access_token"]))
            self.assertEqual(file_store.cleanup_expired(), 1)
            self.assertFalse(metadata_path.exists())
            self.assertFalse((Path(root) / "uploads" / f"{file_id}.pdf").exists())

    def test_review_key_and_fact_selection_are_checked(self):
        with tempfile.TemporaryDirectory() as root:
            env = {"M1_UPLOAD_DIR": str(Path(root) / "uploads"),
                   "M1_REVIEW_DIR": str(Path(root) / "reviews"),
                   "M1_REVIEW_API_KEY": "test-review-key"}
            with patch.dict(os.environ, env), patch.object(router, "load_dotenv", return_value=None):
                client = TestClient(app)
                body = {"reviewer_id": "local-reviewer", "question": "연장근로수당",
                        "reference_date": "2026-12-07", "confirmed_inputs": {}}
                self.assertEqual(client.post("/v1/reviews", json=body).status_code, 403)
                self.assertEqual(client.post("/v1/reviews", json=body,
                    headers={"X-M1-Review-Key": "wrong"}).status_code, 403)
                with patch.dict(os.environ, {"M1_REVIEW_API_KEY": ""}):
                    self.assertEqual(client.post("/v1/reviews", json=body).status_code, 503)


if __name__ == "__main__":
    unittest.main()
