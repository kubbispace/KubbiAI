"""XML answers as dicts (ADR 0010): the PAN-OS XML API answers `<response status="success">…`.

The shape is the usual XML-to-JSON one (as pan-os-python and xmltodict give it): attributes as
`@name`, text as the value (or `#text` next to attributes), repeated tags as lists. A document with a
DOCTYPE or an entity declaration is refused outright: tool answers never need them, and refusing them
closes entity-expansion attacks without a third-party parser.
"""

from __future__ import annotations

import xml.etree.ElementTree as ElementTree  # noqa: S405 - DOCTYPE/ENTITY refused before parsing  # nosec B405

MAX_BYTES = 8_000_000


class XmlError(ValueError):
    pass


def _node(element) -> object:
    children = list(element)
    text = (element.text or "").strip()
    if not children and not element.attrib:
        return text
    node: dict = {f"@{k}": v for k, v in element.attrib.items()}
    for child in children:
        value = _node(child)
        if child.tag in node:
            if not isinstance(node[child.tag], list):
                node[child.tag] = [node[child.tag]]
            node[child.tag].append(value)
        else:
            node[child.tag] = value
    if text:
        node["#text"] = text
    return node


def to_dict(raw: bytes | str) -> dict:
    data = raw.encode() if isinstance(raw, str) else bytes(raw)
    if len(data) > MAX_BYTES:
        raise XmlError("too_large")
    head = data[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in data.upper():
        raise XmlError("doctype_refused")
    try:
        root = ElementTree.fromstring(data)  # noqa: S314 - no DOCTYPE or entities (checked above)  # nosec B314
    except ElementTree.ParseError as error:
        raise XmlError("invalid_xml") from error
    return {root.tag: _node(root)}
