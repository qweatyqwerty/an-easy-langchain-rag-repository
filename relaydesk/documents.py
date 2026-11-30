import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath
from xml.etree import ElementTree

from pypdf import PdfReader

FILE_BYTES = 8 * 1024 * 1024
MAX_CHUNKS = 240
TYPES = {".md", ".txt", ".pdf", ".docx"}
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


@dataclass(frozen=True)
class Section:
    location: str
    text: str


def clean(text: str) -> str:
    return " ".join(text.split())


def filename_only(name: str) -> str:
    return PurePosixPath(name.replace("\\", "/")).name[:180]


def text_sections(text: str, markdown: bool) -> list[Section]:
    sections = []
    start = 1
    heading = ""
    lines = []
    fence = ""
    for number, line in enumerate(text.splitlines(), 1):
        marker = FENCE.match(line) if markdown else None
        if marker and not fence:
            fence = marker[1]
        elif marker and marker[1].startswith(fence) and not line[marker.end():].strip():
            fence = ""
        match = HEADING.match(line) if markdown and not fence else None
        if match:
            sections.append(Section(f"{heading} · 第 {start}–{number - 1} 行" if heading else
                                    f"第 {start}–{number - 1} 行", "\n".join(lines)))
            heading = match[1]
            lines = []
            start = number
        else:
            lines.append(line)
    end = start + max(0, len(lines) - int(not heading))
    label = f"第 {start}–{end} 行"
    sections.append(Section(f"{heading} · {label}" if heading else label, "\n".join(lines)))
    return sections


def docx_sections(data: bytes) -> list[Section]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        member = archive.getinfo("word/document.xml")
        if member.file_size > FILE_BYTES:
            raise ValueError("Word 正文超过解析上限。")
        xml = archive.read(member)
        root = ElementTree.fromstring(xml)
    return [
        Section(f"段落 {index}", "".join(text.text or "" for text in node.iter(WORD_NS + "t")))
        for index, node in enumerate(root.iter(WORD_NS + "p"), 1)
    ]


def parse_document(name: str, data: bytes) -> list[Section]:
    suffix = PurePosixPath(name).suffix.lower()
    if suffix not in TYPES:
        raise ValueError("仅支持 Markdown、TXT、可提取文本的 PDF 和 DOCX。")
    if not data or len(data) > FILE_BYTES:
        raise ValueError("文件不能为空，且不得超过 8 MiB。")
    try:
        if suffix in {".md", ".txt"}:
            sections = text_sections(data.decode("utf-8-sig"), suffix == ".md")
        elif suffix == ".pdf":
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted or len(reader.pages) > 120:
                raise ValueError("PDF 需要解密，且不能超过 120 页。")
            sections = [
                Section(f"第 {number} 页", page.extract_text() or "")
                for number, page in enumerate(reader.pages, 1)
            ]
        else:
            sections = docx_sections(data)
    except UnicodeDecodeError as exc:
        raise ValueError("文本文件需要使用 UTF-8 编码。") from exc
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("无法提取文件正文，请检查文件格式。") from exc

    chunks = []
    for section in sections:
        text = clean(section.text)
        start = 0
        while start < len(text):
            end = min(start + 650, len(text))
            if end < len(text):
                boundary = max(text.rfind(mark, start + 420, end) for mark in "。！？.!? ")
                if boundary >= 0:
                    end = boundary + 1
            chunks.append(Section(section.location, text[start:end].strip()))
            if len(chunks) > MAX_CHUNKS:
                raise ValueError(f"文件超过 {MAX_CHUNKS} 个可索引片段。")
            if end == len(text):
                break
            start = end - 72
    if not chunks:
        raise ValueError("文件没有可提取文本。扫描版 PDF 请先转换成文本版。")
    return chunks
