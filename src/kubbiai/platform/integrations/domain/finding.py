"""A source record as an OCSF Detection Finding (class_uid 2004), and the item it becomes (ADR 0009).

Only the subset the platform uses: `finding_info` (uid, title, desc, src_url, times, analytic, types),
`severity_id` (0 Unknown … 5 Critical, 6 Fatal), `status_id` (1 New, 2 In Progress, 3 Suppressed,
4 Resolved, 5 Archived, 6 Deleted, 99 Other), device, user, MITRE `attacks` and observables. The
manifest's `mapping` block says where each comes from; the item reads only the Finding.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlsplit

from kubbiai.platform.integrations.domain.template import TemplateError, parse_time, pick, render

SEVERITY = {0: "desconhecida", 1: "informativa", 2: "baixa", 3: "média", 4: "alta", 5: "crítica", 6: "fatal"}
SEVERITY_KEYS = {"informational": 1, "low": 2, "medium": 3, "high": 4, "critical": 5}
STATUS = {
    1: "nova",
    2: "em andamento",
    3: "suprimida",
    4: "resolvida",
    5: "arquivada",
    6: "apagada",
    99: "outro",
}
CLOSED = frozenset({3, 4, 5, 6})
# Item priority (1 Muito alta … 5 Muito baixa) from the severity.
PRIORITY = {6: 1, 5: 1, 4: 2, 3: 3, 2: 4, 1: 5, 0: 3}
MITRE = re.compile(r"^(TA\d{4}|T\d{4}(\.\d{3})?)$")
SCALARS = (
    "uid",
    "title",
    "desc",
    "src_url",
    "created_time",
    "modified_time",
    "severity_id",
    "status",
    "status_id",
    "risk_score",
    "rule_name",
    "rule_uid",
    "rule_type",
    "product",
    "device_hostname",
    "device_ip",
    "user_name",
)
REQUIRED = ("uid", "title", "created_time", "severity_id")
SPEC_KEYS = {"path", "first_of", "lookup", "ci", "default", "ranges", "template", "else"}
TEXT = 500


class MappingError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Finding:
    uid: str
    version: str
    title: str
    created_time: float
    severity_id: int
    status_id: int = 1
    status: str | None = None
    desc: str | None = None
    src_url: str | None = None
    modified_time: float | None = None
    risk_score: float | None = None
    rule_name: str | None = None
    rule_uid: str | None = None
    rule_type: str | None = None
    product: str | None = None
    device_hostname: str | None = None
    device_ip: str | None = None
    user_name: str | None = None
    attacks: tuple[dict, ...] = ()
    observables: tuple[dict, ...] = field(default_factory=tuple)

    @property
    def closed(self) -> bool:
        return self.status_id in CLOSED


# The mapping block ----------------------------------------------------------------------------


def check_mapping(mapping: dict):
    """At load: the manifest's mapping only uses known outputs and spec keys."""
    allowed = set(SCALARS) | {"attacks", "observables"}
    unknown = set(mapping) - allowed
    if unknown:
        raise MappingError(f"invalid_mapping:{sorted(unknown)[0]}")
    for name in REQUIRED:
        if name not in mapping:
            raise MappingError(f"invalid_mapping:{name}")
    for name in SCALARS:
        if name in mapping:
            _check_spec(name, mapping[name])
    attacks = mapping.get("attacks")
    if attacks is not None:
        known = {
            "each",
            "tactic_uid",
            "tactic_name",
            "techniques",
            "technique_uid",
            "technique_name",
            "only_mitre",
        }
        if not isinstance(attacks, dict) or set(attacks) - known:
            raise MappingError("invalid_mapping:attacks")
    for item in mapping.get("observables") or []:
        if not isinstance(item, dict) or set(item) != {"name", "path"}:
            raise MappingError("invalid_mapping:observables")


def _check_spec(name: str, spec):
    if isinstance(spec, str):
        return
    if not isinstance(spec, dict) or not spec or set(spec) - SPEC_KEYS:
        raise MappingError(f"invalid_mapping:{name}")
    if "else" in spec:
        _check_spec(name, spec["else"])


def _first(value):
    """A list of plain values (Elastic's `host.ip`) reads as its first value."""
    if isinstance(value, list) and value and not isinstance(value[0], dict | list):
        return value[0]
    return value


def _value(spec, record: dict, config: dict):
    if isinstance(spec, str):
        return _first(pick(record, spec))
    value = None
    if "path" in spec:
        value = pick(record, spec["path"])
    for path in spec.get("first_of") or []:
        if value not in (None, "", []):
            break
        value = pick(record, path)
    value = _first(value)
    if value is not None and "lookup" in spec:
        table = spec["lookup"]
        key = str(value).lower() if spec.get("ci") else str(value)
        if spec.get("ci"):
            table = {str(k).lower(): v for k, v in table.items()}
        value = table.get(key)
    elif value is not None and "ranges" in spec:
        number = value if isinstance(value, int | float) and not isinstance(value, bool) else None
        value = next((out for floor, out in spec["ranges"] if number is not None and number >= floor), None)
    if value in (None, "") and "template" in spec:
        try:
            value = render(spec["template"], {"config": config, "record": record}, {"config", "record"})
        except TemplateError:
            value = None
    if value in (None, "") and "else" in spec:
        value = _value(spec["else"], record, config)
    if value in (None, "") and "default" in spec:
        value = spec["default"]
    return value


def _text(value, limit: int = TEXT) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text[:limit] or None


def _attacks(spec: dict | None, record: dict) -> tuple[dict, ...]:
    if not spec:
        return ()
    outer = pick(record, spec["each"]) if spec.get("each") else None
    elements = outer if isinstance(outer, list) and outer else [record]
    found = []
    for element in elements:
        if not isinstance(element, dict):
            continue
        tactic = {
            "tactic_uid": _text(pick(element, spec.get("tactic_uid", "")), 40)
            if spec.get("tactic_uid")
            else None,
            "tactic_name": _text(pick(element, spec.get("tactic_name", "")), 120)
            if spec.get("tactic_name")
            else None,
        }
        inner = pick(element, spec["techniques"]) if spec.get("techniques") else None
        techniques = (
            inner if isinstance(inner, list) and inner else [element if not spec.get("techniques") else {}]
        )
        for technique in techniques:
            entry = {
                **tactic,
                "technique_uid": _text(pick(technique, spec["technique_uid"]), 40)
                if spec.get("technique_uid")
                else None,
                "technique_name": _text(pick(technique, spec["technique_name"]), 120)
                if spec.get("technique_name")
                else None,
            }
            if spec.get("only_mitre"):
                # CrowdStrike's own ids (CSTA…, CST…) are not MITRE ATT&CK ids.
                for kind in ("tactic", "technique"):
                    if entry[f"{kind}_uid"] and not MITRE.match(entry[f"{kind}_uid"]):
                        entry[f"{kind}_uid"] = None
            if (
                entry["tactic_name"]
                or entry["technique_name"]
                or entry["tactic_uid"]
                or entry["technique_uid"]
            ):
                found.append(entry)
    unique = []
    for entry in found:
        if entry not in unique:
            unique.append(entry)
    return tuple(unique[:10])


def _observables(spec: list | None, record: dict) -> tuple[dict, ...]:
    found = []
    for item in spec or []:
        value = pick(record, item["path"])
        for one in value if isinstance(value, list) else [value]:
            text = _text(one, 300)
            if text and {"name": item["name"], "value": text} not in found:
                found.append({"name": item["name"], "value": text})
    return tuple(found[:20])


def to_finding(mapping: dict, record: dict, config: dict, version_paths=()) -> Finding:
    """Raises `MappingError` when the record lacks what an item needs (uid, title, time, severity)."""
    values = {name: _value(mapping[name], record, config) for name in SCALARS if name in mapping}
    created = parse_time(values.get("created_time"))
    if not values.get("uid") or not values.get("title") or created is None:
        raise MappingError("record_incomplete")
    severity = values.get("severity_id")
    severity = severity if isinstance(severity, int) and severity in SEVERITY else 0
    status = values.get("status_id")
    status = status if isinstance(status, int) and status in STATUS else 1
    version = "|".join(str(pick(record, path)) for path in version_paths) or str(
        values.get("modified_time") or created
    )
    return Finding(
        uid=str(values["uid"])[:200],
        version=version[:200],
        title=_text(values["title"], 200) or "Alerta",
        created_time=created,
        severity_id=severity,
        status_id=status,
        status=_text(values.get("status"), 40),
        desc=_text(values.get("desc")),
        src_url=values.get("src_url") if isinstance(values.get("src_url"), str) else None,
        modified_time=parse_time(values.get("modified_time")),
        risk_score=values.get("risk_score") if isinstance(values.get("risk_score"), int | float) else None,
        rule_name=_text(values.get("rule_name"), 200),
        rule_uid=_text(values.get("rule_uid"), 120),
        rule_type=_text(values.get("rule_type"), 60),
        product=_text(values.get("product"), 60),
        device_hostname=_text(values.get("device_hostname"), 120),
        device_ip=_text(values.get("device_ip"), 64),
        user_name=_text(values.get("user_name"), 120),
        attacks=_attacks(mapping.get("attacks"), record),
        observables=_observables(mapping.get("observables"), record),
    )


# The item --------------------------------------------------------------------------------------


def safe_link(url, demo: bool) -> str | None:
    """Only web links to the console: https (or loopback in the demo); never javascript: or data:."""
    if not isinstance(url, str) or len(url) > 2000:
        return None
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.hostname:
        return url
    if demo and parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost"):
        return url
    return None


def _clean(value) -> str:
    # Source text is data: none of its own Markdown structure (links, headings, HTML, tables).
    return re.sub(r"[\[\]<>`#*_|]", " ", str(value)).strip()


def item_title(finding: Finding) -> str:
    # Prefix the host unless the title already includes it.
    named = finding.device_hostname and finding.device_hostname.lower() in finding.title.lower()
    host = f"[{finding.device_hostname}] " if finding.device_hostname and not named else ""
    return (host + finding.title)[:200]


def item_description(source_name: str, finding: Finding, link: str | None) -> str:
    when = datetime.fromtimestamp(finding.created_time, UTC).strftime("%d/%m/%Y %H:%M UTC")
    rows = [
        ("Regra", finding.rule_name),
        ("Host", finding.device_hostname),
        ("IP do host", finding.device_ip),
        ("Usuário", finding.user_name),
        ("Detectado em", when),
        ("Severidade", SEVERITY.get(finding.severity_id)),
        ("Risk score", finding.risk_score),
        ("Produto", finding.product),
    ]
    lines = [f"Alerta recebido de **{_clean(source_name)}**.", ""]
    lines += [f"- **{label}:** {_clean(value)}" for label, value in rows if value not in (None, "")]
    if finding.attacks:
        lines += ["", "**MITRE ATT&CK**", ""]
        for attack in finding.attacks:
            tactic = " ".join(p for p in (attack.get("tactic_uid"), attack.get("tactic_name")) if p)
            technique = " ".join(p for p in (attack.get("technique_uid"), attack.get("technique_name")) if p)
            lines.append("- " + _clean(" → ".join(p for p in (tactic, technique) if p)))
    if finding.observables:
        lines += ["", "**Evidências**", ""]
        lines += [f"- {_clean(o['name'])}: `{_clean(o['value'])}`" for o in finding.observables]
    if finding.desc:
        lines += ["", "> " + _clean(finding.desc)]
    if link:
        lines += ["", f"[Abrir no console de origem]({link})"]
    lines += ["", f"Id na origem: `{_clean(finding.uid)}`"]
    return "\n".join(lines)


def item_payload(kind: str, source_name: str, finding: Finding, demo: bool) -> dict:
    """What the work context needs to open or update the item (it never sees the raw record)."""
    link = safe_link(finding.src_url, demo)
    return {
        "external_id": finding.uid,
        "version": finding.version,
        "title": item_title(finding),
        "description_md": item_description(source_name, finding, link),
        "priority": PRIORITY.get(finding.severity_id, 3),
        "severity_id": finding.severity_id,
        "severity": SEVERITY.get(finding.severity_id),
        "status_id": finding.status_id,
        "status": finding.status,
        "closed": finding.closed,
        "labels": [kind, f"severidade-{SEVERITY.get(finding.severity_id, 'desconhecida')}"],
        "url": link,
        "detected_at": finding.created_time,
    }
