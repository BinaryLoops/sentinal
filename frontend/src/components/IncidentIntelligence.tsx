import { useState } from 'react';
import { ArrowRight, BrainCircuit, RefreshCw, Sparkles } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { incidentsApi, intelligenceApi } from '../api/endpoints';
import type {
  CorrelationFactor,
  EvidenceItem,
  IncidentIntelligence,
  Investigation,
  RootCauseCandidate,
} from '../api/types';
import { useResource } from '../hooks/useResource';
import { cx, formatDateTime, formatRelative, pluralize, titleCase } from '../lib/format';
import { Badge, Button, ErrorNotice, LoadingState, Notice, Panel } from './ui';
import type { Tone } from './ui';

function confidenceTone(value: number | null | undefined): Tone {
  if (value === null || value === undefined) return 'neutral';
  if (value >= 0.8) return 'success';
  if (value >= 0.5) return 'warning';
  return 'neutral';
}

function percent(value: number | null | undefined): string {
  if (value === null || value === undefined) return 'n/a';
  const clamped = Math.min(1, Math.max(0, value));
  return `${Math.round(clamped * 100)}%`;
}

function ConfidenceMeter({ value, label }: { value: number | null | undefined; label: string }) {
  const clamped = value === null || value === undefined ? 0 : Math.min(1, Math.max(0, value));
  const width = `${Math.round(clamped * 100)}%`;
  const barTone =
    value === null || value === undefined
      ? 'bg-slate-500'
      : value >= 0.8
        ? 'bg-emerald-400'
        : value >= 0.5
          ? 'bg-amber-400'
          : 'bg-sky-400';
  return (
    <div className="min-w-0">
      <div className="flex items-center justify-between gap-2 text-[11px] text-slate-400">
        <span>{label}</span>
        <span className="font-semibold text-slate-200">{percent(value)}</span>
      </div>
      <div
        className="mt-1 h-1.5 overflow-hidden rounded-full bg-ink-800"
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(clamped * 100)}
      >
        <div className={cx('h-full rounded-full', barTone)} style={{ width }} />
      </div>
    </div>
  );
}

function formatDetailValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'number') return Number.isInteger(value) ? String(value) : value.toFixed(3);
  if (typeof value === 'string' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function EvidenceCard({ item, referenced }: { item: EvidenceItem; referenced?: boolean }) {
  const detailEntries = Object.entries(item.details ?? {}).filter(
    ([, value]) => value !== null && value !== undefined && value !== '',
  );
  return (
    <li
      className={cx(
        'rounded-lg border px-3 py-2.5 text-xs',
        referenced ? 'border-cyan-400/40 bg-cyan-500/5' : 'border-ink-700/70 bg-ink-900/40',
      )}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-[11px] text-accent-400">{item.id}</span>
        <Badge tone="info">{titleCase(item.type)}</Badge>
        <Badge tone="neutral">{item.source}</Badge>
        {item.observed_at && (
          <span className="text-slate-400" title={formatDateTime(item.observed_at)}>
            {formatRelative(item.observed_at)}
          </span>
        )}
        {item.value !== null && (
          <span className="ml-auto font-mono text-[11px] text-slate-200">
            value {formatDetailValue(item.value)}
          </span>
        )}
      </div>
      <p className="mt-1.5 leading-relaxed text-slate-200">{item.summary}</p>
      {detailEntries.length > 0 && (
        <details className="mt-1.5">
          <summary className="cursor-pointer text-[11px] font-medium text-slate-400 hover:text-slate-200">
            Structured details ({detailEntries.length})
          </summary>
          <dl className="mt-2 grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-2">
            {detailEntries.map(([key, value]) => (
              <div key={key} className="min-w-0">
                <dt className="inline text-[11px] text-slate-400">{key}: </dt>
                <dd className="inline break-words font-mono text-[11px] text-slate-200">
                  {formatDetailValue(value)}
                </dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </li>
  );
}

function FactorRow({ factor }: { factor: CorrelationFactor }) {
  return (
    <li className="rounded-lg bg-ink-900/50 px-3 py-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-slate-200">{titleCase(factor.name.replace(/_/g, ' '))}</span>
        <span className="text-slate-400">
          score {factor.score.toFixed(2)} × weight {factor.weight.toFixed(2)} ={' '}
          <span className="text-slate-200">{factor.contribution.toFixed(2)}</span>
        </span>
      </div>
      {factor.detail && <p className="mt-1 leading-relaxed text-slate-400">{factor.detail}</p>}
    </li>
  );
}

function RootCauseCard({ candidate, rank }: { candidate: RootCauseCandidate; rank: number }) {
  return (
    <li className="rounded-xl border border-ink-700/70 bg-ink-900/40 p-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={rank === 1 ? 'accent' : 'neutral'}>#{rank}</Badge>
            <Badge tone="info">{titleCase(candidate.category.replace(/_/g, ' '))}</Badge>
          </div>
          <h3 className="mt-2 text-sm font-semibold leading-snug text-slate-100">{candidate.hypothesis}</h3>
        </div>
        <div className="w-full sm:w-40">
          <ConfidenceMeter value={candidate.confidence} label="Confidence" />
        </div>
      </div>
      {candidate.rationale && (
        <p className="mt-2 whitespace-pre-line text-xs leading-relaxed text-slate-300">{candidate.rationale}</p>
      )}
      <dl className="mt-3 grid gap-3 text-xs sm:grid-cols-2">
        <div>
          <dt className="text-[11px] font-semibold uppercase tracking-wider text-emerald-300">
            Supporting evidence ({candidate.supporting_evidence.length})
          </dt>
          {candidate.supporting_evidence.length === 0 ? (
            <dd className="mt-1 text-slate-400">None cited.</dd>
          ) : (
            <dd className="mt-1">
              <ul className="space-y-1.5">
                {candidate.supporting_evidence.map((item) => (
                  <li key={item.id} className="leading-relaxed text-slate-300">
                    <span className="font-mono text-[11px] text-accent-400">{item.id}</span> · {item.summary}
                  </li>
                ))}
              </ul>
            </dd>
          )}
        </div>
        <div>
          <dt className="text-[11px] font-semibold uppercase tracking-wider text-rose-300">
            Contradicting evidence ({candidate.contradicting_evidence.length})
          </dt>
          {candidate.contradicting_evidence.length === 0 ? (
            <dd className="mt-1 text-slate-400">None cited.</dd>
          ) : (
            <dd className="mt-1">
              <ul className="space-y-1.5">
                {candidate.contradicting_evidence.map((item) => (
                  <li key={item.id} className="leading-relaxed text-slate-300">
                    <span className="font-mono text-[11px] text-accent-400">{item.id}</span> · {item.summary}
                  </li>
                ))}
              </ul>
            </dd>
          )}
        </div>
      </dl>
      {(candidate.affected_components.length > 0 || candidate.missing_information.length > 0) && (
        <div className="mt-3 space-y-2 text-xs">
          {candidate.affected_components.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] text-slate-400">Affected:</span>
              {candidate.affected_components.map((component) => (
                <Badge key={component} tone="neutral">
                  {component}
                </Badge>
              ))}
            </div>
          )}
          {candidate.missing_information.length > 0 && (
            <div>
              <p className="text-[11px] text-slate-400">Missing information</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-4 leading-relaxed text-slate-300">
                {candidate.missing_information.map((missing, index) => (
                  <li key={`${missing}-${index}`}>{missing}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </li>
  );
}

function InvestigationCard({ investigation, latest }: { investigation: Investigation; latest: boolean }) {
  return (
    <li className="relative">
      <span
        className="absolute -left-[26px] top-1.5 h-3 w-3 rounded-full border-2 border-ink-900 bg-accent-400"
        aria-hidden="true"
      />
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
        <Badge tone={latest ? 'accent' : 'neutral'}>{latest ? 'Latest' : titleCase(investigation.status)}</Badge>
        <Badge tone={investigation.llm_used ? 'info' : 'neutral'}>
          {investigation.llm_used ? 'AI-assisted' : 'Deterministic'}
        </Badge>
        <span className="text-slate-300">{titleCase(investigation.trigger)}</span>
        <span className="text-slate-400" title={formatDateTime(investigation.created_at)}>
          {formatRelative(investigation.created_at)}
        </span>
        <span className="ml-auto text-slate-400">
          {investigation.provider}
          {investigation.model ? ` · ${investigation.model}` : ''} · {investigation.duration_ms} ms
        </span>
      </div>
      <div className="mt-2 flex flex-wrap items-start justify-between gap-3">
        <p className="min-w-0 flex-1 whitespace-pre-line text-sm leading-relaxed text-slate-200">
          {investigation.summary || 'No summary was produced.'}
        </p>
        <div className="w-full sm:w-36">
          <ConfidenceMeter value={investigation.confidence} label="Confidence" />
        </div>
      </div>
      {investigation.likely_root_cause && (
        <p className="mt-2 text-xs leading-relaxed text-slate-300">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Likely root cause:{' '}
          </span>
          {investigation.likely_root_cause}
        </p>
      )}
      {investigation.hypotheses.length > 0 && (
        <ol className="mt-3 space-y-2">
          {investigation.hypotheses.map((hypothesis, index) => (
            <li key={hypothesis.id} className="rounded-lg bg-ink-900/50 px-3 py-2 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium text-slate-200">
                  {index + 1}. {hypothesis.statement}
                </span>
                <Badge tone={confidenceTone(hypothesis.confidence)}>{percent(hypothesis.confidence)}</Badge>
              </div>
              {hypothesis.rationale && (
                <p className="mt-1 leading-relaxed text-slate-400">{hypothesis.rationale}</p>
              )}
              {(hypothesis.supporting_evidence_ids.length > 0 ||
                hypothesis.contradicting_evidence_ids.length > 0) && (
                <p className="mt-1 font-mono text-[11px] text-slate-400">
                  {hypothesis.supporting_evidence_ids.length > 0 &&
                    `supports: ${hypothesis.supporting_evidence_ids.join(', ')}`}
                  {hypothesis.supporting_evidence_ids.length > 0 &&
                    hypothesis.contradicting_evidence_ids.length > 0 &&
                    ' · '}
                  {hypothesis.contradicting_evidence_ids.length > 0 &&
                    `contradicts: ${hypothesis.contradicting_evidence_ids.join(', ')}`}
                </p>
              )}
            </li>
          ))}
        </ol>
      )}
      {investigation.recommendations.length > 0 && (
        <div className="mt-3">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Suggested read-only diagnostics
          </p>
          <ul className="mt-1.5 space-y-1.5">
            {investigation.recommendations.map((recommendation, index) => (
              <li key={`${recommendation.action}-${index}`} className="rounded-lg bg-ink-900/50 px-3 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="break-words text-slate-200">{recommendation.action}</span>
                  <Badge tone={recommendation.risk === 'high' ? 'danger' : recommendation.risk === 'medium' ? 'warning' : 'success'}>
                    {titleCase(recommendation.risk)} risk
                  </Badge>
                </div>
                {recommendation.rationale && (
                  <p className="mt-1 leading-relaxed text-slate-400">{recommendation.rationale}</p>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      {(investigation.missing_information.length > 0 || investigation.limitations.length > 0) && (
        <div className="mt-3 grid gap-2 text-xs sm:grid-cols-2">
          {investigation.missing_information.length > 0 && (
            <div>
              <p className="text-[11px] text-slate-400">Missing information</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-4 leading-relaxed text-slate-300">
                {investigation.missing_information.map((missing, index) => (
                  <li key={`${missing}-${index}`}>{missing}</li>
                ))}
              </ul>
            </div>
          )}
          {investigation.limitations.length > 0 && (
            <div>
              <p className="text-[11px] text-slate-400">Limitations</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-4 leading-relaxed text-slate-300">
                {investigation.limitations.map((limitation, index) => (
                  <li key={`${limitation}-${index}`}>{limitation}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </li>
  );
}

function TopologyPanel({ intelligence }: { intelligence: IncidentIntelligence }) {
  const topology = useResource(() => intelligenceApi.topology(), [], { refreshMs: 60000 });
  const affected = new Set(intelligence.affected_services.map((name) => name.toLowerCase()));
  const edges = (topology.data?.edges ?? []).filter(
    (edge) => affected.has(edge.service_id.toLowerCase()) || affected.has(edge.depends_on_service_id.toLowerCase()),
  );
  return (
    <Panel
      title="Related service topology"
      description="Affected services and the dependency edges that connect them."
      actions={<RefreshButtonInline onClick={() => void topology.reload({ silent: true })} busy={topology.refreshing} />}
    >
      {intelligence.affected_services.length === 0 && intelligence.affected_targets.length === 0 ? (
        <p className="text-xs text-slate-400">No services or infrastructure targets are linked to this incident.</p>
      ) : (
        <div className="space-y-3 text-xs">
          {intelligence.affected_services.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] text-slate-400">Services:</span>
              {intelligence.affected_services.map((name) => (
                <Badge key={name} tone="accent">
                  {name}
                </Badge>
              ))}
            </div>
          )}
          {intelligence.affected_targets.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] text-slate-400">Targets:</span>
              {intelligence.affected_targets.map((name) => (
                <Badge key={name} tone="neutral">
                  {name}
                </Badge>
              ))}
            </div>
          )}
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Dependency edges</p>
            {topology.loading && !topology.data ? (
              <LoadingState label="Loading topology…" />
            ) : edges.length === 0 ? (
              <p className="mt-1.5 leading-relaxed text-slate-400">
                No recorded dependency edges touch these services. Add dependencies from each service page so
                correlation and root-cause ranking can use them.
              </p>
            ) : (
              <ul className="mt-1.5 space-y-1.5">
                {edges.map((edge, index) => (
                  <li
                    key={`${edge.service_id}-${edge.depends_on_service_id}-${index}`}
                    className="flex flex-wrap items-center gap-2 rounded-lg bg-ink-900/50 px-3 py-2"
                  >
                    <span className="font-medium text-slate-200">{edge.service_id}</span>
                    <ArrowRight className="h-3.5 w-3.5 text-accent-400" aria-hidden="true" />
                    <span className="font-medium text-slate-200">{edge.depends_on_service_id}</span>
                    {edge.description && <span className="text-slate-400">· {edge.description}</span>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </Panel>
  );
}

function RefreshButtonInline({ onClick, busy }: { onClick: () => void; busy?: boolean }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-slate-400 transition-colors hover:bg-ink-800 hover:text-slate-100"
      aria-label="Refresh service topology"
    >
      <RefreshCw className={cx('h-3.5 w-3.5', busy && 'animate-spin')} aria-hidden="true" />
    </button>
  );
}

export default function IncidentIntelligencePanels({
  incidentId,
  closed,
  onChanged,
}: {
  incidentId: string;
  closed: boolean;
  onChanged: () => void;
}) {
  const intelligence = useResource(() => incidentsApi.intelligence(incidentId), [incidentId], {
    refreshMs: 20000,
  });
  const investigations = useResource(() => incidentsApi.investigations(incidentId, 20), [incidentId], {
    refreshMs: 20000,
  });
  const [investigating, setInvestigating] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);

  const data = intelligence.data;

  const reloadAll = async () => {
    await Promise.all([
      intelligence.reload({ silent: true }),
      investigations.reload({ silent: true }),
    ]);
    onChanged();
  };

  const handleInvestigate = async () => {
    setInvestigating(true);
    setActionError(null);
    setMessage(null);
    try {
      const report = await incidentsApi.investigate(incidentId);
      setMessage(
        `Investigation ${report.status === 'completed' || report.status === 'fallback_completed' ? 'completed' : report.status} (${
          report.provider
        }${report.model ? ` · ${report.model}` : ''}), confidence ${percent(report.confidence)}.`,
      );
      await reloadAll();
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setInvestigating(false);
    }
  };

  const latest = data?.latest_investigation ?? investigations.data?.[0] ?? null;
  const referencedEvidence = new Set<string>();
  if (latest) {
    latest.hypotheses.forEach((hypothesis) => {
      hypothesis.supporting_evidence_ids.forEach((id) => referencedEvidence.add(id));
      hypothesis.contradicting_evidence_ids.forEach((id) => referencedEvidence.add(id));
    });
  }
  data?.root_causes.forEach((candidate) => {
    candidate.supporting_evidence.forEach((item) => referencedEvidence.add(item.id));
    candidate.contradicting_evidence.forEach((item) => referencedEvidence.add(item.id));
  });

  return (
    <>
      {intelligence.error && (
        <ErrorNotice
          error={intelligence.error}
          title="Could not load incident intelligence"
          onRetry={() => void intelligence.reload()}
        />
      )}
      {intelligence.loading && !data && <LoadingState label="Loading intelligence…" />}

      {data && (
        <>
          <Panel
            title="Investigation"
            description={
              <>
                {data.investigation_count === 0
                  ? 'No investigation has been run yet.'
                  : `${pluralize(data.investigation_count, 'investigation')} recorded.`}{' '}
                Deterministic analysis always runs; an AI summary is added when an LLM is configured.
              </>
            }
            actions={
              <div className="flex items-center gap-2">
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => void reloadAll()}
                  loading={intelligence.refreshing && !investigating}
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  Refresh
                </Button>
                <Button
                  size="sm"
                  variant="primary"
                  loading={investigating}
                  disabled={closed}
                  onClick={() => void handleInvestigate()}
                >
                  <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                  {data.investigation_count === 0 ? 'Run investigation' : 'Re-investigate'}
                </Button>
              </div>
            }
          >
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-slate-400">Investigation status</span>
              <Badge tone={data.investigation_status === 'not_started' ? 'neutral' : 'accent'}>
                {titleCase(data.investigation_status.replace(/_/g, ' '))}
              </Badge>
              <span className="text-slate-400">Incident confidence</span>
              <Badge tone={confidenceTone(data.confidence)}>{percent(data.confidence)}</Badge>
              <span className="text-slate-400">Generated {formatDateTime(data.generated_at)}</span>
            </div>
            {closed && (
              <p className="mt-2 text-xs text-slate-400">
                This incident is closed; investigations are read-only.
              </p>
            )}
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
            {latest ? (
              <div className="mt-4">
                <ol className="relative space-y-4 border-l border-ink-700 pl-5">
                  <InvestigationCard investigation={latest} latest />
                </ol>
              </div>
            ) : (
              <p className="mt-3 text-xs leading-relaxed text-slate-400">
                Run an investigation to generate a structured brief with hypotheses, evidence references and
                suggested read-only diagnostic queries.
              </p>
            )}
          </Panel>

          <Panel
            title="Root cause candidates"
            description="Ranked deterministically from correlated alerts, telemetry, dependencies and history."
          >
            {data.root_causes.length === 0 ? (
              <p className="text-xs text-slate-400">
                No root cause candidates yet. Candidates appear once evidence is collected for the incident.
              </p>
            ) : (
              <ol className="space-y-3">
                {data.root_causes.map((candidate, index) => (
                  <RootCauseCard key={candidate.id} candidate={candidate} rank={index + 1} />
                ))}
              </ol>
            )}
          </Panel>

          <Panel title="Alert correlation" description="Why the alerts in this incident were grouped together.">
            <div className="grid gap-3 sm:grid-cols-2">
              <ConfidenceMeter value={data.correlation.confidence} label="Correlation confidence" />
              <ConfidenceMeter value={data.correlation.score} label="Correlation score" />
            </div>
            <p className="mt-3 text-xs leading-relaxed text-slate-300">
              {data.correlation.summary || 'No correlation details recorded.'}
            </p>
            {data.correlation.edges.length > 0 && (
              <div className="mt-3">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Correlated pairs ({data.correlation.edges.length})
                </p>
                <ul className="mt-1.5 space-y-3">
                  {data.correlation.edges.map((edge, index) => (
                    <li key={`${edge.from}-${edge.to}-${index}`} className="rounded-lg border border-ink-700/70 p-3">
                      <p className="flex flex-wrap items-center gap-2 text-xs font-medium text-slate-200">
                        <span className="font-mono text-[11px] text-accent-400">{edge.from}</span>
                        <ArrowRight className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                        <span className="font-mono text-[11px] text-accent-400">{edge.to}</span>
                        <Badge tone={confidenceTone(edge.correlation.confidence)}>
                          {percent(edge.correlation.confidence)} confidence
                        </Badge>
                      </p>
                      <p className="mt-1 text-xs leading-relaxed text-slate-400">{edge.correlation.summary}</p>
                      <ul className="mt-2 space-y-1.5">
                        {edge.correlation.factors.map((factor) => (
                          <FactorRow key={factor.name} factor={factor} />
                        ))}
                      </ul>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {data.correlation.alerts.length > 0 && (
              <div className="mt-3">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Linked alerts ({data.correlation.alerts.length})
                </p>
                <ul className="mt-1.5 space-y-1.5">
                  {data.correlation.alerts.map((alert) => (
                    <li key={alert.alert_id} className="rounded-lg bg-ink-900/50 px-3 py-2 text-xs">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge tone={alert.role === 'primary' ? 'danger' : 'info'}>{titleCase(alert.role)}</Badge>
                        {alert.severity && <Badge tone="neutral">{alert.severity.toUpperCase()}</Badge>}
                        <span className="break-words text-slate-200">{alert.title ?? 'Alert'}</span>
                        {alert.correlation_score !== null && (
                          <span className="ml-auto text-slate-400">score {alert.correlation_score.toFixed(2)}</span>
                        )}
                      </div>
                      <p className="mt-1 text-[11px] text-slate-400">
                        {alert.rule ? `${titleCase(alert.rule.replace(/_/g, ' '))}` : 'Rule not recorded'}
                        {alert.linked_at ? ` · linked ${formatRelative(alert.linked_at)}` : ''}
                      </p>
                      {alert.correlation_reasons.length > 0 && (
                        <p className="mt-1 text-[11px] leading-relaxed text-slate-400">
                          {alert.correlation_reasons
                            .map((reason) => reason.detail ?? reason.name ?? '')
                            .filter(Boolean)
                            .join(' · ')}
                        </p>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </Panel>

          <Panel
            title="Evidence explorer"
            description={`${pluralize(data.evidence.length, 'evidence item')} collected from telemetry, alerts and history.`}
          >
            {data.missing_information.length > 0 && (
              <div className="mb-3 rounded-lg border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs">
                <p className="font-semibold uppercase tracking-wider text-amber-200">Missing information</p>
                <ul className="mt-1 list-disc space-y-0.5 pl-4 leading-relaxed text-amber-100/90">
                  {data.missing_information.map((item, index) => (
                    <li key={`${item}-${index}`}>{item}</li>
                  ))}
                </ul>
              </div>
            )}
            {data.evidence.length === 0 ? (
              <p className="text-xs text-slate-400">No evidence items recorded yet.</p>
            ) : (
              <ul className="space-y-2">
                {data.evidence.map((item) => (
                  <EvidenceCard key={item.id} item={item} referenced={referencedEvidence.has(item.id)} />
                ))}
              </ul>
            )}
            <p className="mt-2 text-[11px] text-slate-400">
              Highlighted items are cited by a root cause candidate or hypothesis.
            </p>
          </Panel>

          <TopologyPanel intelligence={data} />

          <Panel
            title="Investigation timeline"
            description={`${pluralize(investigations.data?.length ?? 0, 'report')} recorded for this incident.`}
          >
            {investigations.error && (
              <ErrorNotice
                error={investigations.error}
                title="Could not load investigations"
                onRetry={() => void investigations.reload()}
              />
            )}
            {investigations.loading && !investigations.data && <LoadingState label="Loading investigations…" />}
            {investigations.data && investigations.data.length === 0 && (
              <p className="text-xs text-slate-400">No investigation reports yet.</p>
            )}
            {investigations.data && investigations.data.length > 0 && (
              <ol className="relative space-y-5 border-l border-ink-700 pl-5">
                {investigations.data.map((report, index) => (
                  <InvestigationCard key={report.id} investigation={report} latest={index === 0} />
                ))}
              </ol>
            )}
          </Panel>
        </>
      )}

      {!data && !intelligence.loading && !intelligence.error && (
        <Panel title="Investigation">
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <BrainCircuit className="h-4 w-4" aria-hidden="true" />
            No intelligence is available for this incident yet.
          </div>
        </Panel>
      )}
    </>
  );
}
