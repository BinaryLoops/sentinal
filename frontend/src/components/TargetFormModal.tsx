import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { telemetryApi } from '../api/endpoints';
import type { InfraTarget, InfraTargetPayload, ServiceEnvironment, TargetKind } from '../api/types';
import { SERVICE_ENVIRONMENTS, titleCase } from '../lib/format';
import { TARGET_KINDS } from '../lib/telemetry';
import { Button, checkboxClass, ErrorNotice, Field, Input, Modal, Select, Textarea } from './ui';

interface FormState {
  name: string;
  kind: TargetKind;
  environment: ServiceEnvironment;
  description: string;
  owner: string;
  job: string;
  instance: string;
  container_name: string;
  enabled: boolean;
}

const EMPTY_FORM: FormState = {
  name: '',
  kind: 'host',
  environment: 'production',
  description: '',
  owner: '',
  job: 'node',
  instance: '',
  container_name: '',
  enabled: true,
};

function fromTarget(target: InfraTarget): FormState {
  return {
    name: target.name,
    kind: target.kind,
    environment: target.environment,
    description: target.description,
    owner: target.owner,
    job: target.job,
    instance: target.instance,
    container_name: target.container_name ?? '',
    enabled: target.enabled,
  };
}

export default function TargetFormModal({
  open,
  target,
  onClose,
  onSaved,
}: {
  open: boolean;
  target: InfraTarget | null;
  onClose: () => void;
  onSaved: (saved: InfraTarget, wasEditing: boolean) => void;
}) {
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setForm(target ? fromTarget(target) : EMPTY_FORM);
    setError(null);
    setBusy(false);
  }, [open, target]);

  const fieldErrors = error?.fieldErrors ?? {};
  const isContainer = form.kind === 'container';

  const update = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((previous) => ({ ...previous, [key]: value }));

  const handleClose = () => {
    if (busy) return;
    onClose();
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const payload: InfraTargetPayload = {
      name: form.name.trim(),
      kind: form.kind,
      environment: form.environment,
      description: form.description.trim(),
      owner: form.owner.trim(),
      job: form.job.trim(),
      instance: form.instance.trim(),
      container_name: isContainer ? form.container_name.trim() || null : null,
      enabled: form.enabled,
    };
    setBusy(true);
    setError(null);
    try {
      const saved = target
        ? await telemetryApi.updateTarget(target.id, payload)
        : await telemetryApi.createTarget(payload);
      onSaved(saved, Boolean(target));
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={handleClose}
      title={target ? `Edit ${target.name}` : 'Register infrastructure target'}
      description="Targets map Prometheus jobs and instances to hosts or containers SENTINEL collects metrics for."
      width="lg"
      footer={
        <>
          <Button variant="ghost" onClick={handleClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" form="target-form" loading={busy}>
            {target ? 'Save changes' : 'Register target'}
          </Button>
        </>
      }
    >
      <form id="target-form" onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error && <ErrorNotice error={error} title="Could not save target" />}

        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Name" htmlFor="target-name" error={fieldErrors.name}>
            <Input
              id="target-name"
              value={form.name}
              onChange={(event) => update('name', event.target.value)}
              placeholder="prod-node-01"
              required
            />
          </Field>
          <Field label="Owner" htmlFor="target-owner" error={fieldErrors.owner}>
            <Input
              id="target-owner"
              value={form.owner}
              onChange={(event) => update('owner', event.target.value)}
              placeholder="platform-team"
            />
          </Field>
        </div>

        <Field label="Description" htmlFor="target-description" error={fieldErrors.description}>
          <Textarea
            id="target-description"
            value={form.description}
            onChange={(event) => update('description', event.target.value)}
            placeholder="What this machine or container runs and who depends on it"
          />
        </Field>

        <div className="grid gap-4 sm:grid-cols-2">
          <Field
            label="Kind"
            htmlFor="target-kind"
            hint={target ? 'The kind of an existing target cannot be changed.' : 'Hosts use node_exporter; containers use cAdvisor.'}
            error={fieldErrors.kind}
          >
            <Select
              id="target-kind"
              value={form.kind}
              disabled={Boolean(target)}
              onChange={(event) => {
                const kind = event.target.value as TargetKind;
                setForm((previous) => ({
                  ...previous,
                  kind,
                  job: kind === 'container' && previous.job === 'node' ? 'cadvisor' : previous.job,
                }));
              }}
            >
              {TARGET_KINDS.map((value) => (
                <option key={value} value={value}>
                  {titleCase(value)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Environment" htmlFor="target-environment" error={fieldErrors.environment}>
            <Select
              id="target-environment"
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
        </div>

        <div className="grid gap-4 sm:grid-cols-2">
          <Field
            label="Prometheus job"
            htmlFor="target-job"
            hint={isContainer ? 'Job that scrapes cAdvisor, for example cadvisor.' : 'Job that scrapes node_exporter, for example node.'}
            error={fieldErrors.job}
          >
            <Input
              id="target-job"
              value={form.job}
              onChange={(event) => update('job', event.target.value)}
              placeholder={isContainer ? 'cadvisor' : 'node'}
              required
            />
          </Field>
          <Field
            label="Prometheus instance"
            htmlFor="target-instance"
            hint={
              isContainer
                ? 'Instance label of the cAdvisor scraped by that job, for example 10.0.0.12:8080.'
                : 'Instance label on the target, for example 10.0.0.12:9100.'
            }
            error={fieldErrors.instance}
          >
            <Input
              id="target-instance"
              value={form.instance}
              onChange={(event) => update('instance', event.target.value)}
              placeholder={isContainer ? '10.0.0.12:8080' : '10.0.0.12:9100'}
              required
            />
          </Field>
        </div>

        {isContainer && (
          <Field
            label="Container name"
            htmlFor="target-container"
            hint="Container name label reported by cAdvisor, for example payments-api."
            error={fieldErrors.container_name}
          >
            <Input
              id="target-container"
              value={form.container_name}
              onChange={(event) => update('container_name', event.target.value)}
              placeholder="payments-api"
              required
            />
          </Field>
        )}

        <label className="flex items-start gap-3 rounded-lg border border-ink-700 bg-ink-900/60 px-3 py-2.5 text-sm text-slate-200">
          <input
            type="checkbox"
            className={`${checkboxClass} mt-0.5`}
            checked={form.enabled}
            onChange={(event) => update('enabled', event.target.checked)}
          />
          <span>
            Collection enabled
            <span className="block text-[11px] text-slate-400">
              Include this target in telemetry collections and target health evaluation.
            </span>
          </span>
        </label>
      </form>
    </Modal>
  );
}
