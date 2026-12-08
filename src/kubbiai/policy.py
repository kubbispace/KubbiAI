import hashlib
from pathlib import Path

from kubbiai.models import Asset, Identity, Policy


class Denied(Exception):
    """No sensitive details in exceptions sent to callers."""


class PolicyStore:
    def __init__(self, path: Path):
        self.path = path
        self._signature = None
        self._policy = None

    def load(self) -> Policy:
        # Check every authorization point; immutable atomic publications invalidate
        # parsed policy immediately without reparsing the full catalogue per SSE chunk.
        stat = self.path.stat()
        signature = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
        if self._policy is None or self._signature != signature:
            parsed = Policy.model_validate_json(self.path.read_text())
            self._policy, self._signature = parsed, signature
        return self._policy


def identity(policy: Policy, subject: str) -> Identity:
    current = policy.identities.get(subject)
    if current is None or not current.enabled:
        raise Denied()
    return current


def permits(policy: Policy, subject: str, tenant: str, edge: str, role: str, tool: str | None = None) -> bool:
    try:
        current = identity(policy, subject)
    except Denied:
        return False
    return any(
        g.tenant == tenant and g.edge == edge and role in g.roles and (tool is None or tool in g.tools)
        for g in current.grants
    )


def asset_by_id(policy: Policy, asset_id: str) -> Asset:
    asset = next((a for a in policy.assets if a.id == asset_id and a.enabled), None)
    if asset is None:
        raise Denied()
    return asset


def fingerprint(asset: Asset) -> str:
    # Preserve pre-IAM asset bindings until an explicit administrative tenant is added.
    exclude = {"iam_tenant"} if asset.iam_tenant is None else set()
    return hashlib.sha256(asset.model_dump_json(exclude=exclude).encode()).hexdigest()
