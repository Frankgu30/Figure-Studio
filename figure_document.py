"""Read all extractable document text locally. No model calls, Office automation or network."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

LIMIT = 64 * 1024 * 1024


def pdf_text(path: Path) -> tuple[str, int, int]:
    from pypdf import PdfReader
    reader = PdfReader(path)
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("请先解除 PDF 密码保护。")
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    return "\n\n".join(pages).strip(), len(pages), pages.count("")


def docx_text(path: Path) -> str:
    with ZipFile(path) as archive:
        info = archive.getinfo("word/document.xml")
        if info.file_size > LIMIT:
            raise ValueError("Word 正文过大，请只上传论文方法部分。")
        xml = archive.read(info)
    if b"<!DOCTYPE" in xml.upper():
        raise ValueError("无法读取含有 DTD 的 Word 文稿。")
    root = ET.fromstring(xml)
    ns = root.tag.removesuffix("document")
    paragraphs = []
    for paragraph in root.iter(ns + "p"):
        # Keep visible runs, hyperlinks and the textual parts of Office Math.
        parts = []
        for node in paragraph.iter():
            tag = node.tag.split("}")[-1]
            if tag == "t":
                parts.append(node.text or "")
            elif tag in ("br", "cr", "tab"):
                parts.append("\t" if tag == "tab" else "\n")
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs).strip()


def tex_text(path: Path) -> str:
    """Read source verbatim. Never compile TeX or expand external files."""
    raw = path.read_bytes()
    if b"\x00" not in raw:
        for encoding in ("utf-8-sig", "gb18030"):
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                continue
    raise ValueError("无法读取 LaTeX 源码，请将 .tex 文件另存为 UTF-8 文本。")


def read_document(path: Path) -> tuple[str, int, int]:
    """Return the full text, physical PDF page count and number of textless pages."""
    if path.stat().st_size > LIMIT:
        raise ValueError("文件超过 64 MB，请只上传论文方法部分。")
    try:
        if path.suffix.lower() == ".docx":
            result = docx_text(path), 0, 0
        elif path.suffix.lower() == ".pdf":
            result = pdf_text(path)
        elif path.suffix.lower() == ".tex":
            result = tex_text(path), 0, 0
        else:
            raise ValueError("请上传 PDF、Word .docx 或 LaTeX .tex 文件。")
    except (BadZipFile, KeyError, ET.ParseError) as exc:
        raise ValueError("无法读取文件，请检查是否已加密或损坏。") from exc
    if not result[0].strip():
        if path.suffix.lower() == ".tex":
            raise ValueError("LaTeX 文件为空，请上传包含方法正文的 .tex 文件。")
        raise ValueError("没有可提取文字。扫描件请先做 OCR，也可直接粘贴方法正文。")
    return result


def extract_local(path: str, python: Path) -> tuple[str, int, int]:
    """Keep PDF parsing isolated. New base installations include pypdf."""
    if Path(path).suffix.lower() in (".tex", ".docx"):
        return read_document(Path(path))
    if not python.is_file():
        raise ValueError("缺少 PDF 解析环境，请运行 install.bat 修复基础环境。")
    try:
        result = subprocess.run([str(python), "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), path],
                                encoding="utf-8", errors="replace", capture_output=True, timeout=120,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise ValueError("论文解析超时，请只上传论文方法部分或直接粘贴正文。") from None
    if result.returncode:
        raise ValueError(result.stdout.strip()[:300] or "未能解析论文，请检查文件格式。")
    return tuple(json.loads(result.stdout))


if __name__ == "__main__":
    try:
        print(json.dumps(read_document(Path(sys.argv[1])), ensure_ascii=False))
    except ValueError as exc:
        print(str(exc))
        sys.exit(1)
    except Exception:
        print("文件无法解析，请检查加密、格式和文字层，或将方法正文直接粘贴到输入框。")
        sys.exit(1)
