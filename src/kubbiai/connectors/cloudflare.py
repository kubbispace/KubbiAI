import time
from urllib.parse import quote

from kubbiai.connectors.http import ServiceClient, scope, text
from kubbiai.errors import ToolError
from kubbiai.models import Asset, CloudflareIpRuleRecord, JobRequest, ToolResult


async def lookup_ip_rule(client: ServiceClient, asset: Asset, request: JobRequest) -> ToolResult:
    payload = await client.read(
        "GET", "/v4/zones/firewall/access_rules/rules/" + quote(asset.ip_address, safe="")
    )
    if "data" not in payload:
        raise ToolError("invalid_response")
    data = payload.get("data")
    if data is not None and not isinstance(data, dict):
        raise ToolError("invalid_response")
    found = bool(data)
    data = data or {}
    if found and data.get("ip_address") != asset.ip_address:
        raise ToolError("scope_mismatch")
    zones = data.get("blocked_zones")
    if zones is not None and not isinstance(zones, list):
        raise ToolError("invalid_response")
    return ToolResult(
        source="cloudflare",
        observed_at=time.time(),
        records=[
            CloudflareIpRuleRecord(
                **scope(asset),
                ip_address=asset.ip_address,
                found=found,
                mode=text(data.get("mode")),
                blocked_on_zone=any(str(z).upper() == asset.edge for z in zones)
                if zones is not None
                else None,
                updated_at=text(data.get("updated_at")),
            )
        ],
    )
