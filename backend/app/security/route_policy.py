"""Maps every API endpoint to the permission it requires (deny by default).

The registry is keyed by ``<module>.<endpoint function name>``. Any endpoint that is not
listed here is denied, so a newly added route cannot be exposed accidentally. Tests assert
that every registered route has a policy and that public routes are a short, known list.
"""

from __future__ import annotations

from app.security.permissions import Permission

P = Permission

# No authentication at all. Keep this list short and reviewed.
PUBLIC_ENDPOINTS: frozenset[str] = frozenset(
    {
        "auth.login",
        "auth.forgot_password",
        "auth.reset_password",
        "integrations.alertmanager_webhook",
        "integration_platform.inbound_webhook",
    }
)

# Authenticated self-service endpoints with no specific permission beyond a valid session.
SELF_SERVICE_ENDPOINTS: frozenset[str] = frozenset(
    {
        "auth.read_me",
        "auth.logout",
        "auth.change_password",
        "auth.mfa_setup",
        "auth.mfa_enable",
        "auth.mfa_disable",
        "auth.list_own_sessions",
        "auth.revoke_own_session",
    }
)

# Endpoints a user with a forced password change may still call.
PASSWORD_CHANGE_ALLOWED: frozenset[str] = frozenset(
    {"auth.read_me", "auth.change_password", "auth.logout"}
)

ROUTE_PERMISSIONS: dict[str, Permission | None] = {
    # auth (self-service -> None means "any authenticated user")
    "auth.login": None,
    "auth.forgot_password": None,
    "auth.reset_password": None,
    "auth.read_me": None,
    "auth.logout": None,
    "auth.change_password": None,
    "auth.mfa_setup": None,
    "auth.mfa_enable": None,
    "auth.mfa_disable": None,
    "auth.list_own_sessions": None,
    "auth.revoke_own_session": None,
    # alerts
    "alerts.list_alerts": P.ALERTS_READ,
    "alerts.get_alert": P.ALERTS_READ,
    "alerts.create_alert": P.ALERTS_WRITE,
    "alerts.acknowledge_alert": P.ALERTS_WRITE,
    "alerts.resolve_alert": P.ALERTS_WRITE,
    "alerts.create_incident_from_alert": P.ALERTS_WRITE,
    # dashboard / infrastructure
    "dashboard.get_dashboard_summary": P.DASHBOARD_READ,
    "infrastructure.get_infrastructure_overview": P.INFRASTRUCTURE_READ,
    # execution
    "execution.list_bindings": P.EXECUTION_READ,
    "execution.list_runs": P.EXECUTION_READ,
    "execution.incident_runs": P.EXECUTION_READ,
    "execution.get_run": P.EXECUTION_READ,
    "execution.run_logs": P.EXECUTION_READ,
    "execution.run_audit": P.EXECUTION_READ,
    "execution.create_binding": P.EXECUTION_ADMIN,
    "execution.update_binding": P.EXECUTION_ADMIN,
    "execution.create_run": P.EXECUTION_RUN,
    "execution.cancel_run": P.EXECUTION_OPERATE,
    "execution.rollback_run": P.EXECUTION_OPERATE,
    "execution.recover_run": P.EXECUTION_ADMIN,
    "execution.recover_all": P.EXECUTION_ADMIN,
    # incidents
    "incidents.list_incidents": P.INCIDENTS_READ,
    "incidents.get_incident": P.INCIDENTS_READ,
    "incidents.incident_investigations": P.INCIDENTS_READ,
    "incidents.incident_intelligence_view": P.INCIDENTS_READ,
    "incidents.create_incident": P.INCIDENTS_WRITE,
    "incidents.update_incident": P.INCIDENTS_WRITE,
    "incidents.change_incident_status": P.INCIDENTS_WRITE,
    "incidents.add_incident_note": P.INCIDENTS_WRITE,
    "incidents.correlate_incident": P.INCIDENTS_WRITE,
    "incidents.investigate_incident": P.INCIDENTS_INVESTIGATE,
    "incidents.retrieve_incident_knowledge": P.KNOWLEDGE_READ,
    # integrations
    "integrations.alertmanager_webhook": None,
    # intelligence
    "intelligence.detection_events": P.INTELLIGENCE_READ,
    "intelligence.alert_groups": P.INTELLIGENCE_READ,
    "intelligence.service_topology": P.INTELLIGENCE_READ,
    "intelligence.run_detection_now": P.INTELLIGENCE_RUN,
    # knowledge
    "knowledge.list_documents": P.KNOWLEDGE_READ,
    "knowledge.get_document": P.KNOWLEDGE_READ,
    "knowledge.search_knowledge": P.KNOWLEDGE_READ,
    "knowledge.feedback_summary": P.KNOWLEDGE_READ,
    "knowledge.list_gaps": P.KNOWLEDGE_READ,
    "knowledge.evaluation_status": P.KNOWLEDGE_READ,
    "knowledge.list_audit": P.KNOWLEDGE_READ,
    "knowledge.create_document_from_text": P.KNOWLEDGE_WRITE,
    "knowledge.upload_document": P.KNOWLEDGE_WRITE,
    "knowledge.update_document": P.KNOWLEDGE_WRITE,
    "knowledge.reingest_text_document": P.KNOWLEDGE_WRITE,
    "knowledge.reingest_file_document": P.KNOWLEDGE_WRITE,
    "knowledge.reprocess_document": P.KNOWLEDGE_WRITE,
    "knowledge.submit_feedback": P.KNOWLEDGE_WRITE,
    "knowledge.scan_gaps": P.KNOWLEDGE_WRITE,
    "knowledge.review_gap": P.KNOWLEDGE_WRITE,
    "knowledge.run_evaluation": P.KNOWLEDGE_WRITE,
    "knowledge.delete_document": P.KNOWLEDGE_DELETE,
    # monitoring
    "monitoring.get_monitoring_status": P.MONITORING_READ,
    "monitoring.get_monitoring_settings": P.MONITORING_READ,
    "monitoring.run_sweep_now": P.MONITORING_RUN,
    "monitoring.update_monitoring_settings": P.MONITORING_WRITE,
    # orchestration
    "orchestration.get_settings_endpoint": P.ORCHESTRATION_READ,
    "orchestration.list_runs": P.ORCHESTRATION_READ,
    "orchestration.get_run": P.ORCHESTRATION_READ,
    "orchestration.get_incident_workflow": P.ORCHESTRATION_READ,
    "orchestration.list_dead_letters": P.ORCHESTRATION_READ,
    "orchestration.overview": P.ORCHESTRATION_READ,
    "orchestration.metrics_endpoint": P.ORCHESTRATION_READ,
    "orchestration.health_endpoint": P.ORCHESTRATION_READ,
    "orchestration.update_settings_endpoint": P.ORCHESTRATION_ADMIN,
    "orchestration.start_incident_workflow": P.ORCHESTRATION_OPERATE,
    "orchestration.advance_run_endpoint": P.ORCHESTRATION_OPERATE,
    "orchestration.retry_run_endpoint": P.ORCHESTRATION_OPERATE,
    "orchestration.cancel_run_endpoint": P.ORCHESTRATION_OPERATE,
    "orchestration.tick_endpoint": P.ORCHESTRATION_ADMIN,
    # predictive
    "predictive.predictive_overview": P.PREDICTIVE_READ,
    "predictive.analyze": P.PREDICTIVE_RUN,
    "predictive.list_risks": P.PREDICTIVE_READ,
    "predictive.get_risk": P.PREDICTIVE_READ,
    "predictive.list_anomalies": P.PREDICTIVE_READ,
    "predictive.list_profiles": P.PREDICTIVE_READ,
    "predictive.target_forecast": P.PREDICTIVE_READ,
    "predictive.capacity": P.PREDICTIVE_READ,
    "predictive.topology_view": P.PREDICTIVE_READ,
    "predictive.list_models": P.PREDICTIVE_READ,
    "predictive.model_events": P.PREDICTIVE_READ,
    "predictive.register_candidate": P.PREDICTIVE_MODEL_MANAGE,
    "predictive.evaluate_model": P.PREDICTIVE_RUN,
    "predictive.promote_model": P.PREDICTIVE_MODEL_MANAGE,
    "predictive.rollback_model": P.PREDICTIVE_MODEL_MANAGE,
    "predictive.list_evaluations": P.PREDICTIVE_READ,
    "predictive.drift": P.PREDICTIVE_READ,
    "predictive.submit_feedback": P.PREDICTIVE_FEEDBACK,
    "predictive.feedback_overview": P.PREDICTIVE_READ,
    # remediation
    "remediation.list_actions": P.REMEDIATION_READ,
    "remediation.list_policies": P.REMEDIATION_READ,
    "remediation.list_incident_plans": P.REMEDIATION_READ,
    "remediation.list_plans": P.REMEDIATION_READ,
    "remediation.get_plan": P.REMEDIATION_READ,
    "remediation.plan_audit": P.REMEDIATION_READ,
    "remediation.global_audit": P.REMEDIATION_READ,
    "remediation.list_config_snapshots": P.REMEDIATION_READ,
    "remediation.list_config_changes": P.REMEDIATION_READ,
    "remediation.create_policy": P.REMEDIATION_POLICY_MANAGE,
    "remediation.update_policy": P.REMEDIATION_POLICY_MANAGE,
    "remediation.generate_plan": P.REMEDIATION_PLAN,
    "remediation.cancel_plan": P.REMEDIATION_PLAN,
    "remediation.create_config_snapshot": P.REMEDIATION_PLAN,
    "remediation.create_config_change": P.REMEDIATION_PLAN,
    "remediation.approve_plan": P.REMEDIATION_APPROVE,
    "remediation.reject_plan": P.REMEDIATION_APPROVE,
    "remediation.execute_plan": P.REMEDIATION_EXECUTE,
    # services
    "services.list_services": P.SERVICES_READ,
    "services.get_service": P.SERVICES_READ,
    "services.list_service_checks": P.SERVICES_READ,
    "services.list_service_dependencies": P.SERVICES_READ,
    "services.get_detection_config": P.SERVICES_READ,
    "services.create_service": P.SERVICES_WRITE,
    "services.update_service": P.SERVICES_WRITE,
    "services.add_service_dependency": P.SERVICES_WRITE,
    "services.remove_service_dependency": P.SERVICES_WRITE,
    "services.check_service_now": P.MONITORING_RUN,
    "services.put_detection_config": P.MONITORING_WRITE,
    "services.delete_service": P.SERVICES_DELETE,
    # telemetry
    "telemetry.telemetry_status": P.TELEMETRY_READ,
    "telemetry.telemetry_overview": P.TELEMETRY_READ,
    "telemetry.telemetry_settings": P.TELEMETRY_READ,
    "telemetry.list_targets": P.TELEMETRY_READ,
    "telemetry.get_target": P.TELEMETRY_READ,
    "telemetry.target_metrics": P.TELEMETRY_READ,
    "telemetry.collect_now": P.TELEMETRY_COLLECT,
    "telemetry.update_telemetry_settings": P.TELEMETRY_WRITE,
    "telemetry.create_target": P.TELEMETRY_WRITE,
    "telemetry.update_target": P.TELEMETRY_WRITE,
    "telemetry.delete_target": P.TELEMETRY_WRITE,
    # security and administration (Milestone 8)
    "security.security_overview": P.SECURITY_READ,
    "security.list_security_events": P.SECURITY_READ,
    "security.get_security_event": P.SECURITY_READ,
    "security.update_security_event": P.SECURITY_RESPOND,
    "security.list_audit_events": P.SECURITY_READ,
    "security.get_audit_event": P.SECURITY_READ,
    "security.verify_audit_chain": P.SECURITY_VERIFY,
    "security.export_audit_events": P.SECURITY_READ,
    "security.list_users": P.USERS_READ,
    "security.get_user": P.USERS_READ,
    "security.create_user": P.USERS_WRITE,
    "security.update_user": P.USERS_WRITE,
    "security.reset_user_password": P.USERS_WRITE,
    "security.unlock_user": P.USERS_WRITE,
    "security.list_roles": P.ROLES_READ,
    "security.list_permissions": P.ROLES_READ,
    "security.list_teams": P.USERS_READ,
    "security.create_team": P.TEAMS_MANAGE,
    "security.update_team": P.TEAMS_MANAGE,
    "security.delete_team": P.TEAMS_MANAGE,
    "security.add_team_member": P.TEAMS_MANAGE,
    "security.remove_team_member": P.TEAMS_MANAGE,
    "security.list_sessions": P.SESSIONS_READ,
    "security.revoke_session": P.SESSIONS_REVOKE,
    "security.revoke_user_sessions": P.SESSIONS_REVOKE,
    "security.get_organization": P.ORGANIZATION_MANAGE,
    "security.update_organization": P.ORGANIZATION_MANAGE,
    "security.access_review": P.SECURITY_READ,
    "security.list_org_members": P.USERS_READ,
    "security.set_org_member_role": P.ROLES_MANAGE,
    "integration_platform.catalog": P.INTEGRATIONS_READ,
    "integration_platform.overview": P.INTEGRATIONS_READ,
    "integration_platform.list_connections": P.INTEGRATIONS_READ,
    "integration_platform.create_connection": P.INTEGRATIONS_WRITE,
    "integration_platform.get_connection": P.INTEGRATIONS_READ,
    "integration_platform.update_connection": P.INTEGRATIONS_WRITE,
    "integration_platform.delete_connection": P.INTEGRATIONS_WRITE,
    "integration_platform.disconnect_connection": P.INTEGRATIONS_WRITE,
    "integration_platform.enable_connection": P.INTEGRATIONS_WRITE,
    "integration_platform.disable_connection": P.INTEGRATIONS_WRITE,
    "integration_platform.test_connection": P.INTEGRATIONS_WRITE,
    "integration_platform.check_health": P.INTEGRATIONS_WRITE,
    "integration_platform.health_history": P.INTEGRATIONS_READ,
    "integration_platform.sync_connection": P.INTEGRATIONS_WRITE,
    "integration_platform.sync_history": P.INTEGRATIONS_READ,
    "integration_platform.connection_audit": P.INTEGRATIONS_READ,
    "integration_platform.connection_errors": P.INTEGRATIONS_READ,
    "integration_platform.connection_resources": P.INTEGRATIONS_READ,
    "integration_platform.list_resources": P.INTEGRATIONS_READ,
    "integration_platform.list_audit": P.INTEGRATIONS_READ,
    "integration_platform.list_events": P.INTEGRATIONS_READ,
    "integration_platform.get_event": P.INTEGRATIONS_READ,
    "integration_platform.replay_event": P.INTEGRATIONS_OPERATE,
    "integration_platform.list_deliveries": P.INTEGRATIONS_READ,
    "integration_platform.retry_delivery": P.INTEGRATIONS_OPERATE,
    "integration_platform.send_notification": P.INTEGRATIONS_OPERATE,
    "integration_platform.create_ticket": P.INTEGRATIONS_OPERATE,
    "integration_platform.list_tickets": P.INTEGRATIONS_READ,
    "integration_platform.sync_ticket": P.INTEGRATIONS_OPERATE,
    "integration_platform.comment_ticket": P.INTEGRATIONS_OPERATE,
    "integration_platform.list_changes": P.INTEGRATIONS_READ,
    "integration_platform.incident_changes": P.INCIDENTS_READ,
    "integration_platform.link_change": P.INTEGRATIONS_OPERATE,
    "integration_platform.list_tools": P.INTEGRATIONS_READ,
    "integration_platform.update_tool_policy": P.INTEGRATIONS_TOOL_ADMIN,
    "integration_platform.call_tool": P.INTEGRATIONS_READ,
    "integration_platform.list_tool_calls": P.INTEGRATIONS_READ,
    "integration_platform.decide_tool_call": P.INTEGRATIONS_TOOL_ADMIN,
    # twin / simulation lab
    "twin.get_twin_overview": P.TWIN_READ,
    "twin.get_catalog": P.TWIN_READ,
    "twin.list_resources": P.TWIN_READ,
    "twin.create_resource": P.TWIN_WRITE,
    "twin.update_resource": P.TWIN_WRITE,
    "twin.delete_resource": P.TWIN_WRITE,
    "twin.sync_resources": P.TWIN_WRITE,
    "twin.list_dependencies": P.TWIN_READ,
    "twin.create_dependency": P.TWIN_WRITE,
    "twin.delete_dependency": P.TWIN_WRITE,
    "twin.get_topology": P.TWIN_READ,
    "twin.impact_analysis": P.TWIN_READ,
    "twin.topology_risks": P.TWIN_READ,
    "twin.list_scenarios": P.SIMULATION_READ,
    "twin.create_scenario": P.SIMULATION_RUN,
    "twin.delete_scenario": P.SIMULATION_RUN,
    "twin.run_simulation": P.SIMULATION_RUN,
    "twin.list_simulations": P.SIMULATION_READ,
    "twin.get_simulation": P.SIMULATION_READ,
    "twin.delete_simulation": P.SIMULATION_RUN,
    "twin.what_if": P.SIMULATION_RUN,
    "twin.compare_remediation": P.SIMULATION_RUN,
    "twin.run_evaluations": P.SIMULATION_EVALUATE,
    "twin.list_evaluations": P.SIMULATION_READ,
    "twin.get_capacity": P.TWIN_READ,
}


def route_key(endpoint) -> str:
    module = endpoint.__module__.rsplit(".", 1)[-1]
    return f"{module}.{endpoint.__name__}"


def policy_for(endpoint) -> tuple[bool, Permission | None] | None:
    """Return (public, permission) for an endpoint, or None when no policy exists."""
    key = route_key(endpoint)
    if key in PUBLIC_ENDPOINTS:
        return True, None
    if key in SELF_SERVICE_ENDPOINTS:
        return False, None
    if key in ROUTE_PERMISSIONS:
        return False, ROUTE_PERMISSIONS[key]
    return None
