"""Human-in-the-loop feedback: labelled outcomes that feed future evaluations.

Feedback never rewrites model parameters automatically. It is stored as labelled data
and updates the status of the subject prediction (confirmed / dismissed); any model
update must pass the evaluation gate and be promoted by an administrator.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestError, NotFoundError
from app.models.predictive import PredictiveFeedback, PredictiveRisk
from app.models.user import User

ALLOWED_LABELS: dict[str, set[str]] = {
    "risk": {"true_positive", "false_positive", "confirmed", "dismissed", "resolved"},
    "anomaly": {"true_positive", "false_positive", "correct", "incorrect"},
    "investigation": {"useful", "not_useful", "accurate", "inaccurate"},
    "root_cause": {"correct", "incorrect", "partially_correct"},
    "remediation": {"success", "failure", "partial"},
    "model": {"useful", "not_useful"},
}

POSITIVE_RISK_LABELS = {"true_positive", "confirmed"}
NEGATIVE_RISK_LABELS = {"false_positive", "dismissed"}


def submit_feedback(
    db: Session,
    *,
    actor: User,
    subject_type: str,
    label: str,
    subject_id: str = "",
    risk_id: uuid.UUID | None = None,
    model_name: str = "",
    note: str = "",
    details: dict | None = None,
) -> PredictiveFeedback:
    if subject_type not in ALLOWED_LABELS:
        raise BadRequestError(f"Unknown feedback subject type '{subject_type}'.")
    if label not in ALLOWED_LABELS[subject_type]:
        raise BadRequestError(
            f"Label '{label}' is not valid for subject '{subject_type}'.",
            details={"allowed": sorted(ALLOWED_LABELS[subject_type])},
        )
    risk = None
    if risk_id is not None:
        risk = db.get(PredictiveRisk, risk_id)
        if risk is None:
            raise NotFoundError("Prediction not found.")
        subject_type = "risk" if subject_type == "prediction" else subject_type
        if subject_type != "risk":
            raise BadRequestError("risk_id can only be used with subject_type 'risk'.")
        if label in POSITIVE_RISK_LABELS:
            risk.status = "confirmed"
            risk.resolved_at = datetime.now(UTC)
            risk.resolution_note = note[:500] or "Confirmed as true positive."
        elif label in NEGATIVE_RISK_LABELS:
            risk.status = "dismissed"
            risk.resolved_at = datetime.now(UTC)
            risk.resolution_note = note[:500] or "Dismissed as false positive."
        subject_id = str(risk.id)
        model_name = model_name or risk.model_version
    entry = PredictiveFeedback(
        subject_type=subject_type,
        subject_id=subject_id[:64],
        risk_id=risk.id if risk is not None else None,
        model_name=model_name[:80],
        label=label,
        note=note[:1000],
        actor_id=actor.id,
        actor_email=actor.email,
        details=details or {},
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


def feedback_summary(db: Session) -> dict:
    rows = db.execute(
        select(PredictiveFeedback.subject_type, PredictiveFeedback.label, func.count())
        .group_by(PredictiveFeedback.subject_type, PredictiveFeedback.label)
    ).all()
    grouped: dict[str, dict[str, int]] = {}
    total = 0
    for subject_type, label, count in rows:
        grouped.setdefault(subject_type, {})[label] = int(count)
        total += int(count)
    risk_labels = {
        "confirmed": sum(count for subject, counts in grouped.items() if subject == "risk" for label, count in counts.items() if label in POSITIVE_RISK_LABELS),
        "dismissed": sum(count for subject, counts in grouped.items() if subject == "risk" for label, count in counts.items() if label in NEGATIVE_RISK_LABELS),
    }
    return {"total": total, "by_subject": grouped, "risk_labels": risk_labels}
