from __future__ import annotations

from ipaddress import ip_address
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr, field_validator, model_validator

Name = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")]
HexID = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Edge = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,39}$")]
Tool = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$", max_length=96)]
LEGACY_TOOLS = ("crowdstrike.host", "crowdstrike.alerts", "crowdstrike.vulnerabilities")


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Asset(Model):
    id: Name
    tenant: Name
    edge: Edge
    aid: HexID | None = None
    cid: HexID | None = None
    label: Annotated[str, Field(min_length=1, max_length=128)]
    enabled: bool = True
    hostname: Annotated[str, Field(min_length=1, max_length=253)] | None = None
    inventory_id: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    ip_address: str | None = None
    # Optional IAM administrative tenant when customer isolation uses a different ID.
    iam_tenant: Name | None = None

    @field_validator("ip_address")
    @classmethod
    def valid_ip(cls, value):
        return str(ip_address(value)) if value is not None else None

    @model_validator(mode="after")
    def falcon_pair(self):
        if bool(self.aid) != bool(self.cid):
            raise ValueError("Falcon binding requires both AID and CID")
        return self


class Grant(Model):
    tenant: Name
    edge: Edge
    roles: list[Literal["analyst", "auditor", "worker", "agent"]]
    # Existing policies keep their original authority when new tools are added.
    tools: list[Tool] = Field(default_factory=lambda: list(LEGACY_TOOLS))


class Identity(Model):
    kind: Literal["human", "worker", "agent"]
    grants: list[Grant]
    enabled: bool = True

    @model_validator(mode="after")
    def validate_roles(self):
        for grant in self.grants:
            if self.kind in ("worker", "agent") and grant.roles != [self.kind]:
                raise ValueError("service identities must have only their own role")
            if self.kind == "human" and any(role in grant.roles for role in ("worker", "agent")):
                raise ValueError("human identities cannot claim service jobs")
        return self


class Policy(Model):
    identities: dict[str, Identity]
    assets: list[Asset]

    @model_validator(mode="after")
    def unique_assets(self):
        if len({a.id for a in self.assets}) != len(self.assets):
            raise ValueError("asset IDs must be unique")
        falcon_assets = [a for a in self.assets if a.aid]
        if len({(a.cid, a.aid) for a in falcon_assets}) != len(falcon_assets):
            raise ValueError("a Falcon asset cannot belong to more than one tenant/edge")
        return self


class Principal(Model):
    subject: str
    expires_at: float
    tenant: str | None = None
    iam_principal: str | None = None
    # Kept only in server memory; never serialized in jobs, logs or API responses.
    access_token: SecretStr | None = Field(default=None, exclude=True, repr=False)
    source_ip: str = Field(default="127.0.0.1", exclude=True, repr=False)
    user_agent: str = Field(default="kubbiai", exclude=True, repr=False)


class JobRequest(Model):
    asset_id: Name
    tool: Tool
    limit: Annotated[int, Field(strict=True, ge=1, le=100)] = 25
    cursor: Annotated[str, Field(max_length=2048)] | None = None
    parameters: dict[str, JsonValue] = Field(default_factory=dict)


Text = Annotated[str, Field(max_length=512)]


class HostRecord(Model):
    type: Literal["host"] = "host"
    aid: HexID
    cid: HexID
    hostname: Text = ""
    platform: Text = ""
    status: Text = ""
    last_seen: Text = ""


class AlertRecord(Model):
    type: Literal["alert"] = "alert"
    aid: HexID
    cid: HexID
    id: Text
    name: Text = ""
    severity: Text = ""
    status: Text = ""
    timestamp: Text = ""


class VulnerabilityRecord(Model):
    type: Literal["vulnerability"] = "vulnerability"
    aid: HexID
    cid: HexID
    id: Text
    cve: Text = ""
    severity: Text = ""
    status: Text = ""
    updated_at: Text = ""


class ScopedRecord(Model):
    asset_id: Name
    tenant: Name
    edge: Edge


class InventoryScopedRecord(ScopedRecord):
    hostname: Text
    inventory_id: Text


class InventoryRecord(InventoryScopedRecord):
    type: Literal["inventory_host"] = "inventory_host"
    company: Text = ""
    operating_system: Text = ""
    status: Text = ""
    team: Text = ""
    edr_device_id: Text = ""
    datacenter: Text = ""
    asset_type: Text = ""
    impact: Text = ""
    product: Text = ""
    product_version: Text = ""
    asset_code: Text = ""
    cmdb_updated_at: Text = ""
    has_openaudit: bool = False
    has_edr: bool = False
    has_threatlocker: bool = False
    has_cloud_vm: bool = False
    has_cloud_database: bool = False


class InventorySoftwareRecord(InventoryScopedRecord):
    type: Literal["inventory_software"] = "inventory_software"
    product: Text
    vendor: Text
    version: Text
    cpe: Text = ""
    purl: Text = ""
    collected_at: Text = ""


class InventoryVulnerabilityRecord(InventoryScopedRecord):
    type: Literal["inventory_vulnerability"] = "inventory_vulnerability"
    product: Text
    vendor: Text
    version: Text
    id: Text
    title: Text = ""
    severity: Text = ""
    source_catalog: Text = ""
    cvss_v3: Annotated[float, Field(ge=0, le=10)] | None = None
    epss: Annotated[float, Field(ge=0, le=1)] | None = None


class InventorySecurityRecord(InventoryScopedRecord):
    type: Literal["inventory_security"] = "inventory_security"
    system: Literal["edr", "openaudit", "threatlocker"]
    present: bool
    status: Text = ""
    last_seen: Text = ""
    agent_version: Text = ""
    groups: Annotated[list[Text], Field(max_length=20)] = Field(default_factory=list)
    policies: Annotated[list[Text], Field(max_length=20)] = Field(default_factory=list)


class InventoryTopologyRecord(InventoryScopedRecord):
    type: Literal["inventory_topology"] = "inventory_topology"
    kind: Literal["vm", "database", "topology"]
    id: Text
    name: Text = ""
    parent_id: Text = ""
    customer_code: Text = ""
    environment: Text = ""
    product: Text = ""
    provider: Text = ""
    status: Text = ""
    private_ip: Text = ""
    public_ip: Text = ""


class InventoryNetworkRecord(InventoryScopedRecord):
    type: Literal["inventory_network"] = "inventory_network"
    ip: Text
    port: Annotated[int, Field(ge=0, le=65535)]
    firewall_rules: Annotated[list[Text], Field(max_length=5)] = Field(default_factory=list)
    rules_complete: bool = True


class InventoryExposureRecord(InventoryScopedRecord):
    type: Literal["inventory_exposure"] = "inventory_exposure"
    ip: Text
    port: Annotated[int, Field(ge=0, le=65535)]
    protocol: Text
    name: Text
    severity: Text
    cve: Text = ""
    plugin_id: Text = ""


class CloudflareIpRuleRecord(ScopedRecord):
    type: Literal["cloudflare_ip_rule"] = "cloudflare_ip_rule"
    ip_address: Text
    found: bool
    mode: Text = ""
    blocked_on_zone: bool | None = None
    updated_at: Text = ""


class LogRecord(ScopedRecord):
    type: Literal["elk_log"] = "elk_log"
    id: Text
    hostname: Text
    timestamp: Text
    message: Text = ""
    level: Text = ""
    rule_name: Text = ""


class RuleRecord(ScopedRecord):
    type: Literal["elk_rule"] = "elk_rule"
    id: Text
    name: Text
    enabled: bool
    severity: Text = ""
    updated_at: Text = ""


class CaseRecord(ScopedRecord):
    type: Literal["elk_case"] = "elk_case"
    id: Text
    title: Text
    status: Text
    severity: Text = ""
    updated_at: Text = ""


class WorkerSummaryRecord(ScopedRecord):
    type: Literal["worker_summary"] = "worker_summary"
    kind: Literal["rule_counts", "case_counts"]
    spaces: Annotated[list[Name], Field(min_length=1, max_length=10)]
    total: Annotated[int, Field(strict=True, ge=0)]
    open: Annotated[int, Field(strict=True, ge=0)] | None = None
    in_progress: Annotated[int, Field(strict=True, ge=0)] | None = None
    closed: Annotated[int, Field(strict=True, ge=0)] | None = None
    per_space: dict[Name, Annotated[int, Field(strict=True, ge=0)]] | None = None


class SearchRecord(ScopedRecord):
    type: Literal["elk_search"] = "elk_search"
    index: Annotated[str, Field(max_length=1024)]
    total: Annotated[int, Field(strict=True, ge=0)]
    relation: Literal["eq", "gte"] = "eq"
    hits: Annotated[list[dict[str, JsonValue]], Field(max_length=100)] = Field(default_factory=list)
    aggregations: dict[str, JsonValue] | None = None


class WorkerReadRecord(ScopedRecord):
    type: Literal["worker_read"] = "worker_read"
    module: Annotated[str, Field(max_length=64)]
    function: Annotated[str, Field(max_length=64)]
    environment: Name
    # The module output as returned, or a text prefix of it when it was truncated.
    data: JsonValue = None
    size: Annotated[int, Field(strict=True, ge=0)]
    truncated: bool = False


Record = Annotated[
    HostRecord
    | AlertRecord
    | VulnerabilityRecord
    | InventoryRecord
    | CloudflareIpRuleRecord
    | InventorySoftwareRecord
    | InventoryVulnerabilityRecord
    | InventorySecurityRecord
    | InventoryTopologyRecord
    | InventoryNetworkRecord
    | InventoryExposureRecord
    | LogRecord
    | RuleRecord
    | CaseRecord
    | WorkerSummaryRecord
    | SearchRecord
    | WorkerReadRecord,
    Field(discriminator="type"),
]


class ToolResult(Model):
    source: Literal[
        "crowdstrike", "inventory", "cloudflare", "elasticsearch", "kibana", "cluster_worker", "demo"
    ]
    records: Annotated[list[Record], Field(max_length=100)]
    next_cursor: Annotated[str, Field(max_length=2048)] | None = None
    observed_at: float
    truncated: bool = False
    notes: Annotated[list[Text], Field(max_length=8)] = Field(default_factory=list)
    # Worker call as executed (module, function, spaces/indices, filter) so analysts see the scope.
    query: dict[str, JsonValue] | None = None


ErrorCode = Literal[
    "upstream_error",
    "upstream_timeout",
    "rate_limited",
    "scope_mismatch",
    "invalid_response",
    "credentials_unavailable",
    "policy_denied",
    "execution_timeout",
]


class Completion(Model):
    lease_token: SecretStr
    result: ToolResult | None = None
    error: ErrorCode | None = None

    @model_validator(mode="after")
    def exactly_one_outcome(self):
        if (self.result is None) == (self.error is None):
            raise ValueError("provide exactly one of result or error")
        return self


class ApprovalDecision(Model):
    decision: Literal["approve", "reject"]


class ClaimRequest(Model):
    edge: Edge
