"""Custom field options: the team adds a choice from the item when the field is open to it."""

from tests.platform_fixtures import ADMIN, OTHER, THIRD, organization, platform  # noqa: F401


def field(env, key, subject=ADMIN):
    found = [f for f in env.get(subject, "/work/config/fields").json()["data"] if f["key"] == key]
    assert found, key
    return found[0]


def add(env, field_id, label, subject):
    return env.post(subject, f"/work/config/fields/{field_id}/options", {"label": label})


def test_datacenters_and_who_may_add_a_choice(platform):  # noqa: F811
    organization(platform)
    datacenter = field(platform, "datacenter")
    labels = [o["label"] for o in datacenter["options"]]
    # Generic Kubernetes zones: Central + Zone 1..5; a new zone can be added by the team from an item.
    assert "Central" in labels and "Zone 1" in labels
    assert datacenter["open_options"] is True
    # A team member adds Zone 8: a stable id from the label, recorded once.
    added = add(platform, datacenter["id"], "Zone 8", OTHER)
    assert added.status_code == 200, added.text
    assert added.json()["created"] is True and added.json()["option"]["id"] == "zone-8"
    again = add(platform, datacenter["id"], "zone 8", THIRD).json()
    assert again["created"] is False and again["option"]["label"] == "Zone 8"
    # A field closed to it: only an admin adds (organization field).
    area = field(platform, "area_solicitante")
    assert area["open_options"] is False
    refused = add(platform, area["id"], "Legal", OTHER)
    assert refused.status_code == 403 and refused.json()["detail"] == "options_closed"
    assert add(platform, area["id"], "Legal", ADMIN).json()["created"] is True
    # Archived choices are not brought back by typing them: whoever configures restores.
    options = [{**o, "archived": o["id"] == "zone-8"} for o in field(platform, "datacenter")["options"]]
    patched = platform.client.patch(
        "/kubbi/platform/api/work/config/fields/" + str(datacenter["id"]),
        json={"options": options},
        headers=platform.headers(ADMIN),
    )
    assert patched.status_code == 200, patched.text
    assert add(platform, datacenter["id"], "Zone 8", OTHER).status_code == 409
    # The admin closes the field to the team; people can no longer add.
    closed = platform.client.patch(
        "/kubbi/platform/api/work/config/fields/" + str(datacenter["id"]),
        json={"open_options": False},
        headers=platform.headers(ADMIN),
    )
    assert closed.status_code == 200 and closed.json()["open_options"] is False
    assert add(platform, datacenter["id"], "Zone 9", OTHER).status_code == 403
    # Cascades are shaped only by whoever configures them.
    nature = field(platform, "natureza_demanda")
    assert add(platform, nature["id"], "Outra", ADMIN).status_code == 422
