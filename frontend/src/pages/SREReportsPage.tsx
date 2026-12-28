import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { FileBarChart, Play, RefreshCw } from 'lucide-react';

import { servicesApi, sreApi } from '../api/endpoints';
import type { ReliabilityReport, ReportPayload } from '../api/types';
import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { formatDateTime, titleCase } from '../lib/format';
import {
  Button,
  EmptyState,
  ErrorNotice,
  Field,
  Input,
  LoadingState,
  Notice,
  PageHeader,
  Panel,
  RefreshButton,
  Select,
} from '../components/ui';

const REPORT_TYPES = [
  'weekly',
  'monthly',
  'budget_consumption',
  'service_comparison',
  'incident_impact',
  'reliability_trend',
] as const;

interface ServiceOption {
  id: string;
  name: string;
}

function daysAgoIso(days: number): string {
  return new Date(Date.now() - days * 86400_000).toISOString();
}

function toLocalInput(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}T${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}

function fromLocalInput(value: string, fallback: string): string {
  if (!value) return fallback;
  const d = new Date(`${value}:00Z`);
  return Number.isNaN(d.getTime()) ? fallback : d.toISOString();
}

export default function SREReportsPage() {
  const [reports, setReports] = useState<ReliabilityReport[]>([]);
  const [services, setServices] = useState<ServiceOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);
  const [formError, setFormError] = useState<ApiError | null>(null);
  const [detailError, setDetailError] = useState<ApiError | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [selected, setSelected] = useState<ReliabilityReport | null>(null);
  const [form, setForm] = useState<ReportPayload>({
    report_type: 'weekly',
    period_start: daysAgoIso(7),
    period_end: new Date().toISOString(),
    service_id: null,
  });

  const load = useCallback(async () => {
    setError(null);
    try {
      const [page, servicePage] = await Promise.all([
        sreApi.reports({ limit: 50 }),
        servicesApi.list({}),
      ]);
      setReports(page.items);
      setServices(servicePage.items.map((svc) => ({ id: svc.id, name: svc.name })));
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const generate = useCallback(async () => {
    setGenerating(true);
    setFormError(null);
    setMessage(null);
    try {
      const payload: ReportPayload = {
        ...form,
        service_id: form.service_id || null,
      };
      const report = await sreApi.createReport(payload);
      setMessage(`Generated "${report.title}".`);
      setSelected(report);
      await load();
    } catch (err) {
      setFormError(toApiError(err));
    } finally {
      setGenerating(false);
    }
  }, [form, load]);

  const openReport = useCallback(
    async (id: string) => {
      setMessage(null);
      setDetailError(null);
      try {
        setSelected(await sreApi.getReport(id));
      } catch (err) {
        setDetailError(toApiError(err));
      }
    },
    [],
  );

  return (
    <div className="space-y-5">
      <PageHeader
        title="Reliability reports"
        description="Deterministic weekly, monthly and budget-consumption reports generated from stored evaluations."
        actions={<RefreshButton onClick={() => void load()} busy={loading} />}
      />

      {message && <Notice tone="success">{message}</Notice>}
      <ErrorNotice error={formError} title="Report generation failed" onRetry={formError ? () => void generate() : undefined} />
      <ErrorNotice error={detailError} title="Loading the report failed" onRetry={detailError ? () => void openReport(selected?.id ?? '') : undefined} />

      <Panel title="Generate a report" description="Periods are evaluated in UTC against stored snapshots.">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <Field label="Type" htmlFor="report-type">
            <Select
              id="report-type"
              value={form.report_type}
              onChange={(e) => setForm({ ...form, report_type: e.target.value as ReportPayload['report_type'] })}
            >
              {REPORT_TYPES.map((type) => (
                <option key={type} value={type}>
                  {titleCase(type)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Period start (UTC)" htmlFor="period-start">
            <Input
              id="period-start"
              type="datetime-local"
              value={toLocalInput(form.period_start)}
              onChange={(e) => setForm({ ...form, period_start: fromLocalInput(e.target.value, form.period_start) })}
            />
          </Field>
          <Field label="Period end (UTC)" htmlFor="period-end">
            <Input
              id="period-end"
              type="datetime-local"
              value={toLocalInput(form.period_end)}
              onChange={(e) => setForm({ ...form, period_end: fromLocalInput(e.target.value, form.period_end) })}
            />
          </Field>
          <Field label="Service (optional)" htmlFor="service-id">
            <Select
              id="service-id"
              value={form.service_id ?? ''}
              onChange={(e) => setForm({ ...form, service_id: e.target.value || null })}
            >
              <option value="">All services</option>
              {services.map((svc) => (
                <option key={svc.id} value={svc.id}>
                  {svc.name}
                </option>
              ))}
            </Select>
          </Field>
          <div className="flex items-end">
            <Button variant="primary" className="w-full" loading={generating} onClick={() => void generate()}>
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              Generate
            </Button>
          </div>
        </div>
      </Panel>

      {loading ? (
        <LoadingState label="Loading reports…" />
      ) : error ? (
        <ErrorNotice error={error} onRetry={() => void load()} />
      ) : reports.length === 0 ? (
        <EmptyState
          title="No reports yet"
          description="Generate the first reliability report for a period with evaluated SLOs."
          action={<RefreshCw className="h-4 w-4 text-slate-500" aria-hidden="true" />}
        />
      ) : (
        <div className="grid gap-5 lg:grid-cols-2">
          <Panel title={`Reports (${reports.length})`}>
            <ul className="divide-y divide-ink-700/60">
              {reports.map((report) => (
                <li key={report.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5 first:pt-0 last:pb-0">
                  <div className="min-w-0">
                    <button
                      type="button"
                      className="flex items-center gap-2 text-left text-sm text-sky-300 hover:text-sky-200"
                      onClick={() => void openReport(report.id)}
                    >
                      <FileBarChart className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span className="truncate">{report.title}</span>
                    </button>
                    <p className="text-[11px] text-slate-400">
                      {titleCase(report.report_type)} · {formatDateTime(report.period_start)} →{' '}
                      {formatDateTime(report.period_end)}
                    </p>
                  </div>
                  <span className="text-[11px] text-slate-500">{formatDateTime(report.generated_at)}</span>
                </li>
              ))}
            </ul>
          </Panel>

          <Panel title="Report detail" description={selected ? selected.title : 'Select a report to view its contents.'}>
            {!selected ? (
              <EmptyState title="Nothing selected" description="Pick a report on the left to inspect its summary." />
            ) : (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs text-slate-300">
                    {formatDateTime(selected.period_start)} → {formatDateTime(selected.period_end)}
                  </span>
                </div>
                <pre
                  tabIndex={0}
                  aria-label="Report content"
                  className="max-h-96 overflow-auto rounded-lg border border-ink-700/70 bg-ink-900/60 p-3 text-[11px] leading-relaxed text-slate-200"
                >
                  {JSON.stringify({ summary: selected.summary, content: selected.content }, null, 2)}
                </pre>
                <Link to="/sre" className="text-xs text-sky-300 hover:text-sky-200">
                  Back to SRE overview
                </Link>
              </div>
            )}
          </Panel>
        </div>
      )}
    </div>
  );
}
