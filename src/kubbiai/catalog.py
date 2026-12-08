"""Catalog metadata and contracts, independent from transport and job persistence."""

import json
from dataclasses import dataclass
from typing import Annotated

from pydantic import Field, JsonValue, ValidationError, model_validator

from kubbiai.models import Asset, JobRequest, Model, Name, ToolResult
from kubbiai.policy import Denied


class EmptyParameters(Model):
    pass


class ProductParameters(Model):
    product: Annotated[str, Field(min_length=1, max_length=512)]
    vendor: Annotated[str, Field(min_length=1, max_length=512)]
    version: Annotated[str, Field(min_length=1, max_length=512)]


class LogParameters(Model):
    lookback_minutes: Annotated[int, Field(strict=True, ge=1, le=1440)] = 60
    text: Annotated[str, Field(min_length=1, max_length=128)] | None = None


class RuleCountParameters(Model):
    # Kibana rules/_find filter chosen by the analyst; absent, only enabled rules are counted.
    filter: Annotated[str, Field(min_length=1, max_length=1024)] | None = None
    spaces: Annotated[list[Name], Field(min_length=1, max_length=10)] | None = None


class SearchParameters(Model):
    # Index patterns only: no path, query string or fragment, so the worker can only reach _search.
    index: Annotated[str, Field(pattern=r"^[a-zA-Z0-9.*][a-zA-Z0-9.*_,-]{0,1023}$")]
    query: dict[str, JsonValue] = Field(default_factory=dict)


# Read-only functions declared `side_effects = false` on remote cluster worker modules.
# Parquet exports reach the model as a file for the sandbox (jobs/<id>.parquet), not as text.
# Parentheses list the parameter keys accepted by each function.
READ_FUNCTIONS: dict[str, tuple[str, ...]] = {
    "aed": (
        "get_local_pg_ids",
        "get_pg_traffic_stats(pg_id, time_interval, start_time, end_time)",
        "get_global_traffic_stats(pg_ids, time_interval, start_time, end_time, include_pgs)",
        "get_device_traffic(start_time, end_time)",
        "get_blocked_hosts_results(reqid)",
        "collect_edge_data(start_time, end_time, include_pg_stats, include_blocked_hosts)",
    ),
    "aem": (
        "validate_mfl(v4_rule, v6_rule)",
        "list_mfl(page, page_size, query)",
        "get_inbound_allow_list",
        "get_outbound_allow_list",
    ),
    "bigip": ("dump_pools_with_members", "list_virtual_servers"),
    "cherwell": (
        "dump_cmdb",
        "get_cmdb_ics",
        "change_request_status",
        "get_status_of_prbs",
        "get_status_of_incidents",
        "list_teams",
    ),
    "cloudflare": ("api_read(method, path, params, body)", "list_ip_rules(zone_id)"),
    "crowdstrike": ("list_machines", "api_read(method, path, params, body)"),
    "cyberark": ("list_accounts", "audit_hostnames_configured"),
    "elastic": (
        "api_read(method, path, params, body)",
        "check_hostnames_logs",
        "search_siem(target, payload)",
        "query_and_export(index, query)",
        "collect_trusted_ips_to_parquet(index, start_date, end_date, batch_size)",
    ),
    "fortinet": (
        "list_vip_nats",
        "list_security",
        "list_address",
        "list_address_groups",
        "list_service",
        "list_service_groups",
        "inventory_exporter",
        "search_log_traffic(query)",
        "list_external_connectors",
        "health_status",
    ),
    "grafana": ("metrics_fw_cpu(hours)", "metrics_fw_buffer(hours)", "metrics_fw_influx"),
    "ipam": ("collect(fetch_usage)",),
    "kibana": (
        "detection_signals",
        "search_rule(rule_name, timestamp, space)",
        "search_signals(payload, spaces)",
        "get_kibana_cases(payload, spaces)",
        "get_detection_rules(payload, spaces)",
    ),
    "ldap": ("password_policy", "search_users"),
    "ldap_admin": ("password_policy",),
    "nessus": (
        "get_status_scan",
        "download_result_scan(scan_id, include_plugin_name, filter_severity)",
        "get_all_vulnerability_info",
        "get_vulnerability_info(plugin_ids)",
        "download_result_scan_vmanager(scan_id, include_plugin_name, filter_severity)",
        "get_disk_size_used",
        "list_folders",
        "list_scans(folder_id)",
    ),
    "nsx": ("dump_loadbalancer",),
    "paloalto": (
        "address",
        "address_groups",
        "application",
        "application_container",
        "application_groups",
        "health_status",
        "lookup_ip",
        "nat",
        "nat_v2",
        "region",
        "search_appid_applicationgroups",
        "search_block_threat",
        "search_block_traffic",
        "search_block_urlfiltering",
        "security",
        "services",
        "service_groups",
    ),
    "paloalto_v2": ("security",),
    "pravail": ("query", "blacklist", "group_address", "list_address_group"),
    "qradar": ("query",),
}
READ_NAMES = {module: {spec.split("(")[0] for spec in specs} for module, specs in READ_FUNCTIONS.items()}
READ_GUIDE = "; ".join(f"{module}: {', '.join(specs)}" for module, specs in READ_FUNCTIONS.items())


# Mutating functions declared `side_effects = true`: they change a remote zone, so every call
# waits for explicit human approval before dispatching to the cluster worker.
WRITE_FUNCTIONS: dict[str, tuple[str, ...]] = {
    "aed": ("create_blocked_hosts_query",),
    "aem": (
        "update_address_group",
        "create_address_group",
        "insert_ips_in_address_group",
        "manage_address_group",
        "insert_mfl",
        "delete_mfl",
        "add_inbound_allow_list",
        "delete_inbound_allow_list",
        "add_outbound_allow_list",
        "delete_outbound_allow_list",
    ),
    "cherwell": ("create_prb", "create_change_request"),
    "cloudflare": ("api_write", "block_ip", "delete_ip_rule"),
    "crowdstrike": ("api_write",),
    "cyberark": ("register_new_user", "delete_existing_account", "create_local_file_for_accounts"),
    "elastic": (
        "api_write",
        "upsert_topologies_index_log",
        "delete_topology_index_log",
        "insert_alerts_from_s3_presigned",
        "delete_entire_index",
        "update_index_reference_cloud",
        "insert_alert_in_index",
        "create_index",
        "delete_index",
    ),
    "kibana": ("close_signals", "close_signals_from_s3_presigned"),
    "ldap": ("add_users", "setup_groups", "create_ou", "reset_passwords"),
    "ldap_admin": ("add_users", "setup_groups", "create_ou", "reset_passwords"),
    "nessus": ("create_scans_complete", "create_scans", "change_status_scan", "update_nessus"),
    "paloalto": ("edit_ips_profile", "edit_log_profile"),
    "paloalto_v2": ("edit_ips_profile_v2", "edit_log_profile_v2"),
    "pravail": ("activate_address", "delete_address_group", "update_address_group", "insert_address_group"),
}
WRITE_GUIDE = "; ".join(f"{module}: {', '.join(names)}" for module, names in WRITE_FUNCTIONS.items())
# Tools whose jobs stay pending until the analyst approves them outside the model's reach.
APPROVAL_TOOLS = frozenset({"workers.write"})


class WorkerReadParameters(Model):
    module: Annotated[str, Field(pattern=r"^[a-z0-9_]{1,64}$")]
    function: Annotated[
        str,
        Field(
            pattern=r"^[a-z0-9_]{1,64}$",
            description="Read-only functions by module, with known parameter keys: "
            + READ_GUIDE
            + ". For usage, parameter examples, and target zone, call knowledge_read "
            "with id cluster-workers/<module>.",
        ),
    ]
    # Passed to the module as-is: each function defines its own keys. Some take a list, and the
    # legacy ones a raw string they split themselves (paloalto `nat`: "172.18.143.17"); the worker
    # API and runtime hand a string to the module unchanged and serialize objects and lists.
    parameters: dict[str, JsonValue] | list[JsonValue] | str = Field(default_factory=dict)

    @model_validator(mode="after")
    def read_only(self):
        if self.function not in READ_NAMES.get(self.module, ()):
            raise ValueError("function_not_read_only")
        if len(json.dumps(self.parameters)) > 16_384:
            raise ValueError("parameters_too_large")
        return self


class WorkerWriteParameters(Model):
    module: Annotated[str, Field(pattern=r"^[a-z0-9_]{1,64}$")]
    function: Annotated[
        str,
        Field(
            pattern=r"^[a-z0-9_]{1,64}$",
            description="Mutating functions by module (every call waits for human approval): "
            + WRITE_GUIDE
            + ". Before building parameters, inspect the function via knowledge_read "
            "with id cluster-workers/<module>.",
        ),
    ]
    parameters: dict[str, JsonValue] | list[JsonValue] | str = Field(default_factory=dict)

    @model_validator(mode="after")
    def declared_write(self):
        if self.function not in WRITE_FUNCTIONS.get(self.module, ()):
            raise ValueError("function_not_declared_write")
        if len(json.dumps(self.parameters)) > 16_384:
            raise ValueError("parameters_too_large")
        return self


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    connector: str
    description: str
    record_type: str
    required_fields: tuple[str, ...] = ()
    parameters: type[Model] = EmptyParameters
    pagination: str = "none"
    effect: str = "read"

    def supports(self, asset: Asset) -> bool:
        return all(getattr(asset, field) for field in self.required_fields)

    def validate_request(self, request: JobRequest, asset: Asset):
        if not self.supports(asset):
            raise Denied()
        try:
            self.parameters.model_validate(request.parameters)
        except ValidationError:
            raise ValueError("invalid_tool_parameters") from None
        if request.cursor is not None:
            if self.pagination == "none":
                raise ValueError("tool_does_not_paginate")
            if self.pagination in ("offset", "page"):
                cursor = request.cursor
                if not cursor.isascii() or not cursor.isdigit() or len(cursor) > 5:
                    raise ValueError("invalid_cursor")
                if not (1 if self.pagination == "page" else 0) <= int(cursor) <= 9900:
                    raise ValueError("invalid_cursor")

    def validate_result(self, asset: Asset, request: JobRequest, result: ToolResult, *, demo: bool):
        if result.source != self.connector and not (demo and result.source == "demo"):
            raise Denied()
        if len(result.records) > request.limit:
            raise Denied()
        for record in result.records:
            if record.type != self.record_type:
                raise Denied()
            if self.connector == "crowdstrike":
                if record.aid != asset.aid or record.cid != asset.cid:
                    raise Denied()
            else:
                if (record.asset_id, record.tenant, record.edge) != (asset.id, asset.tenant, asset.edge):
                    raise Denied()
            if (
                self.connector == "inventory" or self.name in ("elk.logs", "elk.alerts")
            ) and record.hostname != asset.hostname:
                raise Denied()
            if self.connector == "inventory" and record.inventory_id != asset.inventory_id:
                raise Denied()
            if self.name == "cloudflare.ip_rule" and record.ip_address != asset.ip_address:
                raise Denied()
            if self.name == "inventory.vulnerabilities" and any(
                getattr(record, field) != request.parameters[field]
                for field in ("product", "vendor", "version")
            ):
                raise Denied()

    def describe(self) -> dict:
        return {
            "name": self.name,
            "connector": self.connector,
            "description": self.description,
            "effect": self.effect,
            "parameters_schema": self.parameters.model_json_schema(),
            "pagination": self.pagination,
            "required_asset_fields": list(self.required_fields),
        }


DEFINITIONS = (
    ToolDefinition(
        "crowdstrike.host", "crowdstrike", "Host details in CrowdStrike Falcon", "host", ("aid", "cid")
    ),
    ToolDefinition(
        "crowdstrike.alerts",
        "crowdstrike",
        "Host alerts in CrowdStrike Falcon",
        "alert",
        ("aid", "cid"),
        pagination="offset",
    ),
    ToolDefinition(
        "crowdstrike.vulnerabilities",
        "crowdstrike",
        "Host exposures in CrowdStrike Falcon",
        "vulnerability",
        ("aid", "cid"),
        pagination="opaque",
    ),
    ToolDefinition(
        "inventory.host",
        "inventory",
        "Business context, CMDB metadata, and linked sources for the host",
        "inventory_host",
        ("hostname", "inventory_id"),
    ),
    ToolDefinition(
        "inventory.software",
        "inventory",
        "Installed software and Open-AudIT collection freshness",
        "inventory_software",
        ("hostname", "inventory_id"),
        pagination="offset",
    ),
    ToolDefinition(
        "inventory.vulnerabilities",
        "inventory",
        "CVEs associated with an installed product",
        "inventory_vulnerability",
        ("hostname", "inventory_id"),
        parameters=ProductParameters,
        pagination="offset",
    ),
    ToolDefinition(
        "inventory.security",
        "inventory",
        "EDR, application allowlisting, and inventory coverage",
        "inventory_security",
        ("hostname", "inventory_id"),
        pagination="offset",
    ),
    ToolDefinition(
        "inventory.topology",
        "inventory",
        "VM, database, and service topologies linked to the host",
        "inventory_topology",
        ("hostname", "inventory_id"),
        pagination="offset",
    ),
    ToolDefinition(
        "inventory.network",
        "inventory",
        "IPs, ports, and firewall rules associated with the host in the zone",
        "inventory_network",
        ("hostname", "inventory_id"),
        pagination="offset",
    ),
    ToolDefinition(
        "inventory.exposure",
        "inventory",
        "Nessus vulnerability findings linked to host cloud exposure",
        "inventory_exposure",
        ("hostname", "inventory_id"),
        pagination="offset",
    ),
    ToolDefinition(
        "cloudflare.ip_rule",
        "cloudflare",
        "Cloudflare WAF IP access rule status for the authorized address",
        "cloudflare_ip_rule",
        ("ip_address",),
    ),
    ToolDefinition(
        "elk.logs",
        "elasticsearch",
        "Recent logs for the authorized host, tenant, and zone",
        "elk_log",
        ("hostname",),
        parameters=LogParameters,
        pagination="offset",
    ),
    ToolDefinition(
        "elk.alerts",
        "kibana",
        "Detection signals for the authorized host, tenant, and zone",
        "elk_log",
        ("hostname",),
        parameters=LogParameters,
        pagination="offset",
    ),
    ToolDefinition(
        "elk.rules", "kibana", "Detection rules within the authorized scope", "elk_rule", pagination="page"
    ),
    ToolDefinition("elk.cases", "kibana", "Cases within the authorized scope", "elk_case", pagination="page"),
    ToolDefinition(
        "elk.rule_counts",
        "kibana",
        "Detection rule counts via cluster worker (total and per space); filter and spaces are optional",
        "worker_summary",
        parameters=RuleCountParameters,
    ),
    ToolDefinition(
        "elk.search",
        "elasticsearch",
        "Read-only Elasticsearch query via cluster worker: index pattern and _search body in "
        "parameters.query (query, aggs, sort, _source); size is bounded by the call limit",
        "elk_search",
        parameters=SearchParameters,
    ),
    ToolDefinition(
        "elk.case_counts",
        "kibana",
        "Case counts in an exclusive tenant space via cluster worker",
        "worker_summary",
    ),
    ToolDefinition(
        "workers.read",
        "cluster_worker",
        "Read-only function (no side effects) on a cluster worker module for the zone: ELK, firewalls, "
        "DDoS, CMDB, scanners, and more. Provide module, function, and function parameters.",
        "worker_read",
        parameters=WorkerReadParameters,
    ),
    ToolDefinition(
        "workers.write",
        "cluster_worker",
        "Mutating function on a zone (blocking, closing alerts, indices, accounts, etc.) with module, "
        "function, and parameters. Waits for explicit human approval in the UI or CLI (/approve <id>) "
        "before dispatching to the cluster worker.",
        "worker_read",
        parameters=WorkerWriteParameters,
        effect="write",
    ),
)
CATALOG = {definition.name: definition for definition in DEFINITIONS}
TOOLS = tuple(CATALOG)
WORKER_TOOLS = frozenset(
    (
        "elk.logs",
        "elk.alerts",
        "elk.rule_counts",
        "elk.case_counts",
        "elk.search",
        "crowdstrike.host",
        "workers.read",
        "workers.write",
    )
)


def enabled_definitions(settings):
    return tuple(d for d in DEFINITIONS if settings.tool_backend == "direct" or d.name in WORKER_TOOLS)


def tool_definition(name: str) -> ToolDefinition:
    try:
        return CATALOG[name]
    except KeyError:
        raise ValueError("unknown_tool") from None
