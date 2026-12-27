from app.core.config import get_settings
from app.models.monitoring import MonitoringSetting
from app.repositories.base import BaseRepository


class MonitoringRepository(BaseRepository[MonitoringSetting]):
    model = MonitoringSetting

    def get_settings(self) -> MonitoringSetting:
        setting = self.db.get(MonitoringSetting, 1)
        if setting is None:
            cfg = get_settings()
            setting = MonitoringSetting(
                id=1,
                enabled=cfg.simulator_default_enabled,
                interval_seconds=cfg.simulator_default_interval_seconds,
            )
            self.db.add(setting)
            self.db.flush()
        return setting
