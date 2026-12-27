import random
import threading
import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import BadRequestError
from app.models.enums import ServiceStatus, SimulationProfile
from app.models.monitoring import MonitoringSetting, ServiceCheck
from app.models.service import Service
from app.repositories.monitoring import MonitoringRepository
from app.repositories.services import ServiceRepository
from app.schemas.monitoring import (
    MonitoringSettingsUpdate,
    MonitoringStatus,
    ServiceCheckResult,
    SweepResult,
)
from app.schemas.service import ServiceCheckRead
from app.services.alert_engine import AlertEngine, AlertOutcome, SimulatedCheck

_SWEEP_LOCK = threading.Lock()

PROFILE_WEIGHTS: dict[SimulationProfile, list[tuple[ServiceStatus, float]]] = {
    SimulationProfile.stable: [
        (ServiceStatus.healthy, 0.97),
        (ServiceStatus.degraded, 0.03),
    ],
    SimulationProfile.degraded: [
        (ServiceStatus.healthy, 0.20),
        (ServiceStatus.degraded, 0.70),
        (ServiceStatus.down, 0.10),
    ],
    SimulationProfile.flapping: [
        (ServiceStatus.healthy, 0.45),
        (ServiceStatus.degraded, 0.30),
        (ServiceStatus.down, 0.25),
    ],
    SimulationProfile.outage: [
        (ServiceStatus.down, 0.92),
        (ServiceStatus.degraded, 0.08),
    ],
    SimulationProfile.random: [
        (ServiceStatus.healthy, 0.55),
        (ServiceStatus.degraded, 0.25),
        (ServiceStatus.down, 0.20),
    ],
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def simulate_health_check(service: Service, rng: random.Random | None = None) -> SimulatedCheck:
    """Produce a synthetic check outcome. Never contacts endpoint_url or real infrastructure."""
    rng = rng or random.Random()
    weights = PROFILE_WEIGHTS.get(service.simulation_profile, PROFILE_WEIGHTS[SimulationProfile.stable])
    status = rng.choices([s for s, _ in weights], weights=[w for _, w in weights], k=1)[0]
    if status == ServiceStatus.healthy:
        response_time_ms = rng.randint(25, 180)
        message = f"Simulated check: healthy response in {response_time_ms} ms"
    elif status == ServiceStatus.degraded:
        response_time_ms = rng.randint(350, 1200)
        message = f"Simulated check: elevated latency ({response_time_ms} ms)"
    else:
        response_time_ms = 5000
        message = "Simulated check: connection timeout after 5000 ms"
    return SimulatedCheck(status=status, response_time_ms=response_time_ms, message=message)


class MonitoringService:
    def __init__(self, db: Session, rng: random.Random | None = None):
        self.db = db
        self.rng = rng or random.Random()
        self.monitoring = MonitoringRepository(db)
        self.services = ServiceRepository(db)

    # ---- settings --------------------------------------------------------------

    def get_settings(self) -> MonitoringSetting:
        return self.monitoring.get_settings()

    def update_settings(self, data: MonitoringSettingsUpdate) -> MonitoringSetting:
        cfg = get_settings()
        if data.interval_seconds is not None and not (
            cfg.simulator_min_interval_seconds <= data.interval_seconds <= cfg.simulator_max_interval_seconds
        ):
            raise BadRequestError(
                f"interval_seconds must be between {cfg.simulator_min_interval_seconds} and "
                f"{cfg.simulator_max_interval_seconds}"
            )
        setting = self.monitoring.get_settings()
        if data.enabled is not None:
            setting.enabled = data.enabled
        if data.interval_seconds is not None:
            setting.interval_seconds = data.interval_seconds
        self.db.commit()
        self.db.refresh(setting)
        return setting

    def get_status(
        self,
        loop_running: bool,
        *,
        primary_source: str | None = None,
        telemetry=None,
    ) -> MonitoringStatus:
        setting = self.monitoring.get_settings()
        self.db.commit()
        source = primary_source or ("demo_simulator" if setting.enabled else "none")
        return MonitoringStatus(
            simulated=source != "prometheus" and setting.enabled,
            source=source,
            simulator_enabled=setting.enabled,
            interval_seconds=setting.interval_seconds,
            background_loop_running=loop_running,
            last_sweep_at=setting.last_sweep_at,
            last_sweep_summary=setting.last_sweep_summary,
            telemetry=telemetry,
        )

    # ---- checks ----------------------------------------------------------------

    def run_sweep(self, *, force: bool = False) -> SweepResult:
        with _SWEEP_LOCK:
            setting = self.monitoring.get_settings()
            if not setting.enabled and not force:
                self.db.commit()
                return SweepResult(
                    executed_at=utcnow(),
                    skipped=True,
                    reason="The demo simulator is disabled in monitoring settings.",
                )
            result = SweepResult(executed_at=utcnow())
            for service in self.services.list_monitored_simulated():
                _, previous, outcome = self._run_check(service)
                result.services_checked += 1
                if previous != service.status:
                    result.status_changes += 1
                result.alerts_created += outcome.alerts_created
                result.alerts_resolved += outcome.alerts_resolved
                result.incidents_created += outcome.incidents_created
            setting.last_sweep_at = result.executed_at
            setting.last_sweep_summary = result.model_dump(mode="json")
            self.db.commit()
            return result

    def check_service(self, service: Service) -> ServiceCheckResult:
        if service.monitoring_source != "simulated":
            raise BadRequestError(
                "Only services on the 'simulated' monitoring source can be checked in this milestone"
            )
        with _SWEEP_LOCK:
            check, previous, outcome = self._run_check(service)
            self.db.commit()
            self.db.refresh(check)
            return ServiceCheckResult(
                check=ServiceCheckRead.model_validate(check),
                status_changed=previous != service.status,
                alerts_created=outcome.alerts_created,
                alerts_resolved=outcome.alerts_resolved,
                incidents_created=outcome.incidents_created,
            )

    def _run_check(self, service: Service) -> tuple[ServiceCheck, ServiceStatus, AlertOutcome]:
        previous = service.status
        simulated = simulate_health_check(service, self.rng)
        now = utcnow()
        check = ServiceCheck(
            service_id=service.id,
            status=simulated.status,
            response_time_ms=simulated.response_time_ms,
            message=simulated.message,
            source="simulated",
            checked_at=now,
        )
        self.db.add(check)
        service.status = simulated.status
        service.last_checked_at = now
        service.last_response_time_ms = simulated.response_time_ms
        service.last_status_message = simulated.message
        self.db.flush()
        outcome = AlertEngine(self.db).evaluate(service, simulated)
        return check, previous, outcome
