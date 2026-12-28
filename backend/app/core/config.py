from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "dev-only-secret-change-me-before-deploying"


class Settings(BaseSettings):
    """Application configuration, read from environment variables or backend/.env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "SENTINEL"
    app_version: str = "0.1.0"
    app_env: str = "development"
    api_v1_prefix: str = "/api/v1"

    database_url: str = "postgresql+psycopg://sentinel:sentinel@localhost:5432/sentinel"

    jwt_secret: str = DEV_JWT_SECRET
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 480

    cors_origins: str = (
        "http://localhost:3000,http://127.0.0.1:3000,"
        "http://localhost:5173,http://127.0.0.1:5173"
    )

    # Legacy demo simulator: off by default, only runs when explicitly enabled.
    simulator_run_background: bool = True
    simulator_default_enabled: bool = False
    simulator_default_interval_seconds: int = 15
    simulator_min_interval_seconds: int = 5
    simulator_max_interval_seconds: int = 3600
    auto_create_incident_for_critical: bool = True

    # Real telemetry: Prometheus for infrastructure metrics, HTTP probes for service health.
    prometheus_url: str = ""
    prometheus_timeout_seconds: float = 5.0
    telemetry_run_background: bool = True
    telemetry_default_enabled: bool = True
    telemetry_default_interval_seconds: int = 15
    telemetry_min_interval_seconds: int = 10
    telemetry_max_interval_seconds: int = 3600
    telemetry_retention_days: int = 7
    telemetry_cpu_degraded_percent: float = 85.0
    telemetry_memory_degraded_percent: float = 90.0
    telemetry_disk_degraded_percent: float = 90.0
    telemetry_container_cpu_degraded_percent: float = 90.0
    service_probe_timeout_seconds: float = 5.0
    service_probe_slow_ms: int = 1500
    alertmanager_webhook_token: str = ""

    # Milestone 3: detection, correlation and investigation.
    detection_enabled: bool = True
    detection_lookback_minutes: int = 120
    detection_ewma_alpha: float = 0.3
    detection_anomaly_sigma: float = 3.0
    detection_min_baseline_samples: int = 8
    detection_rate_of_change_pct_per_min: float = 25.0
    detection_forecast_horizon_minutes: int = 30
    detection_missing_telemetry_cycles: int = 3
    detection_cpu_threshold: float = 80.0
    detection_memory_threshold: float = 85.0
    detection_disk_threshold: float = 85.0
    correlation_window_minutes: int = 30
    correlation_min_score: float = 0.5
    ai_provider: str = "none"
    ai_api_key: str | None = None
    ai_base_url: str | None = None
    ai_model: str | None = None
    ai_timeout_seconds: float = 20.0
    ai_max_evidence: int = 40

    # Milestone 4: knowledge intelligence and retrieval.
    knowledge_enabled: bool = True
    knowledge_max_upload_bytes: int = 10 * 1024 * 1024
    knowledge_max_pdf_pages: int = 200
    knowledge_chunk_size: int = 900
    knowledge_chunk_overlap: int = 120
    knowledge_embedding_provider: str = "local-hash"
    knowledge_embedding_dimension: int = 384
    knowledge_default_top_k: int = 6
    knowledge_max_top_k: int = 25
    knowledge_min_score: float = 0.15
    knowledge_weight_lexical: float = 0.45
    knowledge_weight_semantic: float = 0.25
    knowledge_weight_keyword: float = 0.30
    knowledge_stale_days: int = 180
    knowledge_max_query_chars: int = 1000

    # Milestone 7: autonomous operations orchestrator background worker.
    orchestration_scheduler_enabled: bool = True
    orchestration_scheduler_interval_seconds: int = 5
    integration_worker_enabled: bool = True
    integration_worker_interval_seconds: int = 30

    # Milestone 14: SRE intelligence, SLO evaluation and burn-rate alerting worker.
    sre_scheduler_enabled: bool = True
    sre_scheduler_interval_seconds: int = 30

    # Milestone 15: Incident Command Center escalation timeout worker.
    command_scheduler_enabled: bool = True
    command_scheduler_interval_seconds: int = 30

    # Milestone 8: enterprise security, governance and compliance.
    access_token_expire_minutes: int = 60
    auth_max_failed_attempts: int = 5
    auth_lockout_minutes: int = 15
    auth_rate_limit_attempts: int = 10
    auth_rate_limit_window_seconds: int = 300
    api_rate_limit_requests: int = 600
    api_rate_limit_window_seconds: int = 60
    rate_limit_enabled: bool = True
    security_headers_enabled: bool = True
    trust_proxy_headers: bool = False
    password_min_length: int = 12
    password_reset_expire_minutes: int = 30
    mfa_issuer: str = "SENTINEL"
    mfa_window_seconds: int = 30
    expose_password_reset_tokens: bool = False
    field_encryption_key: str = ""
    audit_hmac_key: str = ""
    security_audit_enabled: bool = True
    security_event_window_minutes: int = 10
    security_denied_event_threshold: int = 5

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def max_request_body_bytes(self) -> int:
        return self.knowledge_max_upload_bytes + 1024 * 1024

    @property
    def reset_token_visible(self) -> bool:
        return self.expose_password_reset_tokens and self.app_env != "production"

    @property
    def prometheus_configured(self) -> bool:
        return bool(self.prometheus_url.strip())

    @property
    def is_test(self) -> bool:
        return self.app_env == "test"

    @model_validator(mode="after")
    def reject_weak_secrets_in_production(self) -> "Settings":
        if self.app_env != "production":
            return self
        if self.jwt_secret == DEV_JWT_SECRET or len(self.jwt_secret) < 32:
            raise ValueError(
                "JWT_SECRET must be set to a strong unique value of at least 32 characters when APP_ENV=production"
            )
        if self.alertmanager_webhook_token and len(self.alertmanager_webhook_token) < 24:
            raise ValueError("ALERTMANAGER_WEBHOOK_TOKEN must be at least 24 characters when APP_ENV=production")
        if self.field_encryption_key and len(self.field_encryption_key) < 32:
            raise ValueError("FIELD_ENCRYPTION_KEY must be at least 32 characters when set")
        if self.audit_hmac_key and len(self.audit_hmac_key) < 32:
            raise ValueError("AUDIT_HMAC_KEY must be at least 32 characters when set")
        if "*" in self.cors_origin_list:
            raise ValueError("CORS_ORIGINS must list explicit origins; '*' is not allowed when APP_ENV=production")
        if self.rate_limit_enabled is False:
            raise ValueError("RATE_LIMIT_ENABLED cannot be disabled when APP_ENV=production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
