"""Bounded, host-scoped views of the Inventory graph. No caller-supplied GraphQL."""

import time

from kubbiai.catalog import ProductParameters
from kubbiai.connectors.http import ServiceClient, scope, text
from kubbiai.errors import ToolError
from kubbiai.models import (
    Asset,
    InventoryExposureRecord,
    InventoryNetworkRecord,
    InventoryRecord,
    InventorySecurityRecord,
    InventorySoftwareRecord,
    InventoryTopologyRecord,
    InventoryVulnerabilityRecord,
    JobRequest,
    ToolResult,
)

HOST_QUERY = """query HarnessHost($hostname: String!) {
  hosts(where: {hostname: $hostname}, options: {limit: 2}) {
    hostname edge { name }
    cmdb_info { id company_name operating_system asset_status team datacenter asset_type
      impact product product_version asset_code updated_at }
    edr_host { device_id hostname }
    openaudit_info { hostname }
    threatlocker_computer { hostname }
    cloud_vm { hostname virtual_machine_id c_code t_code }
    cloud_db { database_id }
  }
}"""
SOFTWARE_QUERY = """query HarnessSoftware($hostname: String!, $offset: Int!, $take: Int!) {
  hosts(where: {hostname: $hostname}, options: {limit: 2}) {
    hostname edge { name } cmdb_info { id }
    openaudit_info {
      hostname last_seen
      products(options: {offset: $offset, limit: $take,
        sort: [{product: ASC}, {vendor: ASC}, {version: ASC}]}) {
        product vendor version cpe purl
      }
    }
  }
}"""
VULNERABILITIES_QUERY = """query HarnessVulnerabilities(
  $hostname: String!, $product: String!, $vendor: String!, $version: String!, $offset: Int!, $take: Int!
) {
  hosts(where: {hostname: $hostname}, options: {limit: 2}) {
    hostname edge { name } cmdb_info { id }
    openaudit_info {
      hostname last_seen
      products(where: {product: $product, vendor: $vendor, version: $version}, options: {limit: 2}) {
        product vendor version
        vulnerabilities(options: {offset: $offset, limit: $take,
          sort: [{severityRank: DESC}, {vulnId: ASC}]}) {
          vulnId title severity source cvssV3BaseScore epssScore
        }
      }
    }
  }
}"""
SECURITY_QUERY = """query HarnessSecurity($hostname: String!) {
  hosts(where: {hostname: $hostname}, options: {limit: 2}) {
    hostname edge { name } cmdb_info { id }
    edr_host { hostname device_id status last_seen agent_version
      groups(options: {limit: 21}) { name }
      policies(options: {limit: 21}) { name enabled policy_type }
    }
    openaudit_info { hostname last_seen }
    threatlocker_computer { hostname driver_status_string threatLockerVersion }
  }
}"""
TOPOLOGY_QUERY = """query HarnessTopology($hostname: String!) {
  hosts(where: {hostname: $hostname}, options: {limit: 2}) {
    hostname edge { name } cmdb_info { id }
    cloud_vm { hostname virtual_machine_id topology_id c_code product provider
      topology_env private_ip floating_ip
      cloudTopologiesHasCloudVm(options: {limit: 21}) {
        topology_id topology_name c_code product provider topology_env
      }
    }
    cloud_db { database_id name topology_id c_code type status host_address host_floating_ip
      cloudTopologiesHasCloudDb(options: {limit: 21}) {
        topology_id topology_name c_code product provider topology_env
      }
    }
  }
}"""
NETWORK_QUERY = """query HarnessNetwork($hostname: String!, $offset: Int!, $take: Int!) {
  hosts(where: {hostname: $hostname}, options: {limit: 2}) {
    hostname edge { name }
    cmdb_info { id
      hasIpAddress(options: {offset: $offset, limit: $take, sort: [{ip: ASC}]}) {
        ip port
        firewallRules(options: {limit: 6}) { name action disabled edge { name } }
      }
    }
  }
}"""
EXPOSURE_QUERY = """query HarnessExposure($hostname: String!) {
  hostVulnerabilities(where: {hostname: $hostname}) {
    hostname ccode tcode
    nessusVulns { ip port protocol name severity cve pluginId }
  }
}"""

QUERIES = {
    "HarnessHost": HOST_QUERY,
    "HarnessSoftware": SOFTWARE_QUERY,
    "HarnessVulnerabilities": VULNERABILITIES_QUERY,
    "HarnessSecurity": SECURITY_QUERY,
    "HarnessTopology": TOPOLOGY_QUERY,
    "HarnessNetwork": NETWORK_QUERY,
    "HarnessExposure": EXPOSURE_QUERY,
}


def inventory_scope(asset: Asset) -> dict:
    return {**scope(asset), "hostname": asset.hostname, "inventory_id": asset.inventory_id}


def rows(value, *, maximum: int) -> list[dict]:
    if not isinstance(value, list) or len(value) > maximum or any(not isinstance(v, dict) for v in value):
        raise ToolError("invalid_response")
    return value


def relation(host: dict, field: str, asset: Asset, *, check_hostname: bool = True) -> dict | None:
    value = host.get(field)
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ToolError("invalid_response")
    if check_hostname and value.get("hostname") != asset.hostname:
        raise ToolError("scope_mismatch")
    return value


async def graphql(client: ServiceClient, operation: str, variables: dict) -> dict:
    return await client.read(
        "POST",
        "/graphql",
        json={
            "operationName": operation,
            "query": QUERIES[operation],
            "variables": variables,
        },
    )


async def guarded_host(client: ServiceClient, asset: Asset, operation: str, **variables) -> dict:
    payload = await graphql(client, operation, {"hostname": asset.hostname, **variables})
    hosts = rows(payload.get("data", {}).get("hosts"), maximum=2)
    if len(hosts) != 1:
        raise ToolError("scope_mismatch")
    host = hosts[0]
    cmdb = host.get("cmdb_info") or {}
    edge = host.get("edge") or {}
    if (
        host.get("hostname") != asset.hostname
        or cmdb.get("id") != asset.inventory_id
        or str(edge.get("name", "")).upper() != asset.edge
    ):
        raise ToolError("scope_mismatch")
    return host


def page(
    records: list,
    request: JobRequest,
    *,
    remote: bool = False,
    truncated: bool = False,
    notes: list[str] | None = None,
) -> ToolResult:
    offset = int(request.cursor or "0")
    window = records if remote else records[offset:]
    selected = window[: request.limit]
    more = len(window) > request.limit
    end = offset + len(selected)
    return ToolResult(
        source="inventory",
        observed_at=time.time(),
        records=selected,
        next_cursor=str(end) if more and end <= 9900 else None,
        truncated=truncated or (more and end > 9900),
        notes=notes or [],
    )


async def lookup_host(client: ServiceClient, asset: Asset, request: JobRequest) -> ToolResult:
    host = await guarded_host(client, asset, "HarnessHost")
    for field in ("edr_host", "openaudit_info", "threatlocker_computer", "cloud_vm"):
        relation(host, field, asset)
    cmdb = host["cmdb_info"]
    return page(
        [
            InventoryRecord(
                **inventory_scope(asset),
                company=text(cmdb.get("company_name")),
                operating_system=text(cmdb.get("operating_system")),
                status=text(cmdb.get("asset_status")),
                team=text(cmdb.get("team")),
                edr_device_id=text((host.get("edr_host") or {}).get("device_id")),
                datacenter=text(cmdb.get("datacenter")),
                asset_type=text(cmdb.get("asset_type")),
                impact=text(cmdb.get("impact")),
                product=text(cmdb.get("product")),
                product_version=text(cmdb.get("product_version")),
                asset_code=text(cmdb.get("asset_code")),
                cmdb_updated_at=text(cmdb.get("updated_at")),
                has_openaudit=host.get("openaudit_info") is not None,
                has_edr=host.get("edr_host") is not None,
                has_threatlocker=host.get("threatlocker_computer") is not None,
                has_cloud_vm=host.get("cloud_vm") is not None,
                has_cloud_database=host.get("cloud_db") is not None,
            )
        ],
        request,
    )


async def software(client: ServiceClient, asset: Asset, request: JobRequest) -> ToolResult:
    host = await guarded_host(
        client, asset, "HarnessSoftware", offset=int(request.cursor or "0"), take=request.limit + 1
    )
    audit = relation(host, "openaudit_info", asset)
    if audit is None:
        return page([], request, notes=["Open-AudIT ausente no grafo; software instalado não foi observado."])
    products = rows(audit.get("products"), maximum=request.limit + 1)
    return page(
        [
            InventorySoftwareRecord(
                **inventory_scope(asset),
                product=p["product"],
                vendor=p["vendor"],
                version=p["version"],
                cpe=text(p.get("cpe")),
                purl=text(p.get("purl")),
                collected_at=text(audit.get("last_seen")),
            )
            for p in products
        ],
        request,
        remote=True,
    )


async def vulnerabilities(client: ServiceClient, asset: Asset, request: JobRequest) -> ToolResult:
    parameters = ProductParameters.model_validate(request.parameters)
    host = await guarded_host(
        client,
        asset,
        "HarnessVulnerabilities",
        **parameters.model_dump(),
        offset=int(request.cursor or "0"),
        take=request.limit + 1,
    )
    audit = relation(host, "openaudit_info", asset)
    if audit is None:
        return page(
            [], request, notes=["Open-AudIT ausente no grafo; a associação produto/CVE não foi avaliada."]
        )
    products = rows(audit.get("products"), maximum=2)
    if not products:
        return page([], request, notes=["Esse produto/vendor/versão não consta na coleta do host."])
    if len(products) != 1 or any(products[0].get(k) != v for k, v in parameters.model_dump().items()):
        raise ToolError("scope_mismatch")
    findings = rows(products[0].get("vulnerabilities"), maximum=request.limit + 1)
    return page(
        [
            InventoryVulnerabilityRecord(
                **inventory_scope(asset),
                **parameters.model_dump(),
                id=text(v["vulnId"]),
                title=text(v.get("title")),
                severity=text(v.get("severity")),
                source_catalog=text(v.get("source")),
                cvss_v3=v.get("cvssV3BaseScore"),
                epss=v.get("epssScore"),
            )
            for v in findings
        ],
        request,
        remote=True,
        notes=["Associação de catálogo à versão instalada; não comprova exploração nem achado de scanner."],
    )


async def security(client: ServiceClient, asset: Asset, request: JobRequest) -> ToolResult:
    host = await guarded_host(client, asset, "HarnessSecurity")
    records, truncated = [], False
    for system, field in (
        ("edr", "edr_host"),
        ("openaudit", "openaudit_info"),
        ("threatlocker", "threatlocker_computer"),
    ):
        source = relation(host, field, asset)
        groups, policies = [], []
        if source is not None and system == "edr":
            if asset.aid and source.get("device_id") != asset.aid:
                raise ToolError("scope_mismatch")
            groups = rows(source.get("groups"), maximum=21)
            policies = rows(source.get("policies"), maximum=21)
            truncated = truncated or len(groups) > 20 or len(policies) > 20
        data = source or {}
        records.append(
            InventorySecurityRecord(
                **inventory_scope(asset),
                system=system,
                present=source is not None,
                status=text(data.get("status", data.get("driver_status_string"))),
                last_seen=text(data.get("last_seen")),
                agent_version=text(data.get("agent_version", data.get("threatLockerVersion"))),
                groups=[text(g.get("name")) for g in groups[:20]],
                policies=[
                    text(f"{p.get('policy_type', '')}: {p.get('name', '')}; enabled={p.get('enabled')}")
                    for p in policies[:20]
                ],
            )
        )
    return page(
        records,
        request,
        truncated=truncated,
        notes=["Presença no Inventory não confirma saúde atual do agente ou cobertura de prevenção."],
    )


async def topology(client: ServiceClient, asset: Asset, request: JobRequest) -> ToolResult:
    host = await guarded_host(client, asset, "HarnessTopology")
    records, truncated = [], False
    for field, kind, identifier, parents_key in (
        ("cloud_vm", "vm", "virtual_machine_id", "cloudTopologiesHasCloudVm"),
        ("cloud_db", "database", "database_id", "cloudTopologiesHasCloudDb"),
    ):
        entity = relation(host, field, asset, check_hostname=kind == "vm")
        if entity is None:
            continue
        records.append(
            InventoryTopologyRecord(
                **inventory_scope(asset),
                kind=kind,
                id=text(entity.get(identifier)),
                name=text(entity.get("name", entity.get("hostname"))),
                parent_id=text(entity.get("topology_id")),
                customer_code=text(entity.get("c_code")),
                environment=text(entity.get("topology_env")),
                product=text(entity.get("product", entity.get("type"))),
                provider=text(entity.get("provider")),
                status=text(entity.get("status")),
                private_ip=text(entity.get("private_ip", entity.get("host_address"))),
                public_ip=text(entity.get("floating_ip", entity.get("host_floating_ip"))),
            )
        )
        parents = rows(entity.get(parents_key), maximum=21)
        truncated = truncated or len(parents) > 20
        for parent in parents[:20]:
            if (
                not entity.get("c_code")
                or parent.get("c_code") != entity["c_code"]
                or str(parent.get("topology_id")) != str(entity.get("topology_id"))
            ):
                raise ToolError("scope_mismatch")
            records.append(
                InventoryTopologyRecord(
                    **inventory_scope(asset),
                    kind="topology",
                    id=text(parent.get("topology_id")),
                    name=text(parent.get("topology_name")),
                    customer_code=text(parent.get("c_code")),
                    environment=text(parent.get("topology_env")),
                    product=text(parent.get("product")),
                    provider=text(parent.get("provider")),
                )
            )
    return page(
        records,
        request,
        truncated=truncated,
        notes=[] if records else ["No cloud VM or database topology links found for this host."],
    )


async def network(client: ServiceClient, asset: Asset, request: JobRequest) -> ToolResult:
    host = await guarded_host(
        client, asset, "HarnessNetwork", offset=int(request.cursor or "0"), take=request.limit + 1
    )
    addresses = rows(host["cmdb_info"].get("hasIpAddress"), maximum=request.limit + 1)
    records, truncated = [], False
    for address in addresses:
        rules = rows(address.get("firewallRules"), maximum=6)
        names = []
        complete = len(rules) <= 5
        for rule in rules[:5]:
            edges = rows(rule.get("edge"), maximum=100)
            if any(str(e.get("name", "")).upper() == asset.edge for e in edges):
                names.append(
                    text(
                        f"{rule.get('name', '')}: action={rule.get('action', '')}; "
                        f"disabled={rule.get('disabled', '')}"
                    )
                )
            else:
                complete = False
        truncated = truncated or not complete
        records.append(
            InventoryNetworkRecord(
                **inventory_scope(asset),
                ip=text(address["ip"]),
                port=address["port"],
                firewall_rules=names,
                rules_complete=complete,
            )
        )
    return page(
        records,
        request,
        remote=True,
        truncated=truncated,
        notes=[
            "Relações de inventário; IP/porta/regra não comprovam conectividade. "
            "Porta 0 indica valor desconhecido."
        ],
    )


async def exposure(client: ServiceClient, asset: Asset, request: JobRequest) -> ToolResult:
    anchor = await guarded_host(client, asset, "HarnessHost")
    vm = relation(anchor, "cloud_vm", asset)
    if vm is None:
        return page([], request, notes=["No linked cloud VM: Nessus exposure query does not apply."])
    if not vm.get("c_code") or not vm.get("t_code"):
        raise ToolError("scope_mismatch")
    payload = await graphql(client, "HarnessExposure", {"hostname": asset.hostname})
    hosts = rows(payload.get("data", {}).get("hostVulnerabilities"), maximum=1)
    findings = []
    for host in hosts:
        if (
            host.get("hostname") != asset.hostname
            or host.get("ccode") != vm["c_code"]
            or host.get("tcode") != vm["t_code"]
        ):
            raise ToolError("scope_mismatch")
        findings = rows(host.get("nessusVulns"), maximum=10000)
    records = [
        InventoryExposureRecord(
            **inventory_scope(asset),
            ip=text(v.get("ip")),
            port=v.get("port") or 0,
            protocol=text(v.get("protocol")),
            name=text(v.get("name")),
            severity=text(v.get("severity")),
            cve=text(v.get("cve")),
            plugin_id=text(v.get("pluginId")),
        )
        for v in findings
    ]
    return page(
        records,
        request,
        notes=[
            "Nessus findings linked via the cloud topology graph; "
            "this query does not return the original scan date.",
            "Local pagination over a byte-bounded response; "
            "the upstream endpoint does not paginate inner findings.",
        ],
    )
