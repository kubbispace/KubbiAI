"""Tool gateway limits (ADR 0010): what every connector manifest declares and the admin tunes.

The same `limits` block in every manifest gives each tool a fair queue, caps and the adaptive ceiling;
`guards` are the tool's own per-call bounds (time window, timeout, results), declared next to them.
Each knob has a default, a minimum and a maximum: the admin moves inside that range on the screen,
and only a reviewed manifest change widens it. Presets are derived, not hand-written, so a new
connector gets "Conservador / Padrão / Alto" for free: half, the default, and double, inside the range.

Defaults come from what SIEM vendors ship: Splunk allows 3 concurrent searches per user per role
(authorize.conf `srchJobsQuota`), Azure Monitor 5 per user with a 3-minute queue before a 429.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from kubbiai.platform.shared.domain.errors import Invalid

# The generic knobs: same names, labels and meaning on every connector's screen.
LIMIT_KEYS = ("concurrency", "per_user", "per_team", "queue_wait_seconds")
LIMIT_TEXT = {
    "concurrency": (
        "Chamadas simultâneas na ferramenta",
        "count",
        "Teto. Desce sozinho quando a ferramenta devolve 429, erro ou fica lenta, e volta aos poucos.",
    ),
    "per_user": ("Por pessoa (com os agentes dela)", "count", "Splunk usa 3 por papel; Azure, 5."),
    "per_team": ("Por time", "count", "Dentro do time, a vez é dividida entre as pessoas."),
    "queue_wait_seconds": (
        "Espera máxima na fila",
        "seconds",
        "Depois disso a chamada é recusada com o tempo para tentar de novo.",
    ),
}
UNITS = ("count", "seconds", "days")
PRESETS = ("conservador", "padrao", "alto")
# Lanes, strongest first: detections (the platform's own reads), people, then their agents.
# Strongest first. "dashboard" (ADR 0012): the saved panels people keep open refresh below what a
# person asks right now and above the agents.
LANES = ("deteccao", "analista", "dashboard", "agente")


class LimitsError(ValueError):
    def __init__(self, where: str):
        super().__init__(f"invalid_manifest:{where}")
        self.code = f"invalid_manifest:{where}"


@dataclass(frozen=True)
class Knob:
    key: str
    label: str
    unit: str
    hint: str | None
    default: int
    min: int
    max: int

    def clamp(self, value: float) -> int:
        return int(min(self.max, max(self.min, round(value))))

    def public(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "unit": self.unit,
            "hint": self.hint,
            "default": self.default,
            "min": self.min,
            "max": self.max,
        }


@dataclass(frozen=True)
class LimitSpec:
    limits: tuple[Knob, ...]
    guards: tuple[Knob, ...]
    adaptive: bool
    # Answers that mean "the tool is struggling": they shrink the ceiling (ADR 0010).
    backpressure: tuple[int, ...]
    # Changes that may run at once on one device (a PAN-OS has one commit queue): not an admin knob.
    writes_per_device: int = 1

    def knobs(self) -> tuple[Knob, ...]:
        return self.limits + self.guards

    def knob(self, key: str) -> Knob | None:
        return next((k for k in self.knobs() if k.key == key), None)

    def defaults(self) -> dict[str, int]:
        return {k.key: k.default for k in self.knobs()}

    def presets(self) -> dict[str, dict[str, int]]:
        # Half and double of the connector's default, inside the declared range.
        return {
            "conservador": {k.key: k.clamp(k.default / 2) for k in self.knobs()},
            "padrao": self.defaults(),
            "alto": {k.key: k.clamp(k.default * 2) for k in self.knobs()},
        }

    def effective(self, overrides: dict | None) -> dict[str, int]:
        """The values in force: the admin's overrides, always inside the manifest's range."""
        values = self.defaults()
        for key, value in (overrides or {}).items():
            knob = self.knob(key)
            if knob is not None and isinstance(value, int | float) and not isinstance(value, bool):
                values[key] = knob.clamp(value)
        return values

    def check(self, values: dict) -> dict[str, int]:
        """The admin's values, refused (not clamped) when outside the range: the screen says why."""
        result = {}
        for key, value in values.items():
            knob = self.knob(key)
            if knob is None:
                raise Invalid(f"unknown_limit:{key}")
            if isinstance(value, bool) or not isinstance(value, int | float) or math.isnan(value):
                raise Invalid(f"invalid_limit:{key}")
            if not knob.min <= value <= knob.max:
                raise Invalid(f"limit_out_of_range:{key}:{knob.min}:{knob.max}")
            result[key] = int(value)
        return result

    def ceiling_floor(self, ceiling: int) -> int:
        """The adaptive limit never goes below a quarter of the ceiling (and never below 1)."""
        return max(1, math.ceil(ceiling / 4))

    def public(self) -> dict:
        return {
            "limits": [k.public() for k in self.limits],
            "guards": [k.public() for k in self.guards],
            "adaptive": self.adaptive,
            "presets": self.presets(),
        }


def _int(where: str, value) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise LimitsError(where)
    return value


def _knob(where: str, key: str, spec, text: tuple[str, str, str | None] | None) -> Knob:
    if not isinstance(spec, dict):
        raise LimitsError(where)
    allowed = {"default", "min", "max", "hint"} | ({"label", "unit"} if text is None else set())
    unknown = set(spec) - allowed
    if unknown:
        raise LimitsError(f"{where}.{sorted(unknown)[0]}")
    default = _int(where + ".default", spec.get("default"))
    low = _int(where + ".min", spec.get("min", 1))
    high = _int(where + ".max", spec.get("max", default))
    if not 0 < low <= default <= high:
        raise LimitsError(where + ".range")
    if text is None:
        label, unit = spec.get("label"), spec.get("unit", "count")
        if not isinstance(label, str) or not label or unit not in UNITS:
            raise LimitsError(where + ".label")
        hint = spec.get("hint")
    else:
        label, unit, hint = text[0], text[1], spec.get("hint", text[2])
    return Knob(key, label, unit, hint, default, low, high)


def parse_limits(data) -> LimitSpec | None:
    """`limits`, `guards` and `signals` of a manifest; None when the connector declares no limits."""
    if data is None:
        return None
    if not isinstance(data, dict):
        raise LimitsError("limits")
    limits_data = data.get("limits")
    if not isinstance(limits_data, dict):
        raise LimitsError("limits")
    adaptive = limits_data.get("adaptive", True)
    if not isinstance(adaptive, bool):
        raise LimitsError("limits.adaptive")
    unknown = set(limits_data) - set(LIMIT_KEYS) - {"adaptive", "writes_per_device"}
    if unknown:
        raise LimitsError(f"limits.{sorted(unknown)[0]}")
    missing = set(LIMIT_KEYS) - set(limits_data)
    if missing:
        raise LimitsError(f"limits.{sorted(missing)[0]}")
    limits = tuple(_knob(f"limits.{key}", key, limits_data[key], LIMIT_TEXT[key]) for key in LIMIT_KEYS)
    guards_data = data.get("guards") or {}
    if not isinstance(guards_data, dict):
        raise LimitsError("guards")
    guards = tuple(
        _knob(f"guards.{key}", key, spec, None)
        for key, spec in guards_data.items()
        if isinstance(key, str) and key.isidentifier()
    )
    if len(guards) != len(guards_data):
        raise LimitsError("guards.key")
    signals = data.get("signals") or {}
    if not isinstance(signals, dict) or set(signals) - {"backpressure"}:
        raise LimitsError("signals")
    backpressure = signals.get("backpressure", [429, 503])
    if not isinstance(backpressure, list) or not all(
        isinstance(s, int) and 400 <= s <= 599 for s in backpressure
    ):
        raise LimitsError("signals.backpressure")
    writes = limits_data.get("writes_per_device", 1)
    if isinstance(writes, bool) or not isinstance(writes, int) or not 1 <= writes <= 4:
        raise LimitsError("limits.writes_per_device")
    return LimitSpec(limits, guards, adaptive, tuple(backpressure), writes)


# APIs registered by their OpenAPI (Conectores): the same gateway, one block for all of them, tuned by
# the admin like any manifest. Defaults are the ELK's, without guards (the spec says nothing of cost).
OPENAPI_KIND = "openapi"
OPENAPI_LIMITS = parse_limits(
    {
        "limits": {
            "concurrency": {"default": 8, "min": 1, "max": 32},
            "per_user": {"default": 3, "min": 1, "max": 10},
            "per_team": {"default": 30, "min": 1, "max": 100},
            "queue_wait_seconds": {"default": 120, "min": 10, "max": 600},
        }
    }
)
