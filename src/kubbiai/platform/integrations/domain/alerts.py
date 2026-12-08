"""Alert sources (ADR 0009): what the platform offers a team whose source has no SLA policy yet.

How each tool is read lives in its manifest (`integrations/manifests`), how a record becomes an OCSF
Detection Finding in `finding.py`, and the request runtime in the adapters.
"""

from __future__ import annotations

# "SLA SOC (padrão)": first response and resolution per priority (1 Muito alta … 5 Muito baixa), 24×7.
DEFAULT_SLA_GOALS = {
    "1": {"first_response_minutes": 15, "resolution_minutes": 240},
    "2": {"first_response_minutes": 30, "resolution_minutes": 480},
    "3": {"first_response_minutes": 120, "resolution_minutes": 1440},
    "4": {"first_response_minutes": 480, "resolution_minutes": 4320},
    "5": {"first_response_minutes": 1440, "resolution_minutes": 10080},
}
