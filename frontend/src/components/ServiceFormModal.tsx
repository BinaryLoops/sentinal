import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { servicesApi, telemetryApi } from '../api/endpoints';
import type {
  MonitoringSource,
  Service,
  ServiceEnvironment,
  ServicePayload,
  ServiceTier,
  SimulationProfile,
} from '../api/types';
import {
  SERVICE_ENVIRONMENTS,
  SERVICE_TIERS,
  SIMULATION_PROFILES,
  SIMULATION_PROFILE_HINTS,
  titleCase,
} from '../lib/format';
import {
  MONITORING_SOURCE_HINTS,
  MONITORING_SOURCE_LABELS,
  MONITORING_SOURCES,
} from '../lib/telemetry';
import { useResource } from '../hooks/useResource';
import { Button, checkboxClass, ErrorNotice, Field, Input, Modal, Select, Textarea } from './ui';

interface FormState {
  name: string;
  description: string;
  environment: ServiceEnvironment;
  tier: ServiceTier;
  owner: string;
  endpoint_url: string;
  monitoring_enabled: boolean;
  monitoring_source: MonitoringSource;
  telemetry_target_id: string;
  simulation_profile: SimulationProfile;
}

const EMPTY_FORM: FormState = {
  name: '',
  description: '',
  environment: 'production',
  tier: 'standard',
  owner: '',
  endpoint_url: '',
  monitoring_enabled: true,
  monitoring_source: 'none',
  telemetry_target_id: '',
  simulation_profile: 'stable',
};

function fromService(service: Service): FormState {
  return {
    name: service.name,
    description: service.description,
    environment: service.environment,
    tier: service.tier,
    owner: service.owner,
    endpoint_url: service.endpoint_url ?? '',
    monitoring_enabled: service.monitoring_enabled,
    monitoring_source: service.monitoring_source ?? 'simulated',
    telemetry_target_id: service.telemetry_target_id ?? '',
    simulation_profile: service.simulation_profile,
  };
}

export default function ServiceFormModal({
  open,
  service,
  onClose,
  onSaved,
}: {
  open: boolean;
  service: Service | null;
  onClose: () => void;
  onSaved: (service: Service) => void;
}) {
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const targets = useResource(() => telemetryApi.targets(), [open]);

  useEffect(() => {
    if (!open) return;
    setForm(service ? fromService(service) : EMPTY_FORM);
    setError(null);
    setBusy(false);
  }, [open, service]);

  const fieldErrors = error?.fieldErrors ?? {};

  const update = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((previous) => ({ ...previous, [key]: value }));

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const payload: ServicePayload = {
      name: form.name.trim(),
      description: form.description.trim(),
      environment: form.environment,
      tier: form.tier,
      owner: form.owner.trim(),
      endpoint_url: form.endpoint_url.trim() ? form.endpoint_url.trim() : null,
      monitoring_enabled: form.monitoring_enabled,
      monitoring_source: form.monitoring_source,
      telemetry_target_id:
        form.monitoring_source === 'prometheus' && form.telemetry_target_id ? form.telemetry_target_id : null,
      simulation_profile: form.simulation_profile,
    };
    setBusy(true);
    setError(null);
    try {
      const saved = service
        ? await servicesApi.update(service.id, payload)
        : await servicesApi.create(payload);
      onSaved(saved);
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={service ? `Edit ${service.name}` : 'Register service'}
      description="Choose where service health comes from: Prometheus telemetry, an HTTP probe or the legacy demo simulator."
      width="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" form="service-form" loading={busy}>
            {service ? 'Save changes' : 'Register service'}
          </Button>
        </>
      }
    >
      <form id="service-form" onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error && <ErrorNotice error={error} title="Could not save service" />}

        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" htmlFor="service-name" error={fieldErrors.name}>
            <Input
              id="service-name"
              value={form.name}
              onChange={(event) => update('name', event.target.value)}
              placeholder="payments-api"
              required
            />
          </Field>
          <Field label="Owner" htmlFor="service-owner" error={fieldErrors.owner}>
            <Input
              id="service-owner"
              value={form.owner}
              onChange={(event) => update('owner', event.target.value)}
              placeholder="platform-team"
              required
            />
          </Field>
        </div>

        <Field label="Description" htmlFor="service-description" error={fieldErrors.description}>
          <Textarea
            id="service-description"
            value={form.description}
            onChange={(event) => update('description', event.target.value)}
            placeholder="What the service does and who depends on it"
            required
          />
        </Field>

        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Environment" htmlFor="service-environment" error={fieldErrors.environment}>
            <Select
              id="service-environment"
              value={form.environment}
              onChange={(event) => update('environment', event.target.value as ServiceEnvironment)}
            >
              {SERVICE_ENVIRONMENTS.map((value) => (
                <option key={value} value={value}>
                  {titleCase(value)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Tier" htmlFor="service-tier" error={fieldErrors.tier}>
            <Select
              id="service-tier"
              value={form.tier}
              onChange={(event) => update('tier', event.target.value as ServiceTier)}
            >
              {SERVICE_TIERS.map((value) => (
                <option key={value} value={value}>
                  {titleCase(value)}
                </option>
              ))}
            </Select>
          </Field>
          <Field
            label="Monitoring source"
            htmlFor="service-source"
            hint={MONITORING_SOURCE_HINTS[form.monitoring_source]}
            error={fieldErrors.monitoring_source}
          >
            <Select
              id="service-source"
              value={form.monitoring_source}
              onChange={(event) => update('monitoring_source', event.target.value as MonitoringSource)}
            >
              {MONITORING_SOURCES.map((value) => (
                <option key={value} value={value}>
                  {MONITORING_SOURCE_LABELS[value]}
                </option>
              ))}
            </Select>
          </Field>
        </div>

        {form.monitoring_source === 'prometheus' && (
          <Field
            label="Infrastructure target"
            htmlFor="service-target"
            hint={
              targets.data && targets.data.items.length === 0
                ? 'No targets are registered yet. Register one under Infrastructure first.'
                : 'Service health mirrors this host or container target.'
            }
            error={fieldErrors.telemetry_target_id}
          >
            <Select
              id="service-target"
              value={form.telemetry_target_id}
              onChange={(event) => update('telemetry_target_id', event.target.value)}
              required
            >
              <option value="">Select a target…</option>
              {(targets.data?.items ?? []).map((target) => (
                <option key={target.id} value={target.id}>
                  {target.name} ({titleCase(target.kind)} · {target.job})
                </option>
              ))}
            </Select>
          </Field>
        )}

        {form.monitoring_source === 'simulated' && (
          <Field
            label="Simulation profile"
            htmlFor="service-profile"
            hint={SIMULATION_PROFILE_HINTS[form.simulation_profile]}
            error={fieldErrors.simulation_profile}
          >
            <Select
              id="service-profile"
              value={form.simulation_profile}
              onChange={(event) => update('simulation_profile', event.target.value as SimulationProfile)}
            >
              {SIMULATION_PROFILES.map((value) => (
                <option key={value} value={value}>
                  {titleCase(value)}
                </option>
              ))}
            </Select>
          </Field>
        )}

        {(form.monitoring_source === 'http_probe' || form.monitoring_source === 'simulated') && (
          <Field
            label={form.monitoring_source === 'http_probe' ? 'Endpoint URL' : 'Endpoint URL (optional)'}
            htmlFor="service-endpoint"
            hint={
              form.monitoring_source === 'http_probe'
                ? 'SENTINEL sends an HTTP request to this URL on each collection.'
                : 'Stored as metadata only; the simulator does not call this URL.'
            }
            error={fieldErrors.endpoint_url}
          >
            <Input
              id="service-endpoint"
              type="url"
              value={form.endpoint_url}
              onChange={(event) => update('endpoint_url', event.target.value)}
              placeholder="https://payments.internal/health"
              required={form.monitoring_source === 'http_probe'}
            />
          </Field>
        )}

        <label className="flex items-start gap-3 rounded-lg border border-ink-700 bg-ink-900/60 px-3 py-2.5 text-sm text-slate-200">
          <input
            type="checkbox"
            className={`${checkboxClass} mt-0.5`}
            checked={form.monitoring_enabled}
            onChange={(event) => update('monitoring_enabled', event.target.checked)}
          />
          <span>
            Monitoring enabled
            <span className="block text-[11px] text-slate-400">
              Include this service in monitoring sweeps and automatic alerting.
            </span>
          </span>
        </label>
      </form>
    </Modal>
  );
}
