"""Display name, GitHub login and photo of whoever a subject is, for API responses; for members of
the organization reading through their session, also how to reach the person (`contact`)."""

from __future__ import annotations

from kubbiai.platform.identity.domain.contact import contact

AVATAR_PATH = "/kubbi/platform/api/avatars/"
INTEGRATIONS = {"elk": "Elastic Security", "crowdstrike": "CrowdStrike Falcon", "artex": "ARTEX Security"}


class Directory:
    def __init__(
        self, people: list[dict], identities: list[dict], avatars: set[int], settings: dict | None = None
    ):
        self.people = {p["subject"]: p for p in people}
        self.avatars = avatars
        # The organization's contact settings, or None when nobody of the organization is reading.
        self.settings = settings
        self.by_id = {r["github_id"]: r for r in identities}
        self.by_login = {r["github_login"]: r["github_id"] for r in identities if r["github_login"]}
        for person in people:
            if person["github_id"] is not None:
                self.by_id.setdefault(person["github_id"], person)
                self.by_login[person["github_login"]] = person["github_id"]

    def avatar_url(self, github_id: int | None) -> str | None:
        return f"{AVATAR_PATH}{github_id}" if github_id in self.avatars else None

    def view(self, subject: str | None) -> dict | None:
        if not subject:
            return None
        person = self.people.get(subject)
        if person is not None:
            github_id, name, login = person["github_id"], person["display_name"], person["github_login"]
        elif subject.startswith("github:"):
            rest = subject[7:]
            github_id = int(rest) if rest.isdigit() else self.by_login.get(rest)
            seen = self.by_id.get(github_id) or {}
            login = seen.get("github_login") or (None if rest.isdigit() else rest)
            name = seen.get("display_name") or login or subject
        elif subject.startswith("agent:"):
            github_id, name, login = None, "Platform AI", None
        elif subject.startswith("integration:"):
            # Items opened by an alert source.
            github_id, login = None, None
            name = INTEGRATIONS.get(subject[12:], "Integration")
        else:
            github_id, name, login = None, subject, None
        return {
            "subject": subject,
            "display_name": name,
            "github_login": login,
            "avatar_url": self.avatar_url(github_id),
            **self.reach(subject),
        }

    def reach(self, subject: str) -> dict:
        """`{"contact": …}` for a member of the organization reading; nothing otherwise."""
        if self.settings is None:
            return {}
        return {"contact": contact(self.settings, self.people.get(subject))}

    def member(self, member: dict) -> dict:
        """A team member, with the photo of their GitHub identity even before they link it."""
        view = self.view(member["subject"])
        return {**view, "avatar_url": view["avatar_url"] or self.avatar_url(member["github_id"])}
