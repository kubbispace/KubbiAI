import time

from kubbiai.connectors.http import scope
from kubbiai.falcon import demo_result as falcon_demo
from kubbiai.models import (
    Asset,
    CaseRecord,
    CloudflareIpRuleRecord,
    InventoryExposureRecord,
    InventoryNetworkRecord,
    InventoryRecord,
    InventorySecurityRecord,
    InventorySoftwareRecord,
    InventoryTopologyRecord,
    InventoryVulnerabilityRecord,
    JobRequest,
    LogRecord,
    RuleRecord,
    SearchRecord,
    ToolResult,
    WorkerReadRecord,
    WorkerSummaryRecord,
)


async def demo_result(asset: Asset, request: JobRequest) -> ToolResult:
    if request.tool.startswith("crowdstrike."):
        return await falcon_demo(asset, request)
    match request.tool:
        case "inventory.host":
            records = [
                InventoryRecord(
                    **scope(asset),
                    hostname=asset.hostname,
                    inventory_id=asset.inventory_id,
                    company="Synthetic Corp",
                    operating_system="Linux",
                    status="active",
                )
            ]
        case "inventory.software":
            records = [
                InventorySoftwareRecord(
                    **scope(asset),
                    hostname=asset.hostname,
                    inventory_id=asset.inventory_id,
                    product="demo-app",
                    vendor="demo-vendor",
                    version="1.0",
                    collected_at="2026-10-08T12:00:00Z",
                )
            ]
        case "inventory.vulnerabilities":
            records = [
                InventoryVulnerabilityRecord(
                    **scope(asset),
                    hostname=asset.hostname,
                    inventory_id=asset.inventory_id,
                    **request.parameters,
                    id="DEMO-CVE",
                    severity="medium",
                )
            ]
        case "inventory.security":
            records = [
                InventorySecurityRecord(
                    **scope(asset),
                    hostname=asset.hostname,
                    inventory_id=asset.inventory_id,
                    system="edr",
                    present=True,
                    status="demo",
                )
            ]
        case "inventory.topology":
            records = [
                InventoryTopologyRecord(
                    **scope(asset),
                    hostname=asset.hostname,
                    inventory_id=asset.inventory_id,
                    kind="vm",
                    id="demo-vm-1",
                    name=asset.hostname,
                )
            ]
        case "inventory.network":
            records = [
                InventoryNetworkRecord(
                    **scope(asset),
                    hostname=asset.hostname,
                    inventory_id=asset.inventory_id,
                    ip="192.0.2.10",
                    port=443,
                )
            ]
        case "inventory.exposure":
            records = [
                InventoryExposureRecord(
                    **scope(asset),
                    hostname=asset.hostname,
                    inventory_id=asset.inventory_id,
                    ip="192.0.2.10",
                    port=443,
                    protocol="tcp",
                    name="Synthetic vulnerability finding",
                    severity="medium",
                    plugin_id="demo-plugin",
                )
            ]
        case "cloudflare.ip_rule":
            records = [
                CloudflareIpRuleRecord(
                    **scope(asset),
                    ip_address=asset.ip_address,
                    found=True,
                    mode="block",
                    blocked_on_zone=True,
                )
            ]
        case "elk.logs" | "elk.alerts":
            records = [
                LogRecord(
                    **scope(asset),
                    id="demo-event-1",
                    hostname=asset.hostname,
                    timestamp="2026-10-08T12:00:00Z",
                    message="Synthetic investigation event",
                    level="warning",
                    rule_name="Synthetic detection rule" if request.tool == "elk.alerts" else "",
                )
            ]
        case "elk.rules":
            records = [RuleRecord(**scope(asset), id="demo-rule-1", name="Synthetic rule", enabled=True)]
        case "elk.cases":
            records = [
                CaseRecord(**scope(asset), id="demo-case-1", title="Synthetic incident", status="open")
            ]
        case "elk.rule_counts" | "elk.case_counts":
            records = [
                WorkerSummaryRecord(**scope(asset), kind=request.tool.split(".")[1], spaces=["demo"], total=1)
            ]
        case "elk.search":
            records = [
                SearchRecord(
                    **scope(asset),
                    index=str(request.parameters.get("index", "demo")),
                    total=1,
                    hits=[{"_index": "demo", "_id": "demo-1", "_source": {"message": "Synthetic event"}}],
                )
            ]
        case "workers.read" | "workers.write":
            records = [
                WorkerReadRecord(
                    **scope(asset),
                    module=str(request.parameters.get("module", "demo")),
                    function=str(request.parameters.get("function", "demo")),
                    environment="demo",
                    data={"status": "ok", "demo": True},
                    size=28,
                )
            ]
        case _:
            raise ValueError("unknown_tool")
    return ToolResult(source="demo", observed_at=time.time(), records=[] if request.cursor else records)
