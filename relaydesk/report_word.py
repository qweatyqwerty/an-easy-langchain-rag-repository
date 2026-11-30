from io import BytesIO
from pathlib import Path
import re

from docxtpl import DocxTemplate

WORD_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TEMPLATE = Path(__file__).resolve().parent / "templates" / "support-report.docx"
INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def render_report(code: str, report: dict) -> bytes:
    template = DocxTemplate(TEMPLATE)
    sections = [{"title": item["title"],
                 "paragraphs": INVALID_XML.sub("", item["body"]).splitlines()}
                for item in report["sections"]]
    template.render({"code": code, "report": report["version"], "case_revision": report["case_revision"],
                     "case_title": INVALID_XML.sub("", report["case_title"]), "issued": report["created_at"][:10],
                     "sections": sections}, autoescape=True)
    output = BytesIO()
    template.save(output)
    return output.getvalue()
