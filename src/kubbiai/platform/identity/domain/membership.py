"""How a GitHub team's member list becomes the platform team's members (pure plan, no I/O).

Maintainers are tech leads and members are devs, unless a tech lead fixed the role on the platform
(`role_locked`). Guests keep the name found on their GitHub profile. Only memberships that came
from GitHub leave with it; approved join requests stay.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kubbiai.platform.identity.domain.people import guest, is_guest
from kubbiai.platform.shared.domain.roles import from_github


@dataclass
class MembershipPlan:
    inserts: list[dict] = field(default_factory=list)
    updates: list[tuple[str, dict]] = field(default_factory=list)
    deletes: list[str] = field(default_factory=list)
    roles_changed: int = 0


def plan_members(
    current: dict[str, dict], github_members: list[dict], linked: dict[int, tuple]
) -> MembershipPlan:
    """`current`: subject -> member row; `linked`: github id -> (subject, display name)."""
    plan = MembershipPlan()
    wanted = {}
    for item in github_members:
        subject, name = linked.get(item["id"], (guest(item["id"]), item["login"]))
        wanted[subject] = {
            "display_name": name,
            "role": from_github(item["role"]),
            "github_id": item["id"],
            "github_login": item["login"],
        }
    for subject, values in wanted.items():
        row = current.get(subject)
        if row is None:
            plan.inserts.append({"subject": subject, "source": "github", "role_locked": False, **values})
            continue
        skip = ("role", "display_name") if is_guest(subject) else ("role",)
        changes = {k: v for k, v in values.items() if k not in skip}
        if not row["role_locked"] and row["role"] != values["role"]:
            changes["role"] = values["role"]
            plan.roles_changed += 1
        plan.updates.append((subject, changes))
    plan.deletes = [s for s, row in current.items() if s not in wanted and row["source"] == "github"]
    return plan
