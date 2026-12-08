"""Document formats: the type comes from the bytes; Markdown, text, HTML and OpenAPI become
normalized Markdown here (PDF and DOCX are converted by an adapter)."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from io import BytesIO
from zipfile import BadZipFile, ZipFile

MAX_BYTES = 20 * 1024 * 1024
MARKDOWN, TEXT, HTML, OPENAPI = "text/markdown", "text/plain", "text/html", "application/vnd.oai.openapi"
PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
METHODS = ("get", "put", "post", "delete", "patch", "head", "options")


def _text(content: bytes) -> str | None:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def _openapi(text: str) -> dict | None:
    try:
        data = json.loads(text)
    except ValueError:
        if not re.search(r"^openapi\s*:", text, re.M):
            return None
        import yaml

        class NoAliases(yaml.SafeLoader):
            def compose_node(self, parent, index):
                if self.check_event(yaml.AliasEvent):
                    raise yaml.YAMLError("aliases_not_allowed")
                return super().compose_node(parent, index)

        try:
            data = yaml.load(text, Loader=NoAliases)  # nosec B506 - SafeLoader subclass without aliases
        except yaml.YAMLError:
            return None
    return data if isinstance(data, dict) and str(data.get("openapi", "")).startswith("3") else None


def sniff(content: bytes, filename: str = "") -> str | None:
    """Media type from the bytes (the file name only tells Markdown from plain text)."""
    if content.startswith(b"%PDF-"):
        return PDF
    if content.startswith(b"PK\x03\x04"):
        try:
            with ZipFile(BytesIO(content)) as archive:
                return DOCX if "word/document.xml" in archive.namelist() else None
        except BadZipFile:
            return None
    text = _text(content)
    if text is None or "\x00" in text:
        return None
    head = text.lstrip()[:512].lower()
    if head.startswith(("<!doctype html", "<html")) or "<body" in head:
        return HTML
    if _openapi(text) is not None:
        return OPENAPI
    if filename.lower().endswith((".md", ".markdown")) or re.search(r"^#{1,6} \S", text, re.M):
        return MARKDOWN
    return TEXT


def normalize(markdown: str) -> str:
    text = markdown.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def text_to_markdown(text: str, title: str) -> str:
    return normalize(f"# {title}\n\n{text}")


class _Html(HTMLParser):
    BLOCKS = {"p", "div", "section", "article", "br", "li", "tr", "pre", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.row, self.rows, self.cell = [], 0, None, [], None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip += 1
        elif re.fullmatch(r"h[1-6]", tag):
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag == "tr":
            self.row = []
        elif tag in ("td", "th"):
            self.cell = []
        elif tag in self.BLOCKS:
            self.out.append("\n\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("td", "th") and self.row is not None and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == "table" and self.rows:
            self.out.append("\n\n" + table(self.rows) + "\n\n")
            self.rows = []
        elif re.fullmatch(r"h[1-6]", tag):
            self.out.append("\n\n")

    def handle_data(self, data):
        if self.skip:
            return
        if self.cell is not None:
            self.cell.append(data)
        elif self.row is None:
            self.out.append(re.sub(r"\s+", " ", data))


def table(rows: list[list[str]]) -> str:
    width = max(len(r) for r in rows)
    rows = [[c.replace("|", "\\|") for c in r] + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join("---" for _ in range(width)) + " |"]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


def html_to_markdown(text: str, title: str) -> str:
    parser = _Html()
    parser.feed(text)
    body = "".join(parser.out)
    body = "\n".join(line.strip() for line in body.splitlines())
    if not re.search(r"^# ", body, re.M):
        body = f"# {title}\n\n{body}"
    return normalize(body)


def openapi_to_markdown(text: str, title: str) -> str:
    """One section per operation: method, path, summary, parameters, request body and responses."""
    spec = _openapi(text) or {}
    info = spec.get("info") or {}
    lines = [f"# {info.get('title') or title}", "", str(info.get("description") or "").strip(), ""]
    for path, item in (spec.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        for method in METHODS:
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            name = operation.get("operationId") or f"{method.upper()} {path}"
            lines += [f"## {method.upper()} {path} — {name}", ""]
            for key in ("summary", "description"):
                if operation.get(key):
                    lines += [str(operation[key]).strip(), ""]
            parameters = [*(item.get("parameters") or []), *(operation.get("parameters") or [])]
            rows = [
                [
                    str(p.get("name")),
                    str(p.get("in")),
                    "sim" if p.get("required") else "não",
                    str(p.get("description") or ""),
                ]
                for p in parameters
                if isinstance(p, dict) and "name" in p
            ]
            if rows:
                lines += [
                    "### Parâmetros",
                    "",
                    table([["nome", "em", "obrigatório", "descrição"], *rows]),
                    "",
                ]
            body = operation.get("requestBody")
            if isinstance(body, dict):
                lines += ["### Corpo", "", str(body.get("description") or "JSON conforme o esquema."), ""]
            responses = operation.get("responses") or {}
            if isinstance(responses, dict) and responses:
                rows = [[str(code), str((r or {}).get("description") or "")] for code, r in responses.items()]
                lines += ["### Respostas", "", table([["código", "descrição"], *rows]), ""]
    return normalize("\n".join(lines))


def to_markdown(content: bytes, media_type: str, title: str) -> str:
    """Markdown, text, HTML and OpenAPI; PDF and DOCX are converted by the adapter."""
    text = _text(content) or ""
    if media_type == MARKDOWN:
        return normalize(text)
    if media_type == HTML:
        return html_to_markdown(text, title)
    if media_type == OPENAPI:
        return openapi_to_markdown(text, title)
    return text_to_markdown(text, title)
