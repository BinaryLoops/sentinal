"""Read-only cloud inventory connectors: AWS, Azure and Google Cloud.

Every connector only calls provider list/read APIs. Nothing here can create, modify or delete
cloud resources. Credentials are expected to carry read-only roles (Viewer / ReadOnly / Viewer).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlencode

from app.integrations.connectors.common import health, json_dict, json_list
from app.integrations.framework.contracts import (
    CAP_HEALTH,
    CAP_READ,
    CAP_SYNC,
    CAP_TEST,
    ConfigField,
    Connector,
    ConnectorContext,
    ConnectorDefinition,
    HealthResult,
    SyncResult,
)
from app.integrations.framework.errors import ConnectorAuthError, ConnectorBadResponse
from app.integrations.framework.registry import registry
from app.models.enums import IntegrationAuthType, IntegrationCategory

# --------------------------------------------------------------------------------------------
# AWS Signature Version 4 (stdlib only, query API form bodies)
# --------------------------------------------------------------------------------------------


def _sign(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).digest()


def sigv4_headers(
    *,
    method: str,
    url: str,
    region: str,
    service: str,
    access_key: str,
    secret_key: str,
    body: str = "",
    headers: dict[str, str] | None = None,
    now: datetime | None = None,
    session_token: str | None = None,
) -> dict[str, str]:
    """Return headers with an AWS4-HMAC-SHA256 Authorization header for a single request."""
    from urllib.parse import urlsplit

    parsed = urlsplit(url)
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    amz_date = moment.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = moment.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    canonical_uri = quote(parsed.path or "/", safe="/-_.~")
    pairs = []
    if parsed.query:
        for item in parsed.query.split("&"):
            if "=" in item:
                key, value = item.split("=", 1)
            else:
                key, value = item, ""
            pairs.append((quote(key, safe="-_.~"), quote(value, safe="-_.~")))
        pairs.sort()
    canonical_query = "&".join(f"{k}={v}" for k, v in pairs)
    base_headers = {k.lower(): v.strip() for k, v in (headers or {"host": parsed.netloc}).items()}
    base_headers.setdefault("host", parsed.netloc)
    base_headers["x-amz-date"] = amz_date
    if session_token:
        base_headers["x-amz-security-token"] = session_token
    signed_names = sorted(base_headers)
    canonical_headers = "".join(f"{name}:{base_headers[name]}\n" for name in signed_names)
    signed_headers = ";".join(signed_names)
    canonical_request = "\n".join([method.upper(), canonical_uri, canonical_query, canonical_headers, signed_headers, payload_hash])
    scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()]
    )
    key_date = _sign(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    key_region = _sign(key_date, region)
    key_service = _sign(key_region, service)
    signing_key = _sign(key_service, "aws4_request")
    signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    authorization = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed_headers}, Signature={signature}"
    )
    result = {name: value for name, value in base_headers.items()}
    result["Authorization"] = authorization
    return result


def _strip_namespaces(root: ET.Element) -> ET.Element:
    for element in root.iter():
        if isinstance(element.tag, str) and "}" in element.tag:
            element.tag = element.tag.rsplit("}", 1)[-1]
    return root


def _xml_text(node: ET.Element | None, path: str) -> str:
    if node is None:
        return ""
    found = node.find(path)
    return (found.text or "").strip() if found is not None else ""


def _tags(node: ET.Element | None) -> dict[str, str]:
    tags: dict[str, str] = {}
    if node is None:
        return tags
    for tag in node.iter():
        local = tag.tag.rsplit("}", 1)[-1] if isinstance(tag.tag, str) else ""
        if local not in ("tag", "item"):
            continue
        key = _xml_text(tag, "key") or _xml_text(tag, "Key")
        value = _xml_text(tag, "value") or _xml_text(tag, "Value")
        if key:
            tags[key] = value
    return tags


def parse_ec2_instances(xml_text: str, region: str) -> list[dict]:
    root = _strip_namespaces(ET.fromstring(xml_text))
    resources = []
    for item in root.iter():
        if not item.tag.endswith("item"):
            continue
        if item.find("instanceId") is None:
            continue
        instance_id = _xml_text(item, "instanceId")
        tags = _tags(item.find("tagSet"))
        subnet_id = _xml_text(item, "subnetId")
        vpc_id = _xml_text(item, "vpcId")
        security_groups = [group.text for group in item.findall("groupSet/item/groupId") if group.text]
        dependencies = [dep for dep in [vpc_id, subnet_id, *security_groups] if dep]
        resources.append(
            {
                "provider": "aws",
                "resource_type": "ec2_instance",
                "external_id": instance_id,
                "name": tags.get("Name") or instance_id,
                "region": region,
                "status": _xml_text(item, "instanceState/name") or "unknown",
                "labels": tags,
                "attributes": {
                    "instance_type": _xml_text(item, "instanceType"),
                    "availability_zone": _xml_text(item, "placement/availabilityZone"),
                    "private_ip": _xml_text(item, "privateIpAddress"),
                    "public_ip": _xml_text(item, "ipAddress"),
                    "vpc_id": vpc_id,
                    "subnet_id": subnet_id,
                    "security_groups": security_groups,
                    "launch_time": _xml_text(item, "launchTime"),
                    "platform": _xml_text(item, "platformDetails") or "linux",
                },
                "dependencies": dependencies,
            }
        )
    return resources


def parse_rds_instances(xml_text: str, region: str) -> list[dict]:
    root = _strip_namespaces(ET.fromstring(xml_text))
    resources = []
    for item in root.iter():
        if not item.tag.endswith("DBInstance"):
            continue
        identifier = _xml_text(item, "DBInstanceIdentifier")
        if not identifier:
            continue
        resources.append(
            {
                "provider": "aws",
                "resource_type": "rds_instance",
                "external_id": identifier,
                "name": identifier,
                "region": region,
                "status": _xml_text(item, "DBInstanceStatus") or "unknown",
                "labels": {},
                "attributes": {
                    "engine": _xml_text(item, "Engine"),
                    "engine_version": _xml_text(item, "EngineVersion"),
                    "instance_class": _xml_text(item, "DBInstanceClass"),
                    "multi_az": _xml_text(item, "MultiAZ") == "true",
                    "storage_gb": _xml_text(item, "AllocatedStorage"),
                    "endpoint": _xml_text(item, "Endpoint/Address"),
                },
                "dependencies": [],
            }
        )
    return resources


class AwsConnector(Connector):
    definition = ConnectorDefinition(
        key="aws",
        name="Amazon Web Services",
        category=IntegrationCategory.cloud,
        description="Read-only EC2 and RDS inventory using an access key with ReadOnlyAccess (SigV4).",
        auth_type=IntegrationAuthType.aws_keys,
        fields=(
            ConfigField("access_key_id", "Access key id", "string", required=True),
            ConfigField("secret_access_key", "Secret access key", "secret", required=True),
            ConfigField("session_token", "Session token", "secret", help="Optional, for temporary STS credentials."),
            ConfigField("region", "Region", "string", required=True, default="us-east-1"),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_SYNC, CAP_READ),
        rate_limit_per_second=5.0,
        sync_label="Sync EC2 and RDS inventory",
        notes="Only DescribeInstances and DescribeDBInstances are ever called.",
    )

    def _signed_headers(self, ctx: ConnectorContext, service: str, url: str, body: str) -> dict[str, str]:
        return sigv4_headers(
            method="POST",
            url=url,
            region=ctx.setting("region") or "us-east-1",
            service=service,
            access_key=ctx.secret("access_key_id"),
            secret_key=ctx.secret("secret_access_key"),
            session_token=ctx.secret("session_token") or None,
            body=body,
            headers={"host": url.split("://", 1)[1].split("/", 1)[0], "content-type": "application/x-www-form-urlencoded"},
            now=ctx.now,
        )

    async def _aws_call(self, ctx: ConnectorContext, service: str, url: str, form: dict[str, str]) -> str:
        body = urlencode(form)
        headers = self._signed_headers(ctx, service, url, body)
        http = ctx.http_client(timeout=12.0)
        response = await http.request("POST", url, headers=headers, content=body)
        return response.text

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        region = ctx.setting("region") or "us-east-1"
        try:
            await self._aws_call(ctx, "ec2", f"https://ec2.{region}.amazonaws.com/", {"Action": "DescribeInstances", "Version": "2016-11-15", "MaxResults": "5"})
        except Exception as exc:  # noqa: BLE001 - mapped below
            name = type(exc).__name__
            if isinstance(exc, ConnectorAuthError) or "403" in str(exc) or "401" in str(exc):
                return health(False, "AWS rejected the credentials (check the access key and ec2:DescribeInstances permission)")
            return health(False, f"AWS connection test failed: {name}")
        return health(True, f"AWS credentials accepted in {region}")

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def sync(self, ctx: ConnectorContext) -> SyncResult:
        region = ctx.setting("region") or "us-east-1"
        ec2_xml = await self._aws_call(ctx, "ec2", f"https://ec2.{region}.amazonaws.com/", {"Action": "DescribeInstances", "Version": "2016-11-15", "MaxResults": "1000"})
        resources = parse_ec2_instances(ec2_xml, region)
        summary = {"region": region, "ec2_instances": len(resources)}
        rds_xml = await self._aws_call(ctx, "rds", f"https://rds.{region}.amazonaws.com/", {"Action": "DescribeDBInstances", "Version": "2014-10-31"})
        rds = parse_rds_instances(rds_xml, region)
        resources.extend(rds)
        summary["rds_instances"] = len(rds)
        return SyncResult(provider="aws", resources=resources, summary=summary)

    async def read(self, ctx: ConnectorContext, operation: str, params: dict) -> dict:
        if operation != "ec2_instances":
            raise ConnectorBadResponse(f"Unsupported operation: {operation}")
        region = ctx.setting("region") or "us-east-1"
        xml = await self._aws_call(ctx, "ec2", f"https://ec2.{region}.amazonaws.com/", {"Action": "DescribeInstances", "Version": "2016-11-15", "MaxResults": "50"})
        instances = parse_ec2_instances(xml, region)
        return {"region": region, "count": len(instances), "instances": [{"id": r["external_id"], "name": r["name"], "status": r["status"], "type": r["attributes"]["instance_type"]} for r in instances[:50]]}


# --------------------------------------------------------------------------------------------
# Azure: OAuth client credentials + Azure Resource Graph (read-only)
# --------------------------------------------------------------------------------------------


class AzureConnector(Connector):
    definition = ConnectorDefinition(
        key="azure",
        name="Microsoft Azure",
        category=IntegrationCategory.cloud,
        description="Read-only subscription inventory through Azure Resource Graph using a service principal with Reader.",
        auth_type=IntegrationAuthType.oauth_client,
        fields=(
            ConfigField("tenant_id", "Tenant id", "string", required=True),
            ConfigField("client_id", "Client id", "string", required=True),
            ConfigField("client_secret", "Client secret", "secret", required=True),
            ConfigField("subscription_id", "Subscription id", "string", required=True),
            ConfigField("resource_group", "Resource group", "string", help="Optional; limits inventory to one resource group."),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_SYNC, CAP_READ),
        rate_limit_per_second=4.0,
        sync_label="Sync subscription inventory",
        notes="Calls only the Resource Graph read API and resource group list; the Reader role is sufficient.",
    )

    async def _token(self, ctx: ConnectorContext) -> str:
        http = ctx.http_client(timeout=10.0)
        response = await http.request(
            "POST",
            f"https://login.microsoftonline.com/{ctx.setting('tenant_id')}/oauth2/v2.0/token",
            data={
                "grant_type": "client_credentials",
                "client_id": ctx.secret("client_id"),
                "client_secret": ctx.secret("client_secret"),
                "scope": "https://management.azure.com/.default",
            },
        )
        body = json_dict(response.body)
        token = str(body.get("access_token") or "")
        if not token:
            raise ConnectorAuthError("Azure did not return an access token")
        return token

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        token = await self._token(ctx)
        http = ctx.http_client(timeout=10.0)
        response = await http.request(
            "GET",
            f"https://management.azure.com/subscriptions/{ctx.setting('subscription_id')}/resourcegroups",
            params={"api-version": "2021-04-01"},
            headers={"Authorization": f"Bearer {token}"},
        )
        groups = json_list(json_dict(response.body).get("value"))
        return health(True, f"Azure subscription reachable ({len(groups)} resource groups)", latency_ms=response.elapsed_ms, http_status=response.status_code, details={"resource_groups": len(groups)})

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def sync(self, ctx: ConnectorContext) -> SyncResult:
        token = await self._token(ctx)
        query = "Resources | project id, name, type, location, resourceGroup, tags, kind, sku, properties"
        if ctx.setting("resource_group"):
            safe = str(ctx.setting("resource_group")).replace("'", "")
            query = f"Resources | where resourceGroup =~ '{safe}' | project id, name, type, location, resourceGroup, tags, kind, sku, properties"
        http = ctx.http_client(timeout=20.0)
        headers = {"Authorization": f"Bearer {token}"}
        url = f"https://management.azure.com/providers/Microsoft.ResourceGraph/resources?api-version=2022-10-01"
        resources: list[dict] = []
        skip_token = None
        for _ in range(5):
            payload = {"subscriptions": [ctx.setting("subscription_id")], "query": query, "options": {"$top": 1000}}
            if skip_token:
                payload["options"]["$skipToken"] = skip_token
            response = await http.request("POST", url, headers=headers, json=payload)
            body = json_dict(response.body)
            for item in json_list(body.get("data")):
                item = json_dict(item)
                props = json_dict(item.get("properties"))
                deps = []
                for key in ("networkProfile", "subnet", "virtualNetwork", "vnetId", "subnetId"):
                    value = props.get(key)
                    if isinstance(value, dict) and value.get("id"):
                        deps.append(str(value["id"]))
                resources.append(
                    {
                        "provider": "azure",
                        "resource_type": str(item.get("type") or "unknown"),
                        "external_id": str(item.get("id")),
                        "name": str(item.get("name") or ""),
                        "region": str(item.get("location") or ""),
                        "status": str(props.get("provisioningState") or props.get("status") or "unknown"),
                        "labels": {str(k): str(v) for k, v in json_dict(item.get("tags")).items()},
                        "attributes": {
                            "resource_group": item.get("resourceGroup", ""),
                            "kind": item.get("kind", ""),
                            "sku": json_dict(item.get("sku")).get("name", ""),
                        },
                        "dependencies": deps,
                    }
                )
            skip_token = body.get("$skipToken")
            if not skip_token:
                break
        return SyncResult(provider="azure", resources=resources, summary={"resources": len(resources)})

    async def read(self, ctx: ConnectorContext, operation: str, params: dict) -> dict:
        if operation != "resources":
            raise ConnectorBadResponse(f"Unsupported operation: {operation}")
        result = await self.sync(ctx)
        return {"count": len(result.resources), "resources": [{"id": r["external_id"], "name": r["name"], "type": r["resource_type"], "status": r["status"]} for r in result.resources[:50]]}


# --------------------------------------------------------------------------------------------
# Google Cloud: service account JWT -> OAuth token; Compute API read-only inventory
# --------------------------------------------------------------------------------------------


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _der_children(data: bytes) -> list[bytes]:
    """Parse one level of DER SEQUENCE children (length-prefixed)."""
    out: list[bytes] = []
    index = 0
    while index < len(data):
        start = index
        tag = data[index]
        index += 1
        length = data[index]
        index += 1
        if length & 0x80:
            count = length & 0x7F
            length = int.from_bytes(data[index : index + count], "big")
            index += count
        index += length
        out.append(data[start:index])
    return out


def _read_tlv(data: bytes) -> tuple[int, bytes, bytes]:
    tag = data[0]
    index = 1
    length = data[index]
    index += 1
    if length & 0x80:
        count = length & 0x7F
        length = int.from_bytes(data[index : index + count], "big")
        index += count
    return tag, data[index : index + length], data[index + length :]


def parse_rsa_private_key(pem: str) -> tuple[int, int]:
    """Extract (n, d) from a PKCS#8 or PKCS#1 RSA private key PEM using stdlib only."""
    lines = [line.strip() for line in pem.strip().splitlines() if line.strip() and not line.startswith("-----")]
    der = base64.b64decode("".join(lines))
    tag, body, _ = _read_tlv(der)
    if tag != 0x30:
        raise ValueError("Unsupported private key encoding")
    children = _der_children(body)
    if children and children[0][:1] == b"\x02" and len(children) > 1 and children[1][:1] == b"\x30":
        # PKCS#8: version, AlgorithmIdentifier, OCTET STRING(privateKey)
        private = children[2]
        tag, private_body, _ = _read_tlv(private)
        if tag != 0x04:
            raise ValueError("Unsupported private key structure")
        _, body, _ = _read_tlv(private_body)
        children = _der_children(body)
    if len(children) < 4:
        raise ValueError("Unsupported private key structure")
    integers = []
    for child in children[:8]:
        tag, body, _ = _read_tlv(child)
        if tag == 0x02:
            integers.append(int.from_bytes(body, "big"))
    if len(integers) < 4:
        raise ValueError("Unsupported private key structure")
    return integers[1], integers[3]


_DIGEST_INFO_SHA256 = bytes.fromhex("3031300d060960864801650304020105000420")


def rs256_sign(private_key_pem: str, message: bytes) -> bytes:
    """RSASSA-PKCS1-v1_5 with SHA-256, implemented with Python big integers."""
    n, d = parse_rsa_private_key(private_key_pem)
    modulus_bytes = (n.bit_length() + 7) // 8
    digest = hashlib.sha256(message).digest()
    encoded = _DIGEST_INFO_SHA256 + digest
    padding_len = modulus_bytes - len(encoded) - 3
    if padding_len < 8:
        raise ValueError("RSA modulus too small")
    block = b"\x00\x01" + b"\xff" * padding_len + b"\x00" + encoded
    signature = pow(int.from_bytes(block, "big"), d, n)
    return signature.to_bytes(modulus_bytes, "big")


class GcpConnector(Connector):
    definition = ConnectorDefinition(
        key="gcp",
        name="Google Cloud",
        category=IntegrationCategory.cloud,
        description="Read-only Compute Engine inventory using a service account with the Viewer role.",
        auth_type=IntegrationAuthType.service_account,
        fields=(
            ConfigField("project_id", "Project id", "string", required=True),
            ConfigField("service_account_json", "Service account key (JSON)", "secret", required=True, help="Read-only Viewer service account key."),
            ConfigField("region", "Region filter", "string", help="Optional region prefix filter, for example europe-west1."),
        ),
        capabilities=(CAP_TEST, CAP_HEALTH, CAP_SYNC, CAP_READ),
        rate_limit_per_second=4.0,
        sync_label="Sync Compute Engine inventory",
        notes="Calls compute.instances.list, compute.disks.list and compute.networks.list only.",
    )

    async def _access_token(self, ctx: ConnectorContext) -> str:
        try:
            info = json.loads(ctx.secret("service_account_json"))
        except ValueError:
            raise ConnectorAuthError("Service account key is not valid JSON") from None
        email = str(info.get("client_email") or "")
        private_key = str(info.get("private_key") or "")
        if not email or not private_key:
            raise ConnectorAuthError("Service account key is missing client_email or private_key")
        now = int(ctx.now.timestamp())
        header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
        claims = _b64url(
            json.dumps(
                {
                    "iss": email,
                    "scope": "https://www.googleapis.com/auth/compute.readonly",
                    "aud": "https://oauth2.googleapis.com/token",
                    "iat": now,
                    "exp": now + 3600,
                }
            ).encode()
        )
        unsigned = f"{header}.{claims}".encode("ascii")
        signature = _b64url(rs256_sign(private_key, unsigned))
        assertion = f"{header}.{claims}.{signature}"
        http = ctx.http_client(timeout=10.0)
        response = await http.request(
            "POST",
            "https://oauth2.googleapis.com/token",
            data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
        )
        token = str(json_dict(response.body).get("access_token") or "")
        if not token:
            raise ConnectorAuthError("Google did not return an access token")
        return token

    async def test_connection(self, ctx: ConnectorContext) -> HealthResult:
        token = await self._access_token(ctx)
        http = ctx.http_client(timeout=12.0)
        response = await http.request(
            "GET",
            f"https://compute.googleapis.com/compute/v1/projects/{ctx.setting('project_id')}/aggregated/instances",
            params={"maxResults": 5},
            headers={"Authorization": f"Bearer {token}"},
        )
        return health(True, "Google Cloud service account accepted", latency_ms=response.elapsed_ms, http_status=response.status_code)

    async def health_check(self, ctx: ConnectorContext) -> HealthResult:
        return await self.test_connection(ctx)

    async def sync(self, ctx: ConnectorContext) -> SyncResult:
        token = await self._access_token(ctx)
        http = ctx.http_client(timeout=20.0)
        headers = {"Authorization": f"Bearer {token}"}
        project = ctx.setting("project_id")
        region_filter = str(ctx.setting("region") or "")
        resources: list[dict] = []
        instances = await http.request("GET", f"https://compute.googleapis.com/compute/v1/projects/{project}/aggregated/instances", params={"maxResults": 500}, headers=headers)
        for scope, payload in json_dict(json_dict(instances.body).get("items")).items():
            zone = str(scope).rsplit("/", 1)[-1]
            if region_filter and not zone.startswith(region_filter):
                continue
            for item in json_list(json_dict(payload).get("instances")):
                item = json_dict(item)
                labels = {str(k): str(v) for k, v in json_dict(item.get("labels")).items()}
                deps = [n for n in [str(item.get("networkInterfaces", [{}])[0].get("network", "")).rsplit("/", 1)[-1] if item.get("networkInterfaces") else ""] if n]
                resources.append(
                    {
                        "provider": "gcp",
                        "resource_type": "gce_instance",
                        "external_id": str(item.get("id") or item.get("name")),
                        "name": str(item.get("name") or ""),
                        "region": zone.rsplit("-", 1)[0],
                        "status": str(item.get("status") or "unknown").lower(),
                        "labels": labels,
                        "attributes": {
                            "zone": zone,
                            "machine_type": str(item.get("machineType") or "").rsplit("/", 1)[-1],
                            "network": [str(ni.get("network", "")).rsplit("/", 1)[-1] for ni in json_list(item.get("networkInterfaces")) if isinstance(ni, dict)],
                            "creation_timestamp": item.get("creationTimestamp", ""),
                        },
                        "dependencies": deps,
                    }
                )
        disks_response = await http.request("GET", f"https://compute.googleapis.com/compute/v1/projects/{project}/aggregated/disks", params={"maxResults": 500}, headers=headers)
        disk_count = 0
        for scope, payload in json_dict(json_dict(disks_response.body).get("items")).items():
            zone = str(scope).rsplit("/", 1)[-1]
            if region_filter and not zone.startswith(region_filter):
                continue
            for item in json_list(json_dict(payload).get("disks")):
                item = json_dict(item)
                disk_count += 1
                resources.append(
                    {
                        "provider": "gcp",
                        "resource_type": "gce_disk",
                        "external_id": str(item.get("id") or item.get("name")),
                        "name": str(item.get("name") or ""),
                        "region": zone.rsplit("-", 1)[0],
                        "status": str(item.get("status") or "unknown").lower(),
                        "labels": {str(k): str(v) for k, v in json_dict(item.get("labels")).items()},
                        "attributes": {"zone": zone, "size_gb": item.get("sizeGb", ""), "type": str(item.get("type") or "").rsplit("/", 1)[-1]},
                        "dependencies": [],
                    }
                )
        return SyncResult(provider="gcp", resources=resources, summary={"project": project, "instances": len(resources) - disk_count, "disks": disk_count})

    async def read(self, ctx: ConnectorContext, operation: str, params: dict) -> dict:
        if operation != "instances":
            raise ConnectorBadResponse(f"Unsupported operation: {operation}")
        result = await self.sync(ctx)
        instances = [r for r in result.resources if r["resource_type"] == "gce_instance"]
        return {"count": len(instances), "instances": [{"name": r["name"], "status": r["status"], "zone": r["attributes"]["zone"], "machine_type": r["attributes"]["machine_type"]} for r in instances[:50]]}


registry.register(AwsConnector())
registry.register(AzureConnector())
registry.register(GcpConnector())
