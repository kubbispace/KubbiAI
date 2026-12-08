"""Typed links between items. One row per link; the inverse is derived."""

from __future__ import annotations

from kubbiai.platform.shared.domain.errors import Invalid

LINK_TYPES = {
    "blocks": {"name": "Bloqueio", "outward": "bloqueia", "inward": "é bloqueado por"},
    "relates": {"name": "Relação", "outward": "relaciona-se com", "inward": "relaciona-se com"},
    "duplicates": {"name": "Duplicata", "outward": "duplica", "inward": "é duplicado por"},
    "causes": {"name": "Causa", "outward": "causa", "inward": "é causado por"},
}


def oriented(link_type: str, direction: str, item_id: int, other_id: int) -> tuple[int, int]:
    """(source, target) of a link asked from one item's side."""
    if link_type not in LINK_TYPES:
        raise Invalid("unknown_link_type")
    if direction not in ("outward", "inward"):
        raise Invalid("invalid_direction")
    if item_id == other_id:
        raise Invalid("self_link")
    return (item_id, other_id) if direction == "outward" else (other_id, item_id)


def describe(link: dict, item_id: int) -> tuple[str, int]:
    """(label seen from `item_id`, the other item's id)."""
    names = LINK_TYPES.get(link["link_type"], {"outward": link["link_type"], "inward": link["link_type"]})
    if link["source_id"] == item_id:
        return names["outward"], link["target_id"]
    return names["inward"], link["source_id"]
