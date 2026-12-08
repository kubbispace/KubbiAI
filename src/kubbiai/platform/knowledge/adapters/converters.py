"""PDF and DOCX to Markdown.

- `LocalConverter`: pypdf (text and numbered headings; it does not rebuild tables or columns and
  cannot read scanned pages) and python-docx (headings and tables). Always available.
- `DoclingConverter`: Docling Serve over HTTP (layout, tables, OCR), off by default
  (`platform_docling_url`); when it fails the local conversion is used, with a warning.
"""

from __future__ import annotations

import asyncio
import logging
import re
from io import BytesIO

import httpx

from kubbiai.platform.knowledge.application.ports import Converted
from kubbiai.platform.knowledge.domain.formats import DOCX, PDF, normalize, table

log = logging.getLogger("kubbiai.platform")
MAX_PAGES = 500
RESPONSE_BYTES = 50_000_000
_NUMBERED = re.compile(r"^(\d+(?:\.\d+){0,4})\.?\s+(\S.{0,90})$")


class LocalConverter:
    async def convert(self, content: bytes, media_type: str, title: str, filename: str = "") -> Converted:
        if media_type == PDF:
            markdown = await asyncio.to_thread(self._pdf, content, title)
            # pypdf reads text only: PDF tables come out as plain lines, scans come out empty.
            return Converted(markdown, ["tables_not_extracted"], "pypdf")
        if media_type == DOCX:
            return Converted(await asyncio.to_thread(self._docx, content, title), [], "python-docx")
        raise ValueError("unsupported_type")

    @staticmethod
    def _pdf(content: bytes, title: str) -> str:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(content))
        lines = [f"# {title}", ""]
        for page in list(reader.pages)[:MAX_PAGES]:
            for line in (page.extract_text() or "").splitlines():
                stripped = line.strip()
                numbered = _NUMBERED.match(stripped)
                # Numbered short lines without a final period are section titles ("2.1 Contenção").
                if numbered and not stripped.endswith("."):
                    lines += ["", "#" * min(6, numbered[1].count(".") + 2) + " " + stripped, ""]
                else:
                    lines.append(stripped)
        return normalize("\n".join(lines))

    @staticmethod
    def _docx(content: bytes, title: str) -> str:
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        document = Document(BytesIO(content))
        lines = []
        for element in document.element.body.iterchildren():
            tag = element.tag.rsplit("}", 1)[-1]
            if tag == "p":
                paragraph = Paragraph(element, document)
                style = (paragraph.style.name if paragraph.style is not None else "") or ""
                found = re.search(r"(?:Heading|Título)\s*(\d)", style)
                text = paragraph.text.strip()
                if not text:
                    continue
                if style == "Title":
                    lines += ["", "# " + text, ""]
                elif found:
                    lines += ["", "#" * min(6, int(found[1]) + 1) + " " + text, ""]
                else:
                    lines += [text, ""]
            elif tag == "tbl":
                rows = [[cell.text.strip() for cell in row.cells] for row in Table(element, document).rows]
                if rows:
                    lines += ["", table(rows), ""]
        body = "\n".join(lines)
        if not re.search(r"^# ", body, re.M):
            body = f"# {title}\n\n{body}"
        return normalize(body)


class DoclingConverter:
    """Docling Serve (`POST /v1/convert/file`, Markdown out). PDFs go to Docling; DOCX stays local."""

    def __init__(self, url: str, fallback: LocalConverter, *, transport=None, verify=True, timeout=300):
        self.url, self.fallback = url.rstrip("/"), fallback
        self.http = httpx.AsyncClient(
            transport=transport, verify=verify, timeout=httpx.Timeout(15, read=timeout), trust_env=False
        )

    async def convert(self, content: bytes, media_type: str, title: str, filename: str = "") -> Converted:
        if media_type != PDF:
            return await self.fallback.convert(content, media_type, title, filename)
        try:
            response = await self.http.post(
                self.url + "/v1/convert/file",
                files={"files": (filename or "document.pdf", content, media_type)},
                data={
                    "to_formats": "md",
                    "do_ocr": "true",
                    "table_mode": "accurate",
                    "image_export_mode": "placeholder",
                },
            )
            if response.status_code >= 400 or len(response.content) > RESPONSE_BYTES:
                raise ValueError(f"docling_http_{response.status_code}")
            markdown = (response.json().get("document") or {}).get("md_content") or ""
            if not markdown.strip():
                raise ValueError("docling_empty")
        except (httpx.HTTPError, ValueError, TypeError, AttributeError) as error:
            log.warning(
                "platform_knowledge_docling_failed reason=%s", str(error)[:80] or type(error).__name__
            )
            converted = await self.fallback.convert(content, media_type, title, filename)
            return Converted(
                converted.markdown, ["docling_unavailable", *converted.warnings], converted.converter
            )
        if not re.search(r"^# ", markdown, re.M):
            markdown = f"# {title}\n\n{markdown}"
        return Converted(normalize(markdown), [], "docling")

    async def aclose(self):
        await self.http.aclose()
