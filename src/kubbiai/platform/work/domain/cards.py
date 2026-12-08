"""Cards: key, placement (product, team, repository) and the team the refinement suggests."""

from __future__ import annotations

import re
import unicodedata

from kubbiai.platform.shared.domain.errors import Invalid

TEAM_LINE = re.compile(r"^\s*(?:Suggested team|Time sugerido):\s*(\d{1,9})\s*$", re.M)


def key_prefix(product: dict | None) -> str:
    """`<PRODUCT_KEY>-<n>`, or `REQ-<n>` without a product."""
    return product["key"] if product else "REQ"


def placement(
    product: dict | None, team: dict | None, team_id: int | None, repo: str | None, team_repos: list[str]
) -> tuple[int | None, str | None]:
    """Team and repository of a new card, checked against each other: a product belongs to a team
    and groups repositories; a repository must belong to the product or to the team."""
    if product is not None and team_id is not None and product["team_id"] not in (None, team_id):
        raise Invalid("product_not_in_team")
    if product is not None and team_id is None:
        team_id = product["team_id"]
    if team_id is not None and (team is None or team["archived"]):
        raise Invalid("unknown_team")
    if repo is not None:
        allowed = set(product["repos"]) if product else set()
        allowed |= set(team_repos)
        if repo not in allowed:
            raise Invalid("repo_not_in_team")
    elif product is not None and len(product["repos"]) == 1:
        repo = product["repos"][0]
    return team_id, repo


def _plain(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def suggest_team(text: str, catalog: list[dict]) -> int | None:
    """Lexical fallback: the team whose own and product descriptions share most words with the text."""
    words = set(re.findall(r"[a-z0-9]{4,}", _plain(text)))
    best, best_score = None, 0
    for team in catalog:
        described = " ".join(
            str(team.get(k) or "")
            for k in ("name", "description", "product", "product_key", "product_description")
        )
        score = len(words & set(re.findall(r"[a-z0-9]{4,}", _plain(described))))
        if score > best_score:
            best, best_score = team["id"], score
    if best is None and catalog:
        best = catalog[0]["id"]
    return best


def suggested_team_line(text: str) -> int | None:
    found = TEAM_LINE.search(text)
    return int(found[1]) if found else None


def replace_team_line(text: str, team: dict | None, product: dict | None) -> str:
    """The id line is a protocol between the prompt and the workflow; people read names."""
    if team is None:
        return TEAM_LINE.sub("", text).rstrip() + "\n"
    label = f"Responsible team: {team['name']}" + (f" ({product['name']})" if product else "")
    return TEAM_LINE.sub(label, text, count=1)


def assignment(team: dict, card_repo: str | None) -> tuple[dict | None, str | None]:
    """Product and repository that follow from the suggested team, when unambiguous."""
    product = team["products"][0] if len(team["products"]) == 1 else None
    repo = card_repo
    if repo is None and product and len(product["repos"]) == 1:
        repo = product["repos"][0]
    elif repo is None and len(team["repos"]) == 1:
        repo = team["repos"][0]
    return product, repo
