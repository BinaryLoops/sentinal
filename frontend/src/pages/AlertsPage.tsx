import { useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { BellPlus, CheckCheck, CircleCheck, Siren } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { alertsApi, servicesApi } from '../api/endpoints';
import type { AlertItem, AlertSeverity, AlertSource, AlertStatus } from '../api/types';
import {
  Badge,
  Button,
  EmptyState,
  ErrorNotice,
  Field,
  Input,
  LoadingState,
  Modal,
  Notice,
  PageHeader,
  Panel,
  RefreshButton,
  Select,
  SeverityBadge,
  StatusBadge,
  Textarea,
} from '../components/ui';
import { useResource } from '../hooks/useResource';
import {
  ALERT_SEVERITIES,
  ALERT_STATUSES,
  formatDateTime,
  formatRelative,
  pluralize,
  titleCase,
} from '../lib/format';
import { ALERT_SOURCES, alertSourceLabel, alertSourceTone } from '../lib/telemetry';

function CreateAlertModal({
  open,
  onClose,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  onCreated: (alert: AlertItem) => void;
}) {
  const services = useResource(() => servicesApi.list(), [open]);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [severity, setSeverity] = useState<AlertSeverity>('medium');
  const [serviceId, setServiceId] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const reset = () => {
    setTitle('');
    setDescription('');
    setSeverity('medium');
    setServiceId('');
    setError(null);
  };

  const handleClose = () => {
    if (busy) return;
    reset();
    onClose();
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const created = await alertsApi.create({
        title: title.trim(),
        description: description.trim(),
        severity,
        service_id: serviceId || null,
      });
      reset();
      onCreated(created);
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusy(false);
    }
  };

  const fieldErrors = error?.fieldErrors ?? {};
  const serviceOptions = services.data?.items ?? [];

  return (
    <Modal
      open={open}
      title="Create alert"
      description="Raise a manual alert. You can attach it to a registered service or leave it general."
      onClose={handleClose}
      footer={
        <>
          <Button variant="ghost" onClick={handleClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" form="create-alert-form" loading={busy}>
            Create alert
          </Button>
        </>
      }
    >
      <form id="create-alert-form" onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error && <ErrorNotice error={error} title="Could not create alert" />}
        <Field label="Title" htmlFor="alert-title" error={fieldErrors.title}>
          <Input
            id="alert-title"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="Elevated error rate on checkout"
            required
          />
        </Field>
        <Field label="Description" htmlFor="alert-description" error={fieldErrors.description}>
          <Textarea
            id="alert-description"
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            placeholder="What was observed and where"
            required
          />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Severity" htmlFor="alert-severity" error={fieldErrors.severity}>
            <Select
              id="alert-severity"
              value={severity}
              onChange={(event) => setSeverity(event.target.value as AlertSeverity)}
            >
              {ALERT_SEVERITIES.map((value) => (
                <option key={value} value={value}>
                  {titleCase(value)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Service" htmlFor="alert-service" error={fieldErrors.service_id}>
            <Select
              id="alert-service"
              value={serviceId}
              onChange={(event) => setServiceId(event.target.value)}
            >
              <option value="">No specific service</option>
              {serviceOptions.map((service) => (
                <option key={service.id} value={service.id}>
                  {service.name} ({titleCase(service.environment)})
                </option>
              ))}
            </Select>
          </Field>
        </div>
      </form>
    </Modal>
  );
}

function ResolveAlertModal({
  alert,
  onClose,
  onResolved,
}: {
  alert: AlertItem | null;
  onClose: () => void;
  onResolved: (alert: AlertItem) => void;
}) {
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const handleClose = () => {
    if (busy) return;
    setNote('');
    setError(null);
    onClose();
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!alert) return;
    setBusy(true);
    setError(null);
    try {
      const resolved = await alertsApi.resolve(alert.id, note.trim());
      setNote('');
      onResolved(resolved);
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={Boolean(alert)}
      title={alert ? `Resolve “${alert.title}”` : 'Resolve alert'}
      description="Resolving records who closed the alert and why. If it is linked to an incident, a note is added to that incident's history."
      onClose={handleClose}
      footer={
        <>
          <Button variant="ghost" onClick={handleClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" form="resolve-alert-form" loading={busy}>
            Resolve alert
          </Button>
        </>
      }
    >
      <form id="resolve-alert-form" onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error && <ErrorNotice error={error} title="Could not resolve alert" />}
        <Field
          label="Resolution note (optional)"
          htmlFor="alert-note"
          hint="For example: rolled back release 4.2, error rate returned to baseline."
        >
          <Textarea
            id="alert-note"
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder="What resolved the issue"
          />
        </Field>
      </form>
    </Modal>
  );
}

export default function AlertsPage() {
  const navigate = useNavigate();
  const [statusFilter, setStatusFilter] = useState<AlertStatus | ''>('');
  const [severityFilter, setSeverityFilter] = useState<AlertSeverity | ''>('');
  const [sourceFilter, setSourceFilter] = useState<AlertSource | ''>('');
  const [createOpen, setCreateOpen] = useState(false);
  const [resolveTarget, setResolveTarget] = useState<AlertItem | null>(null);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);

  const alerts = useResource(
    () =>
      alertsApi.list({ status: statusFilter, severity: severityFilter, source: sourceFilter }),
    [statusFilter, severityFilter, sourceFilter],
    { refreshMs: 15000 },
  );
  const items = alerts.data?.items ?? [];
  const total = alerts.data?.total ?? items.length;
  const hasFilters = Boolean(statusFilter || severityFilter || sourceFilter);

  const handleAcknowledge = async (alert: AlertItem) => {
    setActiveId(alert.id);
    setActionError(null);
    setBanner(null);
    try {
      await alertsApi.acknowledge(alert.id);
      setBanner(`Acknowledged “${alert.title}”.`);
      await alerts.reload({ silent: true });
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setActiveId(null);
    }
  };

  const handleCreateIncident = async (alert: AlertItem) => {
    setActiveId(alert.id);
    setActionError(null);
    setBanner(null);
    try {
      const incident = await alertsApi.createIncident(alert.id);
      navigate(`/incidents/${incident.id}`);
    } catch (caught) {
      setActionError(toApiError(caught));
      setActiveId(null);
    }
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="Alerts"
        description="Alerts raised from Prometheus telemetry, Alertmanager, the legacy demo simulator or created manually."
        actions={
          <Button variant="primary" onClick={() => setCreateOpen(true)}>
            <BellPlus className="h-4 w-4" aria-hidden="true" />
            Create alert
          </Button>
        }
      />

      {banner && <Notice tone="success">{banner}</Notice>}
      {actionError && <ErrorNotice error={actionError} />}
      {alerts.error && (
        <ErrorNotice error={alerts.error} title="Could not load alerts" onRetry={() => void alerts.reload()} />
      )}

      <Panel bodyClassName="p-3 sm:p-4">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[160px_160px_180px_1fr_auto]">
          <Select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(event) => setStatusFilter(event.target.value as AlertStatus | '')}
          >
            <option value="">All statuses</option>
            {ALERT_STATUSES.map((value) => (
              <option key={value} value={value}>
                {titleCase(value)}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Filter by severity"
            value={severityFilter}
            onChange={(event) => setSeverityFilter(event.target.value as AlertSeverity | '')}
          >
            <option value="">All severities</option>
            {ALERT_SEVERITIES.map((value) => (
              <option key={value} value={value}>
                {titleCase(value)}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Filter by source"
            value={sourceFilter}
            onChange={(event) => setSourceFilter(event.target.value as AlertSource | '')}
          >
            <option value="">All sources</option>
            {ALERT_SOURCES.map((value) => (
              <option key={value} value={value}>
                {alertSourceLabel(value)}
              </option>
            ))}
          </Select>
          <div className="hidden lg:block" aria-hidden="true" />
          <div className="flex items-center gap-2">
            <RefreshButton onClick={() => void alerts.reload({ silent: true })} busy={alerts.refreshing} />
            {hasFilters && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setStatusFilter('');
                  setSeverityFilter('');
                  setSourceFilter('');
                }}
              >
                Clear
              </Button>
            )}
          </div>
        </div>
      </Panel>

      <p className="px-1 text-xs text-slate-400">
        Showing {items.length} of {pluralize(total, 'alert')}
      </p>

      {alerts.loading && !alerts.data ? (
        <LoadingState label="Loading alerts…" />
      ) : items.length === 0 ? (
        <EmptyState
          title={hasFilters ? 'No alerts match these filters' : 'No alerts recorded yet'}
          description={
            hasFilters
              ? 'Try another status, severity or source, or clear the filters.'
              : 'When a monitored service or target becomes degraded or down, an alert lands here. You can also raise one manually.'
          }
          action={
            hasFilters ? (
              <Button
                size="sm"
                onClick={() => {
                  setStatusFilter('');
                  setSeverityFilter('');
                  setSourceFilter('');
                }}
              >
                Clear filters
              </Button>
            ) : (
              <Button size="sm" variant="primary" onClick={() => setCreateOpen(true)}>
                <BellPlus className="h-3.5 w-3.5" aria-hidden="true" />
                Create alert
              </Button>
            )
          }
        />
      ) : (
        <ul className="space-y-2.5">
          {items.map((alert) => {
            const busy = activeId === alert.id;
            const isActive = alert.status !== 'resolved';
            return (
              <li key={alert.id} className="rounded-xl border border-ink-700/70 bg-ink-900/40 p-3 sm:p-4">
                <div className="flex flex-col gap-3 xl:flex-row xl:items-start xl:justify-between">
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <SeverityBadge severity={alert.severity} />
                      <StatusBadge kind="alert" status={alert.status} />
                      <span className="text-sm font-semibold text-slate-50">{alert.title}</span>
                    </div>
                    <p className="text-xs leading-relaxed text-slate-400">{alert.description}</p>
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-400">
                      <span>Service: {alert.service_name ?? 'None'}</span>
                      <Badge tone={alertSourceTone(alert.source)}>{alertSourceLabel(alert.source)}</Badge>
                      {alert.target_id && (
                        <Link
                          to={`/infrastructure/targets/${alert.target_id}`}
                          className="font-medium text-accent-400 hover:text-accent-300"
                        >
                          Target: {alert.target_name ?? 'View target'}
                        </Link>
                      )}
                      <span title={formatDateTime(alert.first_seen_at)}>
                        First seen {formatRelative(alert.first_seen_at)}
                      </span>
                      <span title={formatDateTime(alert.last_seen_at)}>
                        Last seen {formatRelative(alert.last_seen_at)}
                      </span>
                      {alert.incident_id && alert.incident_reference && (
                        <Link
                          to={`/incidents/${alert.incident_id}`}
                          className="font-medium text-accent-400 hover:text-accent-300"
                        >
                          Incident {alert.incident_reference}
                        </Link>
                      )}
                    </div>
                    {alert.resolution_note && (
                      <p className="rounded-lg bg-ink-900/70 px-3 py-1.5 text-[11px] text-slate-400">
                        Resolution note: <span className="text-slate-200">{alert.resolution_note}</span>
                      </p>
                    )}
                  </div>
                  {isActive && (
                    <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                      {alert.status === 'open' && (
                        <Button
                          size="sm"
                          loading={busy}
                          onClick={() => void handleAcknowledge(alert)}
                        >
                          <CheckCheck className="h-3.5 w-3.5" aria-hidden="true" />
                          Acknowledge
                        </Button>
                      )}
                      <Button
                        size="sm"
                        onClick={() => {
                          setResolveTarget(alert);
                          setActionError(null);
                        }}
                      >
                        <CircleCheck className="h-3.5 w-3.5" aria-hidden="true" />
                        Resolve
                      </Button>
                      {!alert.incident_id && (
                        <Button
                          size="sm"
                          variant="primary"
                          loading={busy}
                          onClick={() => void handleCreateIncident(alert)}
                        >
                          <Siren className="h-3.5 w-3.5" aria-hidden="true" />
                          Create incident
                        </Button>
                      )}
                    </div>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <CreateAlertModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={(alert) => {
          setCreateOpen(false);
          setBanner(`Created alert “${alert.title}”.`);
          void alerts.reload({ silent: true });
        }}
      />

      <ResolveAlertModal
        alert={resolveTarget}
        onClose={() => setResolveTarget(null)}
        onResolved={(alert) => {
          setResolveTarget(null);
          setBanner(`Resolved “${alert.title}”.`);
          void alerts.reload({ silent: true });
        }}
      />
    </div>
  );
}
