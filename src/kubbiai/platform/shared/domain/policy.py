"""Authorization as a policy per context: `can(actor, action, resource)`, plus `require`."""

from __future__ import annotations

from collections.abc import Callable

from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import Forbidden

Rule = Callable[[Actor, object], bool]


class Policy:
    """A table of named rules. Unknown actions are denied."""

    rules: dict[str, Rule] = {}

    def can(self, actor: Actor, action: str, resource=None) -> bool:
        rule = self.rules.get(action)
        return bool(rule and rule(actor, resource))

    def require(self, actor: Actor, action: str, resource=None, *, code: str = "forbidden"):
        if not self.can(actor, action, resource):
            raise Forbidden(code)
