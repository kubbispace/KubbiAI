import time
from urllib.parse import quote

from kubbiai.catalog import LogParameters
from kubbiai.connectors.http import ServiceClient, scope, text
from kubbiai.errors import ToolError
from kubbiai.models import Asset, CaseRecord, JobRequest, LogRecord, RuleRecord, ToolResult


def value_at(source: dict, field: str):
    if field in source:
        return source[field]
    value = source
    for part in field.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def source_field(field: str) -> str:
    return field.removesuffix(".keyword")


def log_query(config, asset: Asset, request: JobRequest) -> dict:
    parameters = LogParameters.model_validate(request.parameters)
    host_field, tenant_field, edge_field = (
        source_field(f)
        for f in (
            config.host_field,
            config.tenant_field,
            config.edge_field,
        )
    )
    tenant = config.tenant_value or asset.tenant
    edge = config.edge_value or asset.edge
    offset = int(request.cursor or "0")
    filters = [
        {"term": {config.host_field: asset.hostname}},
        {"term": {config.tenant_field: tenant}},
        {"term": {config.edge_field: edge}},
        {"range": {"@timestamp": {"gte": f"now-{parameters.lookback_minutes}m", "lte": "now"}}},
    ]
    if parameters.text:
        filters.append({"match_phrase": {"message": parameters.text}})
    return {
        "size": request.limit,
        "from": offset,
        "timeout": "10s",
        "track_total_hits": 10000,
        "sort": [{"@timestamp": {"order": "desc"}}],
        "_source": [
            host_field,
            tenant_field,
            edge_field,
            "@timestamp",
            "message",
            "log.level",
            "kibana.alert.rule.name",
        ],
        "query": {"bool": {"filter": filters}},
    }


async def search_logs(client: ServiceClient, asset: Asset, request: JobRequest) -> ToolResult:
    config = client.connection
    query = log_query(config, asset, request)
    host_field, tenant_field, edge_field = (
        source_field(f) for f in (config.host_field, config.tenant_field, config.edge_field)
    )
    tenant, edge = config.tenant_value or asset.tenant, config.edge_value or asset.edge
    offset = int(request.cursor or "0")
    if request.tool == "elk.logs":
        path = "/" + ",".join(quote(index, safe="") for index in config.indices) + "/_search"
        payload = await client.read(
            "POST", path, json=query, params={"allow_partial_search_results": "false"}
        )
    else:
        path = f"/s/{quote(config.space, safe='')}/api/detection_engine/signals/search"
        payload = await client.read("POST", path, json=query)
    if payload.get("timed_out") or payload.get("_shards", {}).get("failed", 0):
        raise ToolError("upstream_timeout")
    hits = payload.get("hits", {}).get("hits")
    if not isinstance(hits, list) or len(hits) > request.limit:
        raise ToolError("invalid_response")
    records = []
    for hit in hits:
        source = hit.get("_source", {})
        if (
            value_at(source, host_field) != asset.hostname
            or value_at(source, tenant_field) != tenant
            or value_at(source, edge_field) != edge
        ):
            raise ToolError("scope_mismatch")
        records.append(
            LogRecord(
                **scope(asset),
                id=text(hit["_id"]),
                hostname=asset.hostname,
                timestamp=text(value_at(source, "@timestamp")),
                message=text(value_at(source, "message")),
                level=text(value_at(source, "log.level")),
                rule_name=text(value_at(source, "kibana.alert.rule.name")),
            )
        )
    total = payload.get("hits", {}).get("total")
    count = total.get("value") if isinstance(total, dict) else total
    if (
        type(count) is not int
        or count < 0
        or isinstance(total, dict)
        and total.get("relation") not in ("eq", "gte")
    ):
        raise ToolError("invalid_response")
    end = offset + len(hits)
    more = bool(hits) and (end < count or (isinstance(total, dict) and total.get("relation") == "gte"))
    return ToolResult(
        source=config.provider,
        observed_at=time.time(),
        records=records,
        next_cursor=str(end) if more and end <= 9900 else None,
        truncated=more and end > 9900,
    )


async def list_rules(client: ServiceClient, asset: Asset, request: JobRequest) -> ToolResult:
    config = client.connection
    page = int(request.cursor or "1")
    payload = await client.read(
        "GET",
        f"/s/{quote(config.space, safe='')}/api/detection_engine/rules/_find",
        params={
            "page": page,
            "per_page": request.limit,
            "filter": f'alert.attributes.tags:"{config.scope_tag}"',
        },
    )
    items = payload.get("data")
    if not isinstance(items, list) or len(items) > request.limit:
        raise ToolError("invalid_response")
    records = []
    for item in items:
        if not isinstance(item.get("tags"), list) or config.scope_tag not in item["tags"]:
            raise ToolError("scope_mismatch")
        records.append(
            RuleRecord(
                **scope(asset),
                id=text(item["id"]),
                name=text(item["name"]),
                enabled=item["enabled"],
                severity=text(item.get("severity")),
                updated_at=text(item.get("updated_at")),
            )
        )
    return kibana_page(records, page, request.limit, int(payload.get("total", 0)))


def kibana_page(
    records: list[RuleRecord] | list[CaseRecord], page: int, limit: int, total: int
) -> ToolResult:
    more = bool(records) and page * limit < total
    return ToolResult(
        source="kibana",
        observed_at=time.time(),
        records=records,
        next_cursor=str(page + 1) if more and page < 9900 else None,
        truncated=more and page >= 9900,
    )


async def list_cases(client: ServiceClient, asset: Asset, request: JobRequest) -> ToolResult:
    config = client.connection
    page = int(request.cursor or "1")
    payload = await client.read(
        "GET",
        f"/s/{quote(config.space, safe='')}/api/cases/_find",
        params={
            "page": page,
            "perPage": request.limit,
            "tags": config.scope_tag,
            "owner": "securitySolution",
            "sortOrder": "desc",
        },
    )
    items = payload.get("cases")
    if not isinstance(items, list) or len(items) > request.limit:
        raise ToolError("invalid_response")
    records = []
    for item in items:
        if not isinstance(item.get("tags"), list) or config.scope_tag not in item["tags"]:
            raise ToolError("scope_mismatch")
        records.append(
            CaseRecord(
                **scope(asset),
                id=text(item["id"]),
                title=text(item["title"]),
                status=text(item["status"]),
                severity=text(item.get("severity")),
                updated_at=text(item.get("updated_at")),
            )
        )
    return kibana_page(records, page, request.limit, int(payload.get("total", 0)))
