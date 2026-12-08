import httpx

from kubbiai.catalog import tool_definition
from kubbiai.config import Settings
from kubbiai.connectors import cloudflare, elk, inventory
from kubbiai.connectors.http import ServiceFactory
from kubbiai.errors import ToolError
from kubbiai.evidence_demo import demo_result
from kubbiai.falcon import FalconFactory
from kubbiai.models import Asset, JobRequest, ToolResult

HANDLERS = {
    "inventory.host": inventory.lookup_host,
    "inventory.software": inventory.software,
    "inventory.vulnerabilities": inventory.vulnerabilities,
    "inventory.security": inventory.security,
    "inventory.topology": inventory.topology,
    "inventory.network": inventory.network,
    "inventory.exposure": inventory.exposure,
    "cloudflare.ip_rule": cloudflare.lookup_ip_rule,
    "elk.logs": elk.search_logs,
    "elk.alerts": elk.search_logs,
    "elk.rules": elk.list_rules,
    "elk.cases": elk.list_cases,
}


class ToolRuntime:
    def __init__(self, settings: Settings, falcon_http: httpx.AsyncClient, service_http: httpx.AsyncClient):
        self.settings = settings
        self.falcon = FalconFactory(settings.connection_file, falcon_http)
        self.services = ServiceFactory(settings.integration_file, service_http)

    async def execute(self, asset: Asset, request: JobRequest) -> ToolResult:
        definition = tool_definition(request.tool)
        definition.validate_request(request, asset)
        try:
            if self.settings.mode == "demo":
                result = await demo_result(asset, request)
            elif definition.connector == "crowdstrike":
                result = await self.falcon.for_asset(asset).execute(asset, request)
            else:
                client = self.services.for_asset(definition.connector, asset)
                result = await HANDLERS[request.tool](client, asset, request)
            definition.validate_result(asset, request, result, demo=self.settings.mode == "demo")
            if len(result.model_dump_json().encode()) > 120_000:
                raise ToolError("invalid_response")
            return result
        except (KeyError, ValueError, TypeError, AttributeError):
            raise ToolError("invalid_response") from None
