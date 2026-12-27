from app.models.enums import IncidentStatus

ALLOWED_TRANSITIONS: dict[IncidentStatus, set[IncidentStatus]] = {
    IncidentStatus.open: {
        IncidentStatus.investigating,
        IncidentStatus.identified,
        IncidentStatus.monitoring,
        IncidentStatus.resolved,
        IncidentStatus.closed,
    },
    IncidentStatus.investigating: {
        IncidentStatus.identified,
        IncidentStatus.monitoring,
        IncidentStatus.resolved,
        IncidentStatus.closed,
    },
    IncidentStatus.identified: {
        IncidentStatus.investigating,
        IncidentStatus.monitoring,
        IncidentStatus.resolved,
        IncidentStatus.closed,
    },
    IncidentStatus.monitoring: {
        IncidentStatus.investigating,
        IncidentStatus.identified,
        IncidentStatus.resolved,
        IncidentStatus.closed,
    },
    IncidentStatus.resolved: {IncidentStatus.closed, IncidentStatus.investigating},
    IncidentStatus.closed: {IncidentStatus.investigating},
}

TERMINAL_STATUSES = {IncidentStatus.resolved, IncidentStatus.closed}


def allowed_transitions(status: IncidentStatus) -> list[IncidentStatus]:
    allowed = ALLOWED_TRANSITIONS.get(status, set())
    return [candidate for candidate in IncidentStatus if candidate in allowed]
