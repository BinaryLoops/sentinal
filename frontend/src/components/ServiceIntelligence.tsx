import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { Plus, Trash2 } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { servicesApi } from '../api/endpoints';
import type { DetectionConfigUpdate } from '../api/types';
import { useResource } from '../hooks/useResource';
import { formatDateTime } from '../lib/format';
import {
  Badge,
  Button,
  ErrorNotice,
  Field,
  Input,
  LoadingState,
  Notice,
  Panel,
  Select,
  checkboxClass,
} from './ui';
import { StatusBadge } from './ui';

export function ServiceDependenciesPanel({ serviceId }: { serviceId: string }) {
  const dependencies = useResource(() => servicesApi.dependencies(serviceId), [serviceId]);
  const allServices = useResource(() => servicesApi.list(), [], { refreshMs: 60000 });
  const [dependsOn, setDependsOn] = useState('');
  const [description, setDescription] = useState('');
  const [adding, setAdding] = useState(false);
  const [removingId, setRemovingId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const existingIds = new Set((dependencies.data ?? []).map((dependency) => dependency.depends_on_service_id));
  const candidates = (allServices.data?.items ?? []).filter(
    (service) => service.id !== serviceId && !existingIds.has(service.id),
  );

  const handleAdd = async (event: FormEvent) => {
    event.preventDefault();
    if (!dependsOn) return;
    setAdding(true);
    setActionError(null);
    setMessage(null);
    try {
      const created = await servicesApi.addDependency(serviceId, {
        depends_on_service_id: dependsOn,
        description: description.trim(),
      });
      setMessage(`Added dependency on ${created.depends_on_name}.`);
      setDependsOn('');
      setDescription('');
      await dependencies.reload({ silent: true });
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setAdding(false);
    }
  };

  const handleRemove = async (dependencyId: string, name: string) => {
    setRemovingId(dependencyId);
    setActionError(null);
    setMessage(null);
    try {
      await servicesApi.removeDependency(serviceId, dependencyId);
      setMessage(`Removed dependency on ${name}.`);
      await dependencies.reload({ silent: true });
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setRemovingId(null);
    }
  };

  return (
    <Panel
      title="Dependencies"
      description="Services this service relies on. Dependencies power correlation and root cause ranking."
    >
      {dependencies.error && (
        <ErrorNotice
          error={dependencies.error}
          title="Could not load dependencies"
          onRetry={() => void dependencies.reload()}
        />
      )}
      {dependencies.loading && !dependencies.data && <LoadingState label="Loading dependencies…" />}
      {dependencies.data && dependencies.data.length === 0 && (
        <p className="text-xs text-slate-400">No dependencies recorded. Add the upstream services this one relies on.</p>
      )}
      {dependencies.data && dependencies.data.length > 0 && (
        <ul className="divide-y divide-ink-700/60 rounded-lg border border-ink-700/70 bg-ink-900/40">
          {dependencies.data.map((dependency) => (
            <li key={dependency.id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-xs">
              <Link
                to={`/services/${dependency.depends_on_service_id}`}
                className="font-medium text-accent-400 hover:text-accent-300"
              >
                {dependency.depends_on_name}
              </Link>
              <StatusBadge kind="service" status={dependency.depends_on_status} />
              {dependency.description && (
                <span className="min-w-0 flex-1 break-words text-slate-400">{dependency.description}</span>
              )}
              <span className="text-slate-500" title={formatDateTime(dependency.created_at)}>
                {dependency.created_at.slice(0, 10)}
              </span>
              <button
                type="button"
                onClick={() => void handleRemove(dependency.id, dependency.depends_on_name)}
                disabled={removingId === dependency.id}
                className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-rose-300 transition-colors hover:bg-rose-500/10 disabled:opacity-50"
                aria-label={`Remove dependency on ${dependency.depends_on_name}`}
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}

      <form onSubmit={(event) => void handleAdd(event)} className="mt-4 grid gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)_auto] sm:items-end">
        <Field label="Depends on" htmlFor="dependency-target">
          <Select
            id="dependency-target"
            value={dependsOn}
            onChange={(event) => setDependsOn(event.target.value)}
            disabled={candidates.length === 0}
          >
            <option value="">
              {candidates.length === 0 ? 'No other services available' : 'Select a service…'}
            </option>
            {candidates.map((service) => (
              <option key={service.id} value={service.id}>
                {service.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Description" htmlFor="dependency-description" hint="Optional, e.g. primary database">
          <Input
            id="dependency-description"
            value={description}
            maxLength={300}
            onChange={(event) => setDescription(event.target.value)}
            placeholder="Why does this service depend on it?"
          />
        </Field>
        <Button type="submit" variant="secondary" loading={adding} disabled={!dependsOn}>
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          Add
        </Button>
      </form>

      {message && (
        <div className="mt-3">
          <Notice tone="success">{message}</Notice>
        </div>
      )}
      {actionError && (
        <div className="mt-3">
          <ErrorNotice error={actionError} />
        </div>
      )}
    </Panel>
  );
}

interface ConfigForm {
  enabled: boolean;
  auto_correlate: boolean;
  cpu_threshold: string;
  memory_threshold: string;
  disk_threshold: string;
  anomaly_sigma: string;
  ewma_alpha: string;
  min_baseline_samples: string;
  rate_of_change_percent_per_minute: string;
  forecast_horizon_minutes: string;
  missing_telemetry_cycles: string;
  correlation_min_score: string;
}

const NUMERIC_FIELDS: Array<{
  key: keyof Omit<ConfigForm, 'enabled' | 'auto_correlate'>;
  label: string;
  hint: string;
  step: string;
}> = [
  { key: 'cpu_threshold', label: 'CPU threshold (%)', hint: 'Static threshold for CPU utilisation.', step: '1' },
  {
    key: 'memory_threshold',
    label: 'Memory threshold (%)',
    hint: 'Static threshold for memory utilisation.',
    step: '1',
  },
  { key: 'disk_threshold', label: 'Disk threshold (%)', hint: 'Static threshold for disk utilisation.', step: '1' },
  {
    key: 'anomaly_sigma',
    label: 'Anomaly sigma',
    hint: 'Robust Z-score above which an EWMA deviation is anomalous.',
    step: '0.1',
  },
  { key: 'ewma_alpha', label: 'EWMA alpha', hint: 'Smoothing factor between 0 and 1.', step: '0.01' },
  {
    key: 'min_baseline_samples',
    label: 'Minimum baseline samples',
    hint: 'Samples required before statistical detection starts.',
    step: '1',
  },
  {
    key: 'rate_of_change_percent_per_minute',
    label: 'Rate of change (%/min)',
    hint: 'Per-minute change that triggers a rate-of-change finding.',
    step: '1',
  },
  {
    key: 'forecast_horizon_minutes',
    label: 'Forecast horizon (min)',
    hint: 'How far ahead resource exhaustion is projected.',
    step: '1',
  },
  {
    key: 'missing_telemetry_cycles',
    label: 'Missing telemetry cycles',
    hint: 'Consecutive missed collections before missing-telemetry detection fires.',
    step: '1',
  },
  {
    key: 'correlation_min_score',
    label: 'Correlation min score',
    hint: 'Minimum correlation score needed to link alerts.',
    step: '0.05',
  },
];

function configFormFrom(effective: Record<string, unknown>): ConfigForm {
  const num = (key: string, fallback: string) => {
    const value = effective[key];
    return typeof value === 'number' ? String(value) : fallback;
  };
  return {
    enabled: effective.enabled !== false,
    auto_correlate: effective.auto_correlate !== false,
    cpu_threshold: num('cpu_threshold', '90'),
    memory_threshold: num('memory_threshold', '90'),
    disk_threshold: num('disk_threshold', '90'),
    anomaly_sigma: num('anomaly_sigma', '3.5'),
    ewma_alpha: num('ewma_alpha', '0.3'),
    min_baseline_samples: num('min_baseline_samples', '5'),
    rate_of_change_percent_per_minute: num('rate_of_change_percent_per_minute', '10'),
    forecast_horizon_minutes: num('forecast_horizon_minutes', '30'),
    missing_telemetry_cycles: num('missing_telemetry_cycles', '3'),
    correlation_min_score: num('correlation_min_score', '0.5'),
  };
}

export function ServiceDetectionConfigPanel({ serviceId }: { serviceId: string }) {
  const config = useResource(() => servicesApi.detectionConfig(serviceId), [serviceId]);
  const [form, setForm] = useState<ConfigForm | null>(null);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    if (config.data) setForm(configFormFrom(config.data.effective));
  }, [config.data]);

  const overridesCount = config.data ? Object.keys(config.data.overrides ?? {}).length : 0;

  const handleSave = async (event: FormEvent) => {
    event.preventDefault();
    if (!form) return;
    setFormError(null);
    setActionError(null);
    setMessage(null);
    const payload: DetectionConfigUpdate = {
      enabled: form.enabled,
      auto_correlate: form.auto_correlate,
    };
    for (const field of NUMERIC_FIELDS) {
      const raw = form[field.key].trim();
      const parsed = Number(raw);
      if (raw === '' || !Number.isFinite(parsed)) {
        setFormError(`${field.label} must be a number.`);
        return;
      }
      payload[field.key] = parsed;
    }
    if (payload.ewma_alpha !== undefined && (payload.ewma_alpha <= 0 || payload.ewma_alpha > 1)) {
      setFormError('EWMA alpha must be between 0 (exclusive) and 1.');
      return;
    }
    setSaving(true);
    try {
      await servicesApi.updateDetectionConfig(serviceId, payload);
      setMessage('Detection settings saved for this service.');
      await config.reload({ silent: true });
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Panel
      title="Detection settings"
      description="Per-service thresholds and statistical detection parameters. Defaults come from server configuration."
      actions={
        <Badge tone={overridesCount > 0 ? 'accent' : 'neutral'}>
          {overridesCount > 0 ? `${overridesCount} override${overridesCount === 1 ? '' : 's'}` : 'Using defaults'}
        </Badge>
      }
    >
      {config.error && (
        <ErrorNotice
          error={config.error}
          title="Could not load detection settings"
          onRetry={() => void config.reload()}
        />
      )}
      {config.loading && !config.data && <LoadingState label="Loading detection settings…" />}
      {form && (
        <form onSubmit={(event) => void handleSave(event)} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="flex items-start gap-2 rounded-lg border border-ink-700/70 bg-ink-900/40 px-3 py-2 text-xs">
              <input
                type="checkbox"
                className={checkboxClass}
                checked={form.enabled}
                onChange={(event) => setForm({ ...form, enabled: event.target.checked })}
              />
              <span>
                <span className="block font-medium text-slate-200">Detection enabled</span>
                <span className="text-[11px] text-slate-400">Run threshold and statistical checks for this service.</span>
              </span>
            </label>
            <label className="flex items-start gap-2 rounded-lg border border-ink-700/70 bg-ink-900/40 px-3 py-2 text-xs">
              <input
                type="checkbox"
                className={checkboxClass}
                checked={form.auto_correlate}
                onChange={(event) => setForm({ ...form, auto_correlate: event.target.checked })}
              />
              <span>
                <span className="block font-medium text-slate-200">Auto-correlate alerts</span>
                <span className="text-[11px] text-slate-400">Link related alerts into the same incident.</span>
              </span>
            </label>
          </div>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {NUMERIC_FIELDS.map((field) => (
              <Field key={field.key} label={field.label} htmlFor={`detection-${field.key}`} hint={field.hint}>
                <Input
                  id={`detection-${field.key}`}
                  type="number"
                  inputMode="decimal"
                  step={field.step}
                  value={form[field.key]}
                  onChange={(event) => setForm({ ...form, [field.key]: event.target.value })}
                />
              </Field>
            ))}
          </div>
          {formError && <p role="alert" className="text-xs text-rose-300">{formError}</p>}
          {message && <Notice tone="success">{message}</Notice>}
          {actionError && <ErrorNotice error={actionError} />}
          <div className="flex justify-end">
            <Button type="submit" variant="primary" loading={saving}>
              Save detection settings
            </Button>
          </div>
        </form>
      )}
    </Panel>
  );
}
