import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Plus, Search } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { incidentsApi, servicesApi } from '../api/endpoints';
import type { AlertSeverity, Incident, IncidentStatus } from '../api/types';
import { useAuth } from '../auth/AuthContext';
import {
  Badge,
  Button,
  checkboxClass,
  EmptyState,
  ErrorNotice,
  Field,
  Input,
  LoadingState,
  Modal,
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
  INCIDENT_STATUSES,
  formatRelative,
  pluralize,
  titleCase,
} from '../lib/format';

function CreateIncidentModal({
  open,
  onClose,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  onCreated: (incident: Incident) => void;
}) {
  const { user } = useAuth();
  const services = useResource(() => servicesApi.list(), [open]);
  const [title, setTitle] = useState('');
  const [summary, setSummary] = useState('');
  const [severity, setSeverity] = useState<AlertSeverity>('high');
  const [serviceId, setServiceId] = useState('');
  const [assignToMe, setAssignToMe] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const reset = () => {
    setTitle('');
    setSummary('');
    setSeverity('high');
    setServiceId('');
    setAssignToMe(true);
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
      const created = await incidentsApi.create({
        title: title.trim(),
        summary: summary.trim(),
        severity,
        service_id: serviceId || null,
        assigned_to: assignToMe && user ? user.id : null,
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
      title="New incident"
      description="Open an incident manually. You can change status and add investigation notes on the incident page."
      onClose={handleClose}
      footer={
        <>
          <Button variant="ghost" onClick={handleClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" form="create-incident-form" loading={busy}>
            Create incident
          </Button>
        </>
      }
    >
      <form id="create-incident-form" onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error && <ErrorNotice error={error} title="Could not create incident" />}
        <Field label="Title" htmlFor="incident-title" error={fieldErrors.title}>
          <Input
            id="incident-title"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="Checkout API returning 5xx errors"
            required
          />
        </Field>
        <Field label="Summary" htmlFor="incident-summary" error={fieldErrors.summary}>
          <Textarea
            id="incident-summary"
            value={summary}
            onChange={(event) => setSummary(event.target.value)}
            placeholder="What is happening, since when, and who is affected"
          />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Severity" htmlFor="incident-severity" error={fieldErrors.severity}>
            <Select
              id="incident-severity"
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
          <Field label="Service" htmlFor="incident-service" error={fieldErrors.service_id}>
            <Select
              id="incident-service"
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
        <label className="flex items-center gap-3 rounded-lg border border-ink-700 bg-ink-900/60 px-3 py-2.5 text-sm text-slate-200">
          <input
            type="checkbox"
            className={checkboxClass}
            checked={assignToMe}
            onChange={(event) => setAssignToMe(event.target.checked)}
          />
          Assign to me{user ? ` (${user.full_name})` : ''}
        </label>
      </form>
    </Modal>
  );
}

export default function IncidentsPage() {
  const navigate = useNavigate();
  const [searchInput, setSearchInput] = useState('');
  const [query, setQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<IncidentStatus | ''>('');
  const [severityFilter, setSeverityFilter] = useState<AlertSeverity | ''>('');
  const [openOnly, setOpenOnly] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(searchInput.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const incidents = useResource(
    () =>
      incidentsApi.list({
        status: statusFilter,
        severity: severityFilter,
        q: query,
        open_only: openOnly || undefined,
      }),
    [statusFilter, severityFilter, query, openOnly],
    { refreshMs: 20000 },
  );
  const items = incidents.data?.items ?? [];
  const total = incidents.data?.total ?? items.length;
  const hasFilters = Boolean(query || statusFilter || severityFilter || openOnly);

  const clearFilters = () => {
    setSearchInput('');
    setQuery('');
    setStatusFilter('');
    setSeverityFilter('');
    setOpenOnly(false);
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="Incidents"
        description="Track outages and degradations from first report through resolution and closure."
        actions={
          <Button variant="primary" onClick={() => setCreateOpen(true)}>
            <Plus className="h-4 w-4" aria-hidden="true" />
            New incident
          </Button>
        }
      />

      {incidents.error && (
        <ErrorNotice
          error={incidents.error}
          title="Could not load incidents"
          onRetry={() => void incidents.reload()}
        />
      )}

      <Panel bodyClassName="p-3 sm:p-4">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[minmax(0,1fr)_170px_170px_auto]">
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400"
              aria-hidden="true"
            />
            <Input
              type="search"
              aria-label="Search incidents"
              value={searchInput}
              onChange={(event) => setSearchInput(event.target.value)}
              placeholder="Search reference, title or summary"
              className="pl-9"
            />
          </div>
          <Select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(event) => setStatusFilter(event.target.value as IncidentStatus | '')}
          >
            <option value="">All statuses</option>
            {INCIDENT_STATUSES.map((value) => (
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
          <div className="flex flex-wrap items-center gap-2">
            <label className="inline-flex items-center gap-2 rounded-lg border border-ink-700 bg-ink-900/60 px-3 py-2 text-xs text-slate-300">
              <input
                type="checkbox"
                className={checkboxClass}
                checked={openOnly}
                onChange={(event) => setOpenOnly(event.target.checked)}
              />
              Active only
            </label>
            <RefreshButton
              onClick={() => void incidents.reload({ silent: true })}
              busy={incidents.refreshing}
            />
            {hasFilters && (
              <Button size="sm" variant="ghost" onClick={clearFilters}>
                Clear
              </Button>
            )}
          </div>
        </div>
      </Panel>

      <p className="px-1 text-xs text-slate-400">
        Showing {items.length} of {pluralize(total, 'incident')}
      </p>

      {incidents.loading && !incidents.data ? (
        <LoadingState label="Loading incidents…" />
      ) : items.length === 0 ? (
        <EmptyState
          title={hasFilters ? 'No incidents match these filters' : 'No incidents recorded yet'}
          description={
            hasFilters
              ? 'Try another search term, status or severity, or clear the filters.'
              : 'Incidents opened automatically from sustained outages or created manually appear here.'
          }
          action={
            hasFilters ? (
              <Button size="sm" onClick={clearFilters}>
                Clear filters
              </Button>
            ) : (
              <Button size="sm" variant="primary" onClick={() => setCreateOpen(true)}>
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                New incident
              </Button>
            )
          }
        />
      ) : (
        <ul className="space-y-2.5">
          {items.map((incident) => (
            <li key={incident.id}>
              <Link
                to={`/incidents/${incident.id}`}
                className="block rounded-xl border border-ink-700/70 bg-ink-900/40 p-3 transition-colors hover:border-ink-600 hover:bg-ink-800/40 sm:p-4"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-[11px] text-accent-400">{incident.reference}</span>
                  <SeverityBadge severity={incident.severity} />
                  <StatusBadge kind="incident" status={incident.status} />
                  {incident.investigation_status !== 'not_started' && (
                    <Badge tone="accent">Investigation {titleCase(incident.investigation_status)}</Badge>
                  )}
                </div>
                <p className="mt-1.5 text-sm font-semibold text-slate-50">{incident.title}</p>
                <p className="mt-0.5 line-clamp-2 text-xs leading-relaxed text-slate-400">
                  {incident.summary || 'No summary provided.'}
                </p>
                <p className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-400">
                  <span>Service: {incident.service_name ?? 'None'}</span>
                  <span>Assigned to: {incident.assigned_to_name ?? 'Unassigned'}</span>
                  <span>Updated {formatRelative(incident.updated_at)}</span>
                </p>
              </Link>
            </li>
          ))}
        </ul>
      )}

      <CreateIncidentModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={(incident) => {
          setCreateOpen(false);
          navigate(`/incidents/${incident.id}`);
        }}
      />

    </div>
  );
}
