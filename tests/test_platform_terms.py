"""A team's categories and components: kept per team, suggested while typing (most used first)."""

from tests.platform_fixtures import ADMIN, OTHER, THIRD, organization, platform  # noqa: F401


def item(env, team, labels, subject=ADMIN, components=None):
    created = env.post(
        subject,
        "/work/items",
        {
            "type": "story",
            "team_id": team,
            "title": "Item " + "/".join(labels),
            "labels": labels,
            **({"components": components} if components else {}),
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


def terms(env, team, subject=ADMIN, kind="label"):
    response = env.get(subject, f"/work/terms?team_id={team}&kind={kind}")
    assert response.status_code == 200, response.text
    return [(t["name"], t["uses"]) for t in response.json()["data"]]


def test_categories_are_kept_per_team_and_suggested_most_used_first(platform):  # noqa: F811
    org = organization(platform)
    secops, devsec = org["secops"]["id"], org["devsec"]["id"]
    item(platform, secops, ["backend", "conectores"])
    item(platform, secops, ["backend"], components=["gateway"])
    first = item(platform, secops, ["Frontend"])
    assert terms(platform, secops) == [("backend", 2), ("conectores", 1), ("Frontend", 1)]
    assert terms(platform, secops, kind="component") == [("gateway", 1)]
    # Another team has its own catalog.
    item(platform, devsec, ["docs"], subject=THIRD)
    assert terms(platform, devsec, subject=THIRD) == [("docs", 1)]
    assert platform.get(OTHER, f"/work/terms?team_id={devsec}").status_code == 403
    # Typing an existing term with another case keeps the team's spelling: no near-duplicates.
    again = item(platform, secops, ["BACKEND", "frontend"])
    assert again["labels"] == ["backend", "Frontend"]
    # A term stays in the catalog after the last item drops it (it was saved for the team).
    current = platform.get(ADMIN, f"/work/items/{first['key']}").json()
    patched = platform.client.patch(
        "/kubbi/platform/api/work/items/" + first["key"],
        json={"labels": []},
        headers={**platform.headers(ADMIN), "If-Match": f'"{current["version"]}"'},
    )
    assert patched.status_code == 200, patched.text
    item(platform, secops, ["rascunho"])
    platform.post(ADMIN, f"/work/items/{first['key']}/transitions", {"to_status": "cancelado"})
    assert ("rascunho", 1) in terms(platform, secops)
    # The tech lead (or an admin) takes a term out of the suggestions; items keep it.
    assert (
        platform.client.delete(
            "/kubbi/platform/api/work/terms",
            params={"team_id": secops, "kind": "label", "name": "rascunho"},
            headers=platform.headers(OTHER),
        ).status_code
        == 403
    )
    assert (
        platform.client.delete(
            "/kubbi/platform/api/work/terms",
            params={"team_id": secops, "kind": "label", "name": "rascunho"},
            headers=platform.headers(ADMIN),
        ).status_code
        == 204
    )
    assert "rascunho" not in [n for n, _ in terms(platform, secops)]
    # Using it again brings it back.
    item(platform, secops, ["rascunho"])
    assert ("rascunho", 2) in terms(platform, secops)
