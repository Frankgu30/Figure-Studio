"""Offline tests for paper import, whole-document extraction and model prompts."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from figure_caption import draft_caption
from figure_document import extract_local, read_document
from figure_workflow import EDITOR, ROOT


class PaperImportTests(unittest.TestCase):
    def test_tex_preserves_source_without_expanding_files(self):
        source = "% 注释\n\\section{方法}\n输入 $x_i$，输出 $\\alpha^2$。\n\\input{private}\n\\include{other}\n"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "private.tex").write_text("unrelated text", encoding="utf8")
            for encoding in ("utf-8", "utf-8-sig", "gb18030"):
                path = root / "方法.tex"
                path.write_bytes(source.encode(encoding))
                self.assertEqual(extract_local(str(path), root / "missing-python"), (source, 0, 0))

    def test_empty_or_binary_tex(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "empty.tex"
            for content in (b" \n\n", b"\x00\x01", b"\xff"):
                path.write_bytes(content)
                with self.assertRaisesRegex(ValueError, "LaTeX"):
                    read_document(path)

    def test_native_docx(self):
        xml = """<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
        <w:body>
        <w:p><w:pPr><w:pStyle w:val="TOC1"/></w:pPr><w:r><w:t>研究方法</w:t></w:r></w:p>
        <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>研究方法</w:t></w:r></w:p>
        <w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>特征</w:t></w:r><w:r><w:t>提取</w:t></w:r></w:p>
        <w:p><w:r><w:t>输入图像 I。</w:t></w:r></w:p>
        <w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>双路融合</w:t></w:r></w:p>
        <w:tbl><w:tr><w:tc><w:p><w:r><w:t>合并两路。</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
        <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>评测分析</w:t></w:r></w:p>
        <w:p><w:r><w:t>实验数据。</w:t></w:r></w:p>
        </w:body></w:document>"""
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "论文.docx"
            with ZipFile(p, "w") as archive:
                archive.writestr("word/document.xml", xml.encode())
            full = "研究方法\n研究方法\n特征提取\n输入图像 I。\n双路融合\n合并两路。\n评测分析\n实验数据。"
            self.assertEqual(read_document(p), (full, 0, 0))
            if EDITOR.exists():
                self.assertEqual(extract_local(str(p), EDITOR), (full, 0, 0))

    def test_docx_without_headings(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "method.docx"
            with ZipFile(path, "w") as archive:
                archive.writestr("word/document.xml", "<document><p><t>First</t></p><p><t>Last</t></p></document>")
            self.assertEqual(read_document(path)[0], "First\nLast")

    @patch("pypdf.PdfReader")
    def test_pdf_includes_all_pages_and_reports_empty_pages(self, reader):
        from unittest.mock import Mock
        reader.return_value.is_encrypted = False
        pages = [Mock() for _ in range(4)]
        reader.return_value.pages = pages
        for page, text in zip(pages, ("Opening\n1", "Methods\nx = y", None, "Results\nLast")):
            page.extract_text.return_value = text
        from figure_document import pdf_text
        self.assertEqual(pdf_text(Path("sample.pdf")), ("Opening\n1\n\nMethods\nx = y\n\n\n\nResults\nLast", 4, 1))

    def test_local_sample_pdfs(self):
        paths = [p for p in ROOT.glob("*.pdf") if p.name.startswith(("20683_", "Figtree"))]
        if not paths or not EDITOR.exists():
            self.skipTest("Local PDF fixtures not installed")
        from pypdf import PdfReader
        for path in paths:
            text, pages, empty = extract_local(str(path), EDITOR)
            original = [(page.extract_text() or "").strip() for page in PdfReader(path).pages]
            self.assertEqual(pages, len(original))
            self.assertEqual(empty, original.count(""))
            self.assertEqual(text, "\n\n".join(original).strip())
            self.assertGreater(len(text), 2500)

    def test_bad_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "invalid.docx"
            path.write_bytes(b"invalid")
            with self.assertRaises(ValueError):
                read_document(path)
            with ZipFile(path, "w") as archive:
                archive.writestr("word/document.xml", "<document/>")
            with self.assertRaisesRegex(ValueError, "OCR"):
                read_document(path)


class CaptionTests(unittest.TestCase):
    @patch.dict(os.environ, FIGURE_API_KEY="other-session")
    @patch("figure_models.api_call")
    def test_edited_method_only(self, call):
        call.return_value = {"choices": [{"message": {"content": "  Feature fusion.  "}}]}
        config = {"mode": "mixed", "routes": {"text": {"backend": "api", "model": "writer"}}}
        out = draft_caption("我的手动修改", "英文", config, "this-session")
        self.assertEqual(out, "Feature fusion.")
        route, role, payload = call.call_args.args
        self.assertEqual((role, route.key, route.model), ("text", "this-session", "writer"))
        self.assertEqual(os.environ["FIGURE_API_KEY"], "other-session")
        self.assertIn("英文", payload["messages"][0]["content"])
        self.assertEqual(json.loads(payload["messages"][1]["content"]),
                         {"方法正文": "我的手动修改"})

    @patch("shutil.which", return_value="mock.exe")
    @patch("figure_codex.codex_turn")
    def test_codex_and_missing_information(self, call, _):
        with self.assertRaises(ValueError):
            draft_caption("", "中文", {}, "")
        call.assert_not_called()
        call.return_value = {"choices": [{"message": {"content": "INSUFFICIENT_SOURCE"}}]}
        with self.assertRaisesRegex(ValueError, "补充"):
            draft_caption("方法 A", "中文", {}, "")
        self.assertFalse(call.call_args.args[1].exists())
        call.return_value = {"choices": [{"message": {"content": "方法 A 示意图。"}}]}
        self.assertEqual(draft_caption("方法 A", "中文", {}, ""), "方法 A 示意图。")


if __name__ == "__main__":
    unittest.main()
