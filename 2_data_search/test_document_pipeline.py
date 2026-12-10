"""Format preparation and the unchanged upload contract."""
from datetime import date
from importlib import import_module, util
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile


pipeline = import_module("2_data_search.document_pipeline")
office = import_module("2_data_search.document_office")


def _available(*packages):
    return all(util.find_spec(package) is not None for package in packages)


class DocumentPipelineTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.output = self.root / "prepared"

    def _prepare(self, *files, **options):
        return pipeline.prepare_documents(files, self.output, **options)

    @unittest.skipUnless(_available("pypdf", "PIL", "docx", "defusedxml"), "optional document dependencies")
    def test_native_documents_are_forwarded_byte_for_byte(self):
        from docx import Document
        from PIL import Image
        from pypdf import PdfWriter

        pdf, word, image = (self.root / name for name in ("source.pdf", "source.docx", "source.png"))
        writer = PdfWriter()
        writer.add_blank_page(200, 300)
        writer.write(pdf)
        document = Document()
        document.add_paragraph("근로계약서")
        document.save(word)
        with Image.new("RGB", (8, 8)) as bitmap:
            bitmap.save(image)
        result = self._prepare(pdf, word, image)
        self.assertTrue(result["data"]["all_prepared"], result)
        for path, record in zip((pdf, word, image), result["data"]["documents"]):
            self.assertEqual(Path(record["upload_path"]).read_bytes(), path.read_bytes())

    @unittest.skipUnless(_available("docx", "defusedxml"), "optional Office dependencies")
    def test_native_docx_checks_body_table_header_and_footer_blocks_before_forwarding(self):
        from docx import Document

        boundary = self.root / "boundary.docx"
        over_limit = self.root / "over-limit.docx"
        document = Document()
        for _ in range(1998):
            document.add_paragraph("급여 기록")
        document.add_paragraph("  ")
        document.add_table(rows=1, cols=1).cell(0, 0).text = "기본급"
        document.sections[0].header.paragraphs[0].text = "근로계약서"
        document.save(boundary)
        document.sections[0].footer.paragraphs[0].text = "확인 일자"
        document.save(over_limit)

        good, rejected = self._prepare(boundary, over_limit)["data"]["documents"]
        self.assertEqual(good["status"], "prepared", good)
        self.assertEqual(Path(good["upload_path"]).read_bytes(), boundary.read_bytes())
        self.assertEqual((rejected["status"], rejected["code"]), ("needs_input", "document_limit"))
        self.assertNotIn("upload_path", rejected)

    @unittest.skipUnless(_available("pypdf", "PIL"), "optional image dependencies")
    def test_multi_page_tiff_uses_one_multi_page_pdf(self):
        from PIL import Image
        from pypdf import PdfReader

        source = self.root / "pages.tiff"
        with Image.new("RGB", (8, 8), "white") as first, Image.new("RGB", (8, 8), "black") as second:
            first.save(source, save_all=True, append_images=[second])
        record, = self._prepare(source)["data"]["documents"]
        self.assertEqual(record["upload_extension"], ".pdf")
        with Path(record["upload_path"]).open("rb") as stream:
            self.assertEqual(len(PdfReader(stream).pages), 2)

    @unittest.skipUnless(_available("pypdf", "PIL"), "optional image dependencies")
    def test_apng_frame_limit_excludes_default_image(self):
        from PIL import Image
        from pypdf import PdfReader

        frames = [Image.new("RGB", (4, 4), (n, 1, 2)) for n in range(101)]
        poster = Image.new("RGB", (4, 4), "white")
        single = self.root / "single.png"
        limit = self.root / "limit.apng"
        over = self.root / "over.apng"
        for path, count in ((single, 1), (limit, 100), (over, 101)):
            poster.save(path, save_all=True, default_image=True, append_images=frames[:count], duration=100)
        one, many, rejected = self._prepare(single, limit, over)["data"]["documents"]
        with Image.open(one["upload_path"]) as output:
            self.assertEqual((output.n_frames, output.getpixel((0, 0))), (1, (0, 1, 2)))
        self.assertEqual(len(PdfReader(many["upload_path"]).pages), 100)
        self.assertEqual((rejected["status"], rejected["code"]), ("needs_input", "page_limit"))

    @unittest.skipUnless(_available("docx", "defusedxml"), "optional Office dependencies")
    def test_hwpx_converts_tables_and_sections_in_order(self):
        from docx import Document

        source = self.root / "contract.hwpx"
        with ZipFile(source, "w") as package:
            package.writestr("Contents/section10.xml", "<section><p><t>종료</t></p></section>")
            package.writestr("Contents/section2.xml",
                             "<section><p><t>근로계약서</t></p><tbl><tr><tc><p><t>월급</t></p></tc>"
                             "<tc><p><t>2500000원</t></p></tc></tr></tbl></section>")
        record, = self._prepare(source)["data"]["documents"]
        self.assertEqual(record["status"], "prepared", record)
        document = Document(record["upload_path"])
        self.assertEqual([p.text for p in document.paragraphs], ["근로계약서", "종료"])
        self.assertEqual([c.text for c in document.tables[0].rows[0].cells], ["월급", "2500000원"])

    @unittest.skipUnless(_available("docx", "defusedxml"), "optional Office dependencies")
    def test_hwpx_preserves_cell_paragraph_breaks_and_joins_runs_within_a_paragraph(self):
        from docx import Document

        source = self.root / "amounts.hwpx"
        with ZipFile(source, "w") as package:
            package.writestr("Contents/section0.xml",
                             "<section><tbl><tr><tc><subList><p><run><t>12</t></run>"
                             "<run><t>000</t></run></p><p><run><t>18000원</t></run></p>"
                             "</subList></tc></tr></tbl></section>")
        record, = self._prepare(source)["data"]["documents"]
        self.assertEqual(record["status"], "prepared", record)
        self.assertEqual(Document(record["upload_path"]).tables[0].cell(0, 0).text, "12000\n18000원")

    @unittest.skipUnless(_available("docx", "defusedxml"), "optional Office dependencies")
    def test_hwpx_preserves_cell_addresses_and_merge_ranges(self):
        from docx import Document

        def cell(row, column, text, *, rows=1, columns=1):
            return (f'<tc><subList><p><t>{text}</t></p></subList><cellAddr rowAddr="{row}" colAddr="{column}"/>'
                    f'<cellSpan rowSpan="{rows}" colSpan="{columns}"/></tc>')

        source = self.root / "merged.hwpx"
        with ZipFile(source, "w") as package:
            package.writestr("Contents/section0.xml", "<section><tbl><tr>"
                             + cell(0, 0, "급여", rows=2) + cell(0, 1, "지급액", columns=2)
                             + "</tr><tr>" + cell(1, 2, "3000000원") + cell(1, 1, "2500000원")
                             + "</tr></tbl></section>")
        record, = self._prepare(source)["data"]["documents"]
        self.assertEqual(record["status"], "prepared", record)
        table = Document(record["upload_path"]).tables[0]
        self.assertEqual([[cell.text for cell in row.cells] for row in table.rows],
                         [["급여", "지급액", "지급액"], ["급여", "2500000원", "3000000원"]])
        self.assertIs(table.cell(0, 0)._tc, table.cell(1, 0)._tc)
        self.assertIs(table.cell(0, 1)._tc, table.cell(0, 2)._tc)

    def test_hwp_paragraph_records_skip_inline_control_without_losing_surrogate_pairs(self):
        payload = "본인😀".encode("utf-16le") + pack("<8H", 9, 0, 0, 0, 0, 0, 0, 9) + "서명".encode("utf-16le")
        self.assertEqual(list(office._hwp_records(pack("<I", (len(payload) << 20) | 67) + payload)), ["본인😀\t서명"])

    @unittest.skipUnless(_available("docx", "defusedxml"), "optional Office dependencies")
    def test_macro_enabled_word_passes_only_rebuilt_body(self):
        from docx import Document

        source = self.root / "word.docm"
        with ZipFile(source, "w") as package:
            package.writestr("[Content_Types].xml", '<Types><Override PartName="/word/document.xml" '
                             'ContentType="application/vnd.ms-word.document.macroEnabled.main+xml"/></Types>')
            package.writestr("word/document.xml", "<document><body><p><r><t>근로계약서</t></r></p></body></document>")
            package.writestr("word/vbaProject.bin", b"not forwarded")
        record, = self._prepare(source)["data"]["documents"]
        self.assertEqual(record["status"], "prepared", record)
        self.assertEqual(Document(record["upload_path"]).paragraphs[0].text, "근로계약서")
        with ZipFile(record["upload_path"]) as package:
            self.assertNotIn("word/vbaProject.bin", package.namelist())

    @unittest.skipUnless(_available("docx", "openpyxl", "python_calamine", "defusedxml"), "optional workbook dependencies")
    def test_workbook_preserves_sheet_order_and_origin(self):
        from docx import Document
        from openpyxl import Workbook

        source = self.root / "sample.xlsx"
        workbook = Workbook()
        workbook.active.title = "급여명세서"
        workbook.active["B3"] = "기본급"
        workbook.active["C3"] = 2500000
        workbook.create_sheet("빈 시트")
        workbook.create_sheet("다른 달")["A1"] = "월급"
        workbook.save(source)
        record, = self._prepare(source)["data"]["documents"]
        self.assertEqual(record["status"], "prepared", record)
        self.assertEqual([(sheet["name"], sheet["first_row"], sheet["first_column"]) for sheet in record["sheets"]],
                         [("급여명세서", 3, 2), ("다른 달", 1, 1)])
        document = Document(record["upload_path"])
        self.assertEqual([cell.text for cell in document.tables[0].rows[0].cells], ["기본급", "2500000"])

    @unittest.skipUnless(_available("openpyxl", "defusedxml"), "optional workbook dependencies")
    def test_sparse_xlsx_outside_analysis_range_is_rejected_before_reading_cells(self):
        from openpyxl import Workbook

        source = self.root / "sparse.xlsx"
        workbook = Workbook()
        workbook.active["A1"] = "기본급"
        workbook.active["A1048576"] = "범위 밖"
        workbook.save(source)
        item, = self._prepare(source)["data"]["documents"]
        self.assertEqual((item["status"], item["code"]), ("needs_input", "document_limit"), item)

    @unittest.skipUnless(_available("openpyxl", "docx", "defusedxml", "python_calamine"), "optional workbook dependencies")
    def test_excel_error_cells_are_reported_without_rejecting_literal_text(self):
        from docx import Document
        from openpyxl import Workbook

        source = self.root / "workbook-error.xlsx"
        literal = self.root / "literal.xlsx"
        workbook = Workbook()
        workbook.active.append(["실지급액", "#REF!"])
        workbook.save(source)
        workbook.active["B1"].data_type = "s"
        workbook.save(literal)
        bad, good = self._prepare(source, literal)["data"]["documents"]
        self.assertEqual((bad["status"], bad["code"]), ("needs_input", "workbook_cell_error"))
        self.assertIn("B1", bad["message"])
        self.assertNotIn("upload_path", bad)
        self.assertEqual(Document(good["upload_path"]).tables[0].cell(0, 1).text, "#REF!")

    @unittest.skipUnless(_available("docx"), "optional DOCX dependency")
    def test_delimited_korean_and_unknown_format_report_partial_preparation(self):
        csv = self.root / "salary.csv"
        csv.write_bytes("급여명세서,월급\n기본급,2500000원".encode("cp949"))
        unknown = self.root / "metadata.dat"
        unknown.write_bytes(b"data")
        result = self._prepare(csv, unknown)
        self.assertEqual(result["status"], "success")
        self.assertFalse(result["data"]["all_prepared"])
        good, bad = result["data"]["documents"]
        self.assertEqual(good["source_version"], "cp949")
        self.assertEqual(bad["code"], "unsupported_extension")

    @unittest.skipUnless(_available("pypdf"), "optional PDF dependency")
    def test_legacy_requires_converter_and_protected_pdf_stays_unprepared(self):
        from pypdf import PdfWriter

        old = self.root / "legacy.doc"
        old.write_bytes(b"synthetic input for converter contract")
        protected = self.root / "protected.pdf"
        writer = PdfWriter()
        writer.add_blank_page(200, 300)
        writer.encrypt("fixture-only")
        writer.write(protected)
        self.assertEqual([item["code"] for item in self._prepare(old, protected)["data"]["documents"]],
                         ["converter_required", "protected_document"])

        def converter(source, output):
            self.assertEqual(source.suffix, ".doc")
            writer = PdfWriter()
            writer.add_blank_page(200, 300)
            writer.write(output)

        self.assertTrue(self._prepare(old, legacy_converter=converter)["data"]["all_prepared"])

    def test_build_analysis_request_and_failed_upload_does_not_analyze_partial_case(self):
        receipts = [{"status": "success", "file_id": letter * 32, "access_token": "fixture-token"}
                    for letter in ("a", "b")]
        day = date(2026, 12, 10).isoformat()
        request = pipeline.build_analysis_request("문서 분석", day, receipts)
        self.assertEqual(request["file_ids"], ["a" * 32, "b" * 32])
        self.assertEqual(set(request["file_access_tokens"]), set(request["file_ids"]))
        with self.assertRaises(ValueError):
            pipeline.build_analysis_request("문서 분석", day, [receipts[0], receipts[0]])
        rows = [{"status": "prepared", "upload_path": f"test-{index}.docx", "index": index} for index in (1, 2)]
        chosen = iter([receipts[0], {"status": "error"}])
        result = pipeline.analyze_prepared(
            {"data": {"documents": rows}}, question="문서 분석", reference_date=day,
            upload_file=lambda _: next(chosen), analyze=lambda _: self.fail("누락된 파일로 분석했습니다."),
        )
        self.assertEqual(result["data"], {"uploaded_ids": ["a" * 32], "failed_index": 2})

    @unittest.skipUnless(_available("pypdf", "docx", "defusedxml"), "optional document dependencies")
    def test_ieumoffice_routes_hwp2_and_imports_word_before_pdf_export(self):
        from pypdf import PdfWriter

        ieumoffice = self.root / "IeumOffice.exe"
        ieumoffice.touch()
        cli = self.root / "resources" / "cli" / "genoffice.cjs"
        cli.parent.mkdir(parents=True)
        cli.touch()
        hwpai = self.root / "portable"
        for name in ("python/python.exe", "node/node.exe", "app/hwpai/__main__.py"):
            path = hwpai / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        sources = [self.root / f"{version}.hwp" for version in ("2.00", "2.10", "3.00")]
        for source in sources:
            source.write_bytes(f"HWP Document File V{source.stem} ".encode("ascii"))
        word = self.root / "legacy.doc"
        word.write_bytes(b"Word input for converter test")
        programs = []

        def execute(argv, **options):
            program = Path(argv[0]).name
            if program == "python.exe":
                out = Path(argv[argv.index("--out") + 1])
                out.mkdir()
                with ZipFile(out / "source.hwpx", "w") as package:
                    package.writestr("Contents/section0.xml", "<section><p><t>근로계약서</t></p></section>")
                programs.append((program, Path(argv[4]).suffix))
                return
            source = Path(argv[3])
            output = Path(argv[argv.index("--out") + 1])
            programs.append((program, source.suffix, output.suffix))
            if output.suffix == ".docx":
                output.touch()
            else:
                pdf = PdfWriter()
                pdf.add_blank_page(200, 300)
                pdf.write(output)
            return SimpleNamespace(stdout='{"status": "ok"}')

        converter = pipeline.ieumoffice_pdf_converter(ieumoffice, hwpai_root=hwpai)
        with patch.object(pipeline.subprocess, "run", side_effect=execute):
            result = self._prepare(*sources, word, legacy_converter=converter)
        self.assertTrue(result["data"]["all_prepared"], result)
        self.assertEqual([item["source_version"] for item in result["data"]["documents"]],
                         ["2.00", "2.10", "3.00", None])
        self.assertEqual(programs, [("python.exe", ".hwp"), ("IeumOffice.exe", ".docx", ".pdf"),
                                    ("python.exe", ".hwp"), ("IeumOffice.exe", ".docx", ".pdf"),
                                    ("IeumOffice.exe", ".hwp", ".pdf"), ("IeumOffice.exe", ".doc", ".docx"),
                                    ("IeumOffice.exe", ".docx", ".pdf")])

        with patch.object(pipeline.subprocess, "run", return_value=SimpleNamespace(stdout='{"status": "error"}')):
            failed, = self._prepare(sources[-1], legacy_converter=converter)["data"]["documents"]
        self.assertEqual(failed["code"], "converter_failed")
