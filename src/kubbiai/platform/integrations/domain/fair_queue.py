"""Whose call goes next (ADR 0010): lanes, then a fair share between teams and between people.

- Lanes, strongest first: the platform's detections, people, then agents. Agents always keep one slot
  when they have work, so a busy morning of analysts never starves them completely (Netflix's
  partitioned limiter gives unknown traffic 1 slot for the same reason).
- Inside a lane, stride scheduling in two levels, as Temporal's task-queue fairness does
  (`pass = max(base, last + 1/weight)`): the team with the least service so far goes first, then,
  inside it, the person with the least service. A team or person that was idle re-enters at the
  current level, so idling banks no credit to jump the queue later.
- Caps per person (their agents included) and per team are checked before a call is chosen; the
  detections lane is the platform itself and is held only by the tool's ceiling.

Pure: the dispatcher keeps one instance per tool host in memory (the virtual times are only history;
losing them on a failover costs a few seconds of perfect fairness, never a wrong limit).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from kubbiai.platform.integrations.domain.limits import LANES

SYSTEM_LANE = "deteccao"
AGENT_LANE = "agente"


@dataclass(frozen=True)
class Call:
    id: int
    lane: str
    team: int | None
    user: str
    created_at: float
    # A change to the device: it also needs one of the device's write slots (ADR 0010).
    write: bool = False


@dataclass
class Usage:
    """What is running now: per person, per team and per lane."""

    by_user: Counter = field(default_factory=Counter)
    by_team: Counter = field(default_factory=Counter)
    by_lane: Counter = field(default_factory=Counter)
    writes: int = 0

    @classmethod
    def of(cls, running: list[Call]) -> Usage:
        usage = cls()
        for call in running:
            usage.add(call)
        return usage

    def add(self, call: Call):
        self.by_user[call.user] += 1
        if call.team is not None:
            self.by_team[call.team] += 1
        self.by_lane[call.lane] += 1
        self.writes += call.write


class FairQueue:
    def __init__(self):
        self.team_time: dict[object, float] = {}
        self.user_time: dict[tuple, float] = {}
        self.active_teams: set = set()
        self.active_users: set = set()

    def _refloor(self, calls: list[Call]):
        """Who just became active starts at the level of those already active: no banked credit."""
        teams = {c.team for c in calls}
        staying = self.active_teams & teams
        floor = min((self.team_time.get(t, 0.0) for t in staying), default=None)
        for team in teams - self.active_teams:
            if floor is not None:
                self.team_time[team] = max(self.team_time.get(team, 0.0), floor)
        users = {(c.team, c.user) for c in calls}
        for team in teams:
            mine = {u for u in users if u[0] == team}
            kept = self.active_users & mine
            level = min((self.user_time.get(u, 0.0) for u in kept), default=None)
            for user in mine - self.active_users:
                if level is not None:
                    self.user_time[user] = max(self.user_time.get(user, 0.0), level)
        self.active_teams, self.active_users = teams, users

    def pick(
        self,
        waiting: list[Call],
        running: list[Call],
        *,
        free: int,
        per_user: int,
        per_team: int,
        weights: dict | None = None,
        write_slots: int = 1,
    ) -> list[int]:
        """The ids to start now, in order, for `free` open slots."""
        self._refloor(waiting + running)
        usage = Usage.of(running)
        queue = sorted(waiting, key=lambda c: (c.created_at, c.id))
        taken: set[int] = set()
        granted: list[int] = []
        weights = weights or {}
        capacity = free + len(running)
        while free > 0:
            eligible = [
                c
                for c in queue
                if c.id not in taken
                and (not c.write or usage.writes < write_slots)
                and (
                    c.lane == SYSTEM_LANE
                    or (
                        usage.by_user[c.user] < per_user
                        and (c.team is None or usage.by_team[c.team] < per_team)
                    )
                )
            ]
            if not eligible:
                break
            present = {c.lane for c in eligible}
            if (
                AGENT_LANE in present
                and usage.by_lane[AGENT_LANE] == 0
                and len(present) > 1
                and capacity >= 2
            ):
                lane = AGENT_LANE
            else:
                lane = next(name for name in LANES if name in present)
            candidates = [c for c in eligible if c.lane == lane]
            if lane == SYSTEM_LANE:
                chosen = candidates[0]
            else:
                oldest: dict = {}
                for c in candidates:
                    oldest.setdefault(c.team, c.created_at)
                team = min(oldest, key=lambda t: (self.team_time.get(t, 0.0), oldest[t]))
                mine = [c for c in candidates if c.team == team]
                first: dict = {}
                for c in mine:
                    first.setdefault(c.user, c.created_at)
                user = min(first, key=lambda u: (self.user_time.get((team, u), 0.0), first[u]))
                chosen = next(c for c in mine if c.user == user)
                weight = float(weights.get(team, 1.0)) or 1.0
                self.team_time[team] = self.team_time.get(team, 0.0) + 1.0 / weight
                self.user_time[(team, user)] = self.user_time.get((team, user), 0.0) + 1.0
            taken.add(chosen.id)
            granted.append(chosen.id)
            usage.add(chosen)
            free -= 1
        return granted
