"""Items that follow external alerts (ADR 0009): Elastic Security and CrowdStrike Falcon.

The integrations context reads the sources and publishes `integrations.alerts_received` with each
alert as an OCSF-shaped payload (id, version, status, severity, item text). Here each alert is an
OCSF activity on its item:
- Create: an alert never seen opens an item (its reference is reserved first, so a source read twice
  never opens two); the SLA counts from the detection. An alert that arrives already closed opens
  the item closed, so it is on record and out of the SLA.
- Update: a new version of a known alert. A severity change moves the priority; a status change at the
  source is told in a comment.
- Close / reopen: closed at the source closes the item (its team's first "done" status); reopened at
  the source reopens it. When the team's flow refuses the move, the comment still says what happened.
Repeats (same version, re-read by the lookback) change nothing.
"""

from __future__ import annotations

import logging
import time

from kubbiai.platform.shared.domain.actor import Actor
from kubbiai.platform.shared.domain.errors import DomainError
from kubbiai.platform.work.domain.workflows import initial_status, status_of

log = logging.getLogger("kubbiai.platform")
NAMES = {"elk": "Elastic Security", "crowdstrike": "CrowdStrike Falcon", "artex": "ARTEX Security"}
CLOSED_STATUS = frozenset({3, 4, 5, 6})
ENDED = ("done", "cancelled")
SEVERITY = {0: "desconhecida", 1: "informativa", 2: "baixa", 3: "média", 4: "alta", 5: "crítica", 6: "fatal"}


class AlertIntake:
    def __init__(self, items, refs, collaboration=None):
        self.items, self.refs, self.collaboration = items, refs, collaboration

    def on_alerts(self, event) -> dict:
        data = event.data
        source = {"kind": data["kind"], "source_id": data["source_id"], "name": data["name"]}
        # The source acts in its team only, as a non-human author (never the SLA's first response).
        actor = Actor(
            subject=f"integration:{data['kind']}",
            admin=False,
            roles={data["team_id"]: "dev"},
            name=NAMES.get(data["kind"], data["name"]),
        )
        counts = {"opened": 0, "updated": 0}
        for alert in data["alerts"]:
            ref = self.refs.find(data["source_id"], alert["external_id"])
            if ref is None:
                if not alert.get("below_threshold") and self._open(actor, data, source, alert):
                    counts["opened"] += 1
            elif ref["item_id"] is not None and ref.get("version") != alert.get("version"):
                self._follow(actor, data, ref, alert)
                counts["updated"] += 1
        return counts

    # Create ------------------------------------------------------------------------------

    def _open(self, actor: Actor, data: dict, source: dict, alert: dict) -> bool:
        ref = self.refs.reserve(source, alert)
        if ref is None:
            return False
        detected = alert.get("detected_at")
        try:
            item = self.items.create(
                actor,
                {
                    "type": data["item_type"],
                    "team_id": data["team_id"],
                    "title": alert["title"],
                    "description_md": alert["description_md"],
                    "priority": alert["priority"],
                    "labels": alert["labels"],
                },
                source=data["kind"],
                # SLA from the detection, at most a week back (a misconfigured clock at the source).
                clock_from=max(detected, time.time() - 7 * 24 * 3600) if detected else None,
            )
        except DomainError as error:
            # A configuration the team changed (type archived, field now required): skip this alert,
            # keep the others; it comes back on a later read once the reference is free.
            self.refs.release(ref)
            log.warning("platform_alert_item_failed source=%s reason=%s", data["source_id"], error.code)
            return False
        except Exception:
            self.refs.release(ref)
            raise
        self.refs.attach(ref, item["id"])
        if alert.get("closed"):
            self._close(
                actor, data, item, f"Chegou já fechado em {data['name']} (status {alert.get('status')})."
            )
        return True

    # Update, close, reopen ---------------------------------------------------------------------

    def _follow(self, actor: Actor, data: dict, ref: dict, alert: dict):
        item = self.items.repo.item(ref["item_id"])
        if item is not None:
            name = data["name"]
            was_closed = ref.get("status_id") in CLOSED_STATUS
            status = alert.get("status")
            if alert.get("closed") and not was_closed:
                self._close(actor, data, item, f"Fechado em {name} (status {status}).")
            elif not alert.get("closed") and was_closed:
                self._reopen(actor, data, item, f"Reaberto em {name} (status {status}).")
            elif status and status != ref.get("external_status"):
                self._comment(
                    actor, item, f"Status em {name}: {ref.get('external_status') or '—'} → {status}."
                )
            before = ref.get("severity_id")
            if before is not None and alert.get("severity_id") != before:
                self._severity(actor, data, item, before, alert)
        self.refs.seen(ref["id"], alert)

    def _category(self, item: dict) -> str | None:
        flow = self.items.workflow_for(item["team_id"])
        return (status_of(flow, item["status"]) or {}).get("category")

    def _close(self, actor: Actor, data: dict, item: dict, text: str):
        item = self.items.repo.item(item["id"]) or item
        if self._category(item) in ENDED:
            self._comment(actor, item, text)
            return
        flow = self.items.workflow_for(item["team_id"])
        done = next((s for s in flow["statuses"] if s["category"] == "done"), None)
        if done is None:
            self._comment(actor, item, text)
            return
        try:
            self.items.transition(actor, item["key"], done["key"], comment=text, source=data["kind"])
        except DomainError:
            self._comment(actor, item, text + " O fluxo do time não deixou fechar o item automaticamente.")

    def _reopen(self, actor: Actor, data: dict, item: dict, text: str):
        item = self.items.repo.item(item["id"]) or item
        if self._category(item) not in ENDED:
            self._comment(actor, item, text)
            return
        target = initial_status(self.items.workflow_for(item["team_id"]))
        try:
            self.items.transition(actor, item["key"], target, comment=text, source=data["kind"])
        except DomainError:
            self._comment(actor, item, text + " O fluxo do time não deixou reabrir o item automaticamente.")

    def _severity(self, actor: Actor, data: dict, item: dict, before: int, alert: dict):
        text = (
            f"Severidade em {data['name']}: {SEVERITY.get(before, before)} → "
            f"{SEVERITY.get(alert.get('severity_id'), alert.get('severity_id'))}; prioridade ajustada."
        )
        try:
            self.items.patch(actor, item["key"], None, {"priority": alert["priority"]}, source=data["kind"])
        except DomainError:
            text = text.replace("; prioridade ajustada.", ".")
        self._comment(actor, item, text)

    def _comment(self, actor: Actor, item: dict, text: str):
        if self.collaboration is None:
            return
        try:
            self.collaboration.add_comment(actor, item["key"], text)
        except DomainError as error:
            log.warning("platform_alert_comment_failed item=%s reason=%s", item["key"], error.code)
