import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Pencil, Play, Plus, Search, Trash2 } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { monitoringApi, servicesApi } from '../api/endpoints';
import type { Service, ServiceEnvironment, ServiceStatus } from '../api/types';
import ServiceFormModal from '../components/ServiceFormModal';
import {
  Badge,
  Button,
  EmptyState,
  ErrorNotice,
  Input,
  LoadingState,
  Modal,
  Notice,
  PageHeader,
  Panel,
  RefreshButton,
  Select,
  StatusBadge,
} from '../components/ui';
import { useResource } from '../hooks/useResource';
import {
  SERVICE_ENVIRONMENTS,
  SERVICE_STATUSES,
  formatRelative,
  formatResponseTime,
  pluralize,
  titleCase,
} from '../lib/format';
import { sweepSummary } from '../lib/sweep';
import { MONITORING_SOURCE_LABELS, MONITORING_SOURCE_TONES } from '../lib/telemetry';

export default function ServicesPage() {
  const navigate = useNavigate();
  const [searchInput, setSearchInput] = useState('');
  const [query, setQuery] = useState('');
  const [environment, setEnvironment] = useState<ServiceEnvironment | ''>('');
  const [status, setStatus] = useState<ServiceStatus | ''>('');
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<Service | null>(null);
  const [deleting, setDeleting] = useState<Service | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState<ApiError | null>(null);
  const [checkingId, setCheckingId] = useState<string | null>(null);
  const [sweepBusy, setSweepBusy] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(searchInput.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const services = useResource(
    () => servicesApi.list({ environment, status, q: query }),
    [environment, status, query],
    { refreshMs: 20000 },
  );
  const items = services.data?.items ?? [];
  const total = services.data?.total ?? items.length;
  const hasFilters = Boolean(query || environment || status);

  const handleSweep = async () => {
    setSweepBusy(true);
    setActionError(null);
    setBanner(null);
    try {
      const result = await monitoringApi.runSweep();
      setBanner(sweepSummary(result));
      await services.reload({ silent: true });
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setSweepBusy(false);
    }
  };

  const handleCheck = async (service: Service) => {
    setCheckingId(service.id);
    setActionError(null);
    setBanner(null);
    try {
      const result = await servicesApi.runCheck(service.id);
      setBanner(
        `${service.name}: ${titleCase(result.check.status)} (${formatResponseTime(
          result.check.response_time_ms,
        )})${result.status_changed ? ' — status changed' : ''}. ${result.check.message}`,
      );
      await services.reload({ silent: true });
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setCheckingId(null);
    }
  };

  const handleSaved = (saved: Service) => {
    const wasEditing = Boolean(editing);
    setFormOpen(false);
    setEditing(null);
    setBanner(wasEditing ? `Saved changes to ${saved.name}.` : `Registered ${saved.name}.`);
    void services.reload({ silent: true });
  };

  const handleDelete = async () => {
    if (!deleting) return;
    setDeleteBusy(true);
    setDeleteError(null);
    try {
      await servicesApi.remove(deleting.id);
      setBanner(`Removed ${deleting.name}.`);
      setDeleting(null);
      void services.reload({ silent: true });
    } catch (caught) {
      setDeleteError(toApiError(caught));
    } finally {
      setDeleteBusy(false);
    }
  };

  const openEdit = (service: Service) => {
    setEditing(service);
    setFormOpen(true);
  };

  const requestDelete = (service: Service) => {
    setDeleteError(null);
    setDeleting(service);
  };

  const openCreate = () => {
    setEditing(null);
    setFormOpen(true);
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="Service registry"
        description="Services under watch, their latest simulated health check and monitoring profile."
        actions={
          <>
            <Button size="sm" onClick={() => void handleSweep()} loading={sweepBusy}>
              <Play className="h-3 w-3" aria-hidden="true" />
              Run simulated sweep
            </Button>
            <Button size="sm" variant="primary" onClick={openCreate}>
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              Register service
            </Button>
          </>
        }
      />

      {banner && (
        <Notice tone="success">
          {banner}
        </Notice>
      )}
      {actionError && <ErrorNotice error={actionError} />}
      {services.error && (
        <ErrorNotice
          error={services.error}
          title="Could not load services"
          onRetry={() => void services.reload()}
        />
      )}

      <Panel bodyClassName="p-3 sm:p-4">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[minmax(0,1fr)_180px_180px_auto]">
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400"
              aria-hidden="true"
            />
            <Input
              type="search"
              aria-label="Search services"
              value={searchInput}
              onChange={(event) => setSearchInput(event.target.value)}
              placeholder="Search name, description or owner"
              className="pl-9"
            />
          </div>
          <Select
            aria-label="Filter by environment"
            value={environment}
            onChange={(event) => setEnvironment(event.target.value as ServiceEnvironment | '')}
          >
            <option value="">All environments</option>
            {SERVICE_ENVIRONMENTS.map((value) => (
              <option key={value} value={value}>
                {titleCase(value)}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Filter by status"
            value={status}
            onChange={(event) => setStatus(event.target.value as ServiceStatus | '')}
          >
            <option value="">All statuses</option>
            {SERVICE_STATUSES.map((value) => (
              <option key={value} value={value}>
                {titleCase(value)}
              </option>
            ))}
          </Select>
          <div className="flex items-center gap-2">
            <RefreshButton
              onClick={() => void services.reload({ silent: true })}
              busy={services.refreshing}
            />
            {hasFilters && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setSearchInput('');
                  setQuery('');
                  setEnvironment('');
                  setStatus('');
                }}
              >
                Clear
              </Button>
            )}
          </div>
        </div>
      </Panel>

      <div className="flex items-center justify-between gap-2 px-1">
        <p className="text-xs text-slate-400">
          Showing {items.length} of {pluralize(total, 'service')}
        </p>
      </div>

      {services.loading && !services.data ? (
        <LoadingState label="Loading services…" />
      ) : items.length === 0 ? (
        <EmptyState
          title={hasFilters ? 'No services match these filters' : 'No services registered yet'}
          description={
            hasFilters
              ? 'Try a different search term, environment or status.'
              : 'Register your first service to start health monitoring, alerting and incident tracking.'
          }
          action={
            hasFilters ? (
              <Button
                size="sm"
                onClick={() => {
                  setSearchInput('');
                  setQuery('');
                  setEnvironment('');
                  setStatus('');
                }}
              >
                Clear filters
              </Button>
            ) : (
              <Button size="sm" variant="primary" onClick={openCreate}>
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                Register service
              </Button>
            )
          }
        />
      ) : (
        <ul className="space-y-2.5">
          {items.map((service) => (
            <li
              key={service.id}
              className="rounded-xl border border-ink-700/70 bg-ink-900/40 p-3 transition-colors hover:border-ink-600 sm:p-4"
            >
              <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => navigate(`/services/${service.id}`)}
                      className="truncate text-left text-sm font-semibold text-slate-50 hover:text-accent-400"
                    >
                      {service.name}
                    </button>
                    <StatusBadge kind="service" status={service.status} />
                    <Badge tone="neutral">{titleCase(service.environment)}</Badge>
                    <Badge tone="accent">{titleCase(service.tier)}</Badge>
                    <Badge tone={MONITORING_SOURCE_TONES[service.monitoring_source]}>
                      {MONITORING_SOURCE_LABELS[service.monitoring_source]}
                    </Badge>
                    {!service.monitoring_enabled && <Badge tone="neutral">Paused</Badge>}
                  </div>
                  <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-slate-400">
                    {service.description}
                  </p>
                  <p className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-400">
                    <span>Owner: {service.owner}</span>
                    {service.monitoring_source === 'prometheus' && service.telemetry_target_id && (
                      <span>
                        Target:{' '}
                        <Link
                          to={`/infrastructure/targets/${service.telemetry_target_id}`}
                          className="font-medium text-accent-400 hover:text-accent-300"
                        >
                          {service.telemetry_target_name ?? 'View target'}
                        </Link>
                      </span>
                    )}
                    {service.monitoring_source === 'simulated' && (
                      <span>Profile: {titleCase(service.simulation_profile)}</span>
                    )}
                    <span>Checked {formatRelative(service.last_checked_at)}</span>
                    <span>Response {formatResponseTime(service.last_response_time_ms)}</span>
                  </p>
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                  <Button size="sm" onClick={() => navigate(`/services/${service.id}`)}>
                    Details
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    loading={checkingId === service.id}
                    onClick={() => void handleCheck(service)}
                    aria-label={`Run check for ${service.name}`}
                  >
                    <Play className="h-3 w-3" aria-hidden="true" />
                    Check
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => openEdit(service)}
                    aria-label={`Edit ${service.name}`}
                  >
                    <Pencil className="h-3 w-3" aria-hidden="true" />
                    Edit
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => requestDelete(service)}
                    aria-label={`Delete ${service.name}`}
                    className="text-rose-300 hover:bg-rose-500/10 hover:text-rose-200"
                  >
                    <Trash2 className="h-3 w-3" aria-hidden="true" />
                    Delete
                  </Button>
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}

      <ServiceFormModal
        open={formOpen}
        service={editing}
        onClose={() => {
          setFormOpen(false);
          setEditing(null);
        }}
        onSaved={handleSaved}
      />

      <Modal
        open={Boolean(deleting)}
        title={deleting ? `Delete ${deleting.name}?` : 'Delete service'}
        description="This permanently removes the service from the registry."
        width="sm"
        onClose={() => !deleteBusy && setDeleting(null)}
        footer={
          <>
            <Button variant="ghost" onClick={() => setDeleting(null)} disabled={deleteBusy}>
              Cancel
            </Button>
            <Button variant="danger" onClick={() => void handleDelete()} loading={deleteBusy}>
              Delete service
            </Button>
          </>
        }
      >
        <div className="space-y-3 text-sm text-slate-300">
          <p>
            Alerts and incidents that already reference this service are kept for history with their service
            link cleared. The service's check history is deleted.
          </p>
          {deleteError && <ErrorNotice error={deleteError} title="Could not delete service" />}
        </div>
      </Modal>
    </div>
  );
}
