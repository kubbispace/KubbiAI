"""People: onboarding steps, profile prefill and GitHub guests (members without an account)."""

from __future__ import annotations

ONBOARDING_STEPS = ("profile", "github", "teams", "keys")
GUEST_PREFIX = "github:"


def onboarding(stored: dict | None, **steps: bool) -> dict:
    """Every step present, unknown keys dropped, the given steps applied on top."""
    current = {**dict.fromkeys(ONBOARDING_STEPS, False), **(stored or {})}
    current.update(steps)
    return {step: bool(current[step]) for step in ONBOARDING_STEPS}


def guest(github_id: int) -> str:
    return f"{GUEST_PREFIX}{github_id}"


def is_guest(subject: str) -> bool:
    return subject.startswith(GUEST_PREFIX)


def member_status(subject: str) -> str:
    return "convidado" if is_guest(subject) else "ativo"


def prefill(claims: dict) -> tuple[str | None, str | None]:
    """Display name and e-mail from verified token claims (top level or IAM `ext`), when sensible."""
    ext = claims.get("ext") if isinstance(claims.get("ext"), dict) else {}
    name = claims.get("name") or ext.get("name")
    email = claims.get("email") or ext.get("email")
    return (
        name.strip()[:200] if isinstance(name, str) and name.strip() else None,
        email if isinstance(email, str) and "@" in email else None,
    )
