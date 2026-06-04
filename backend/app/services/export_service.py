"""DOCX and PDF export with optional branding."""

from datetime import datetime, timezone
from pathlib import Path
import re
from uuid import uuid4

from docx import Document
from docx.shared import Inches, Pt, RGBColor
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from app.core.config import get_settings
from app.core.logging_config import get_logger

logger = get_logger(__name__)


def sanitize_filename_part(value: str, fallback: str = "contract") -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._")
    return safe or fallback


def _safe_export_path(directory: Path, filename: str) -> Path:
    directory = directory.resolve()
    path = (directory / filename).resolve()
    if directory not in path.parents and path != directory:
        raise ValueError(f"Refusing to export outside configured directory: {path}")
    return path


class ExportService:
    def export(
        self,
        text: str,
        job_id: str,
        fmt: str = "docx",
        branding: dict | None = None,
    ) -> tuple[Path, str]:
        branding = branding or {}
        settings = get_settings()
        settings.ensure_directories()

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        ext = "docx" if fmt.lower() == "docx" else "pdf"
        safe_job_id = sanitize_filename_part(job_id[:8], fallback=str(uuid4())[:8])
        filename = sanitize_filename_part(f"contract_{safe_job_id}_{timestamp}") + f".{ext}"
        output_path = _safe_export_path(settings.exports_dir, filename)

        logger.info("export_start", job_id=job_id, format=ext, path=str(output_path))
        if ext == "docx":
            self._export_docx(text, output_path, branding)
        else:
            self._export_pdf(text, output_path, branding)

        logger.info("export_complete", job_id=job_id, format=ext, path=str(output_path))
        return output_path, filename

    def _export_docx(self, text: str, path: Path, branding: dict) -> None:
        doc = Document()
        company = branding.get("company_name", "")
        logo_path = branding.get("logo_path")

        if logo_path and Path(logo_path).exists():
            doc.add_picture(logo_path, width=Inches(1.5))

        if company:
            title = doc.add_heading(company, level=0)
            if branding.get("primary_color"):
                try:
                    color = branding["primary_color"].lstrip("#")
                    r, g, b = int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)
                    for run in title.runs:
                        run.font.color.rgb = RGBColor(r, g, b)
                except (ValueError, IndexError):
                    pass

        for block in text.split("\n\n"):
            block = block.strip()
            if not block:
                continue
            if block.isupper() and len(block) < 80:
                doc.add_heading(block, level=2)
            else:
                para = doc.add_paragraph(block)
                for run in para.runs:
                    run.font.size = Pt(11)

        footer_text = branding.get("footer_text", "")
        if footer_text:
            doc.add_paragraph()
            footer = doc.add_paragraph(footer_text)
            footer.runs[0].font.size = Pt(9)

        doc.save(str(path))

    def _export_pdf(self, text: str, path: Path, branding: dict) -> None:
        doc = SimpleDocTemplate(
            str(path),
            pagesize=letter,
            rightMargin=inch,
            leftMargin=inch,
            topMargin=inch,
            bottomMargin=inch,
        )
        styles = getSampleStyleSheet()
        heading_style = ParagraphStyle(
            "CustomHeading",
            parent=styles["Heading2"],
            fontSize=12,
            spaceAfter=6,
        )
        body_style = ParagraphStyle(
            "CustomBody",
            parent=styles["Normal"],
            fontSize=11,
            leading=14,
            spaceAfter=10,
        )

        story = []
        company = branding.get("company_name", "")
        if company:
            story.append(Paragraph(company, styles["Title"]))
            story.append(Spacer(1, 12))

        for block in text.split("\n\n"):
            block = block.strip()
            if not block:
                continue
            safe = block.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            if block.isupper() and len(block) < 80:
                story.append(Paragraph(safe, heading_style))
            else:
                story.append(Paragraph(safe.replace("\n", "<br/>"), body_style))

        footer = branding.get("footer_text", "")
        if footer:
            story.append(Spacer(1, 24))
            story.append(Paragraph(footer, styles["Normal"]))

        doc.build(story)


_export_service: ExportService | None = None


def get_export_service() -> ExportService:
    global _export_service
    if _export_service is None:
        _export_service = ExportService()
    return _export_service
