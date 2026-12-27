"""Connectors evaluated for Milestone 12 but intentionally not implemented yet.

They are listed in the marketplace as "evaluated" with the reason, so the catalogue is honest
about coverage without shipping untested adapters.
"""

from __future__ import annotations

from app.integrations.framework.contracts import ConnectorDefinition
from app.integrations.framework.registry import registry
from app.models.enums import IntegrationAuthType, IntegrationCategory

EVALUATED: tuple[ConnectorDefinition, ...] = (
    ConnectorDefinition(
        key="datadog",
        name="Datadog",
        category=IntegrationCategory.monitoring,
        description="Datadog monitors and events.",
        auth_type=IntegrationAuthType.api_key,
        implemented=False,
        evaluated_reason="Monitoring is covered by Prometheus, Grafana and Loki; Datadog needs site-specific API hosts and key pairs tested against a real account.",
    ),
    ConnectorDefinition(
        key="new_relic",
        name="New Relic",
        category=IntegrationCategory.monitoring,
        description="New Relic alerts and entity inventory.",
        auth_type=IntegrationAuthType.api_key,
        implemented=False,
        evaluated_reason="NerdGraph covers the same signals as Prometheus alerts; deferred until a test account is available.",
    ),
    ConnectorDefinition(
        key="elastic",
        name="Elastic / OpenSearch",
        category=IntegrationCategory.monitoring,
        description="Elasticsearch/OpenSearch cluster health and alerts.",
        auth_type=IntegrationAuthType.basic_auth,
        implemented=False,
        evaluated_reason="Loki covers log search for this milestone; Elastic needs version-specific APIs (7.x/8.x/OpenSearch).",
    ),
    ConnectorDefinition(
        key="splunk",
        name="Splunk",
        category=IntegrationCategory.monitoring,
        description="Splunk alert search.",
        auth_type=IntegrationAuthType.bearer_token,
        implemented=False,
        evaluated_reason="Logs are covered by Loki; Splunk REST interfaces vary between Cloud and Enterprise deployments.",
    ),
    ConnectorDefinition(
        key="jira_service_management",
        name="Jira Service Management",
        category=IntegrationCategory.itsm,
        description="Service desk requests and queues.",
        auth_type=IntegrationAuthType.basic_auth,
        implemented=False,
        evaluated_reason="The Jira connector already creates and syncs issues with the same auth; JSM adds per-site request-type and portal field configuration that cannot be verified here.",
    ),
    ConnectorDefinition(
        key="zendesk",
        name="Zendesk",
        category=IntegrationCategory.itsm,
        description="Zendesk tickets.",
        auth_type=IntegrationAuthType.bearer_token,
        implemented=False,
        evaluated_reason="Jira and ServiceNow cover the incident-to-ticket path; Zendesk needs ticket-form configuration per account.",
    ),
    ConnectorDefinition(
        key="freshservice",
        name="Freshservice",
        category=IntegrationCategory.itsm,
        description="Freshservice tickets.",
        auth_type=IntegrationAuthType.api_key,
        implemented=False,
        evaluated_reason="Not in the primary ITSM set; deferred behind Jira and ServiceNow.",
    ),
    ConnectorDefinition(
        key="pagerduty",
        name="PagerDuty",
        category=IntegrationCategory.communication,
        description="On-call paging through the Events API.",
        auth_type=IntegrationAuthType.api_key,
        implemented=False,
        evaluated_reason="Paging cannot be verified without triggering a real incident; Slack, Teams, SMTP and signed webhooks cover notifications.",
    ),
    ConnectorDefinition(
        key="opsgenie",
        name="Opsgenie",
        category=IntegrationCategory.communication,
        description="On-call alerts.",
        auth_type=IntegrationAuthType.api_key,
        implemented=False,
        evaluated_reason="Same reason as PagerDuty: alert creation has real on-call side effects.",
    ),
    ConnectorDefinition(
        key="jenkins",
        name="Jenkins",
        category=IntegrationCategory.developer,
        description="Jenkins build events.",
        auth_type=IntegrationAuthType.basic_auth,
        implemented=False,
        evaluated_reason="The generic CI/CD webhook already accepts signed Jenkins deployment events; a dedicated Jenkins client needs instance-specific job layouts.",
    ),
    ConnectorDefinition(
        key="argocd",
        name="Argo CD",
        category=IntegrationCategory.developer,
        description="Argo CD sync and deployment events.",
        auth_type=IntegrationAuthType.bearer_token,
        implemented=False,
        evaluated_reason="Argo CD emits signed webhooks into the generic CI/CD connector; a full sync-status client is deferred.",
    ),
    ConnectorDefinition(
        key="ansible",
        name="Configuration management (Ansible)",
        category=IntegrationCategory.developer,
        description="Configuration run events.",
        auth_type=IntegrationAuthType.webhook_secret,
        implemented=False,
        evaluated_reason="Configuration run events can be posted through the generic CI/CD webhook; no native adapter is justified yet.",
    ),
    ConnectorDefinition(
        key="windows_host",
        name="Windows host",
        category=IntegrationCategory.infrastructure,
        description="Windows host metrics and inventory.",
        auth_type=IntegrationAuthType.basic_auth,
        implemented=False,
        evaluated_reason="Windows hosts can be monitored through Prometheus windows_exporter and the Prometheus connector; WinRM remote access is not needed for read-only observability.",
    ),
    ConnectorDefinition(
        key="vmware_vcenter",
        name="VMware vCenter / VM inventory",
        category=IntegrationCategory.infrastructure,
        description="Virtual machine inventory.",
        auth_type=IntegrationAuthType.basic_auth,
        implemented=False,
        evaluated_reason="VM inventory is available through the cloud connectors; vCenter session APIs need a live vSphere lab.",
    ),
    ConnectorDefinition(
        key="database_readonly",
        name="Database (read-only)",
        category=IntegrationCategory.infrastructure,
        description="Read-only health and inventory for PostgreSQL and similar databases.",
        auth_type=IntegrationAuthType.basic_auth,
        implemented=False,
        evaluated_reason="Databases are monitored through postgres_exporter and Prometheus or native exporters; direct SQL access from SENTINEL would widen its blast radius.",
    ),
    ConnectorDefinition(
        key="network_snmp",
        name="Network devices (SNMP)",
        category=IntegrationCategory.infrastructure,
        description="Switch, router and firewall inventory.",
        auth_type=IntegrationAuthType.api_key,
        implemented=False,
        evaluated_reason="SNMP is best collected by the Prometheus snmp_exporter; direct SNMP walks need lab hardware to verify.",
    ),
    ConnectorDefinition(
        key="oracle_cloud",
        name="Oracle Cloud Infrastructure",
        category=IntegrationCategory.cloud,
        description="Read-only OCI inventory.",
        auth_type=IntegrationAuthType.api_key,
        implemented=False,
        evaluated_reason="AWS, Azure and GCP cover the primary cloud inventories; OCI request signing needs a live tenancy to test.",
    ),
)


def register_evaluated() -> None:
    for definition in EVALUATED:
        if registry.definition(definition.key) is None:
            registry.register_evaluated(definition)


register_evaluated()
