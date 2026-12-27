import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  CheckCircle2,
  ClipboardCheck,
  FlaskConical,
  Gauge,
  GitBranch,
  Network,
  Play,
  Plus,
  RefreshCw,
  Sparkles,
  Target,
  Trash2,
  Wrench,
  XCircle,
} from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { twinApi } from '../api/endpoints';
import type {
  CapacityReport,
  EvaluationRow,
  EvaluationRunResult,
  FaultCatalogItem,
  RemediationComparison,
  SimulationResult,
  SimulationRun,
  TwinCatalog,
  TwinDependency,
  TwinImpact,
  TwinNodeItem,
  TwinOverview,
  TwinResource,
  TwinTopology,
  WhatIfResult,
} from '../api/types';
import {
  Badge,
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
  checkboxClass,
} from '../components/ui';
import type { Tone } from '../components/ui';
import { useResource } from '../hooks/useResource';
import { cx, formatDateTime, formatRelative } from '../lib/format';

type TabKey = 'topology' | 'simulate' | 'whatif' | 'remediation' | 'capacity' | 'evaluation';

const TABS: { key: TabKey; label: string; icon: typeof Network }[] = [
  { key: 'topology', label: 'Topology', icon: Network },
  { key: 'simulate', label: 'Simulate', icon: FlaskConical },
  { key: 'whatif', label: 'What-if', icon: Sparkles },
  { key: 'remediation', label: 'Remediation', icon: Wrench },
  { key: 'capacity', label: 'Capacity', icon: Gauge },
  { key: 'evaluation', label: 'Evaluation', icon: ClipboardCheck },
];

const STATUS_TONE: Record<string, Tone> = {
  healthy: 'success',
  watch: 'warning',
  bottleneck: 'orange',
  critical: 'danger',
  degraded: 'warning',
  down: 'danger',
  unknown: 'neutral',
  completed: 'success',
  failed: 'danger',
  none: 'neutral',
  low: 'info',
  medium: 'warning',
  high: 'orange',
};

const REMEDIATION_ACTIONS = [
  'restart_service',
  'restart_container',
  'scale_service',
  'clear_temp_cache',
  'rotate_service',
  'restore_config',
  'apply_config_change',
];

interface Bootstrap {
  overview: TwinOverview;
  topology: TwinTopology;
  catalog: TwinCatalog;
  runs: SimulationRun[];
  resources: TwinResource[];
  dependencies: TwinDependency[];
}

function toneFor(value: string | null | undefined): Tone {
  return STATUS_TONE[String(value ?? '').toLowerCase()] ?? 'neutral';
}

function pct(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined) return '—';
  return `${value.toFixed(digits)}%`;
}

function humanize(value: string): string {
  return value.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

function minutesLabel(minutes: number | null | undefined): string {
  if (minutes === null || minutes === undefined) return 'Unresolved';
  if (minutes < 60) return `${minutes} min`;
  return `${(minutes / 60).toFixed(1)} h`;
}

function contentTone(state: string): Tone {
  if (state === 'down') return 'danger';
  if (state === 'degraded') return 'warning';
  return 'success';
}

// ------------------------------------------------------------------ topology map
interface LayoutNode {
  node: TwinNodeItem;
  x: number;
  y: number;
}

function computeLayout(topology: TwinTopology): { nodes: LayoutNode[]; width: number; height: number } {
  const dependsOn = new Map<string, string[]>();
  topology.edges.forEach((edge) => {
    const list = dependsOn.get(edge.source) ?? [];
    list.push(edge.target);
    dependsOn.set(edge.source, list);
  });
  const ranks = new Map<string, number>();
  const visiting = new Set<string>();
  const rankOf = (id: string): number => {
    if (ranks.has(id)) return ranks.get(id) ?? 0;
    if (visiting.has(id)) return 0;
    visiting.add(id);
    let rank = 0;
    for (const dep of dependsOn.get(id) ?? []) {
      if (topology.nodes.some((n) => n.id === dep)) rank = Math.max(rank, rankOf(dep) + 1);
    }
    visiting.delete(id);
    const bounded = Math.min(rank, 5);
    ranks.set(id, bounded);
    return bounded;
  };
  topology.nodes.forEach((node) => rankOf(node.id));
  const columns = new Map<number, TwinNodeItem[]>();
  topology.nodes.forEach((node) => {
    const rank = ranks.get(node.id) ?? 0;
    const list = columns.get(rank) ?? [];
    list.push(node);
    columns.set(rank, list);
  });
  const nodeWidth = 160;
  const colGap = 56;
  const rowGap = 24;
  const cardHeight = 52;
  const padX = 24;
  const padY = 24;
  const layoutNodes: LayoutNode[] = [];
  let maxRows = 0;
  [...columns.keys()].sort((a, b) => a - b).forEach((rank) => {
    const list = [...(columns.get(rank) ?? [])].sort((a, b) => a.name.localeCompare(b.name));
    maxRows = Math.max(maxRows, list.length);
    list.forEach((node, index) => {
      layoutNodes.push({
        node,
        x: padX + rank * (nodeWidth + colGap),
        y: padY + index * (cardHeight + rowGap),
      });
    });
  });
  const maxRank = Math.max(0, ...columns.keys());
  const width = padX * 2 + (maxRank + 1) * nodeWidth + maxRank * colGap;
  const height = padY * 2 + Math.max(1, maxRows) * cardHeight + Math.max(0, maxRows - 1) * rowGap;
  return { nodes: layoutNodes, width, height };
}

function TopologyMap({
  topology,
  selectedId,
  affectedIds,
  onSelect,
}: {
  topology: TwinTopology;
  selectedId: string | null;
  affectedIds: Set<string>;
  onSelect: (node: TwinNodeItem) => void;
}) {
  const layout = useMemo(() => computeLayout(topology), [topology]);
  const positions = useMemo(() => {
    const map = new Map<string, LayoutNode>();
    layout.nodes.forEach((item) => map.set(item.node.id, item));
    return map;
  }, [layout]);
  const nodeWidth = 160;
  const nodeHeight = 52;

  return (
    <div className="overflow-x-auto rounded-lg border border-ink-700/70 bg-ink-950/50">
      <svg
        role="img"
        aria-label="Digital twin topology graph"
        width={Math.max(layout.width, 560)}
        height={Math.max(layout.height, 160)}
        viewBox={`0 0 ${Math.max(layout.width, 560)} ${Math.max(layout.height, 160)}`}
        className="block"
      >
        <defs>
          <marker id="twin-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" className="fill-slate-500" />
          </marker>
        </defs>
        {topology.edges.map((edge, index) => {
          const source = positions.get(edge.source);
          const target = positions.get(edge.target);
          if (!source || !target) return null;
          const x1 = source.x + nodeWidth / 2;
          const y1 = source.y + nodeHeight / 2;
          const x2 = target.x + 4;
          const y2 = target.y + nodeHeight / 2;
          const midX = (x1 + x2) / 2;
          const active = (selectedId && (edge.source === selectedId || edge.target === selectedId)) || (affectedIds.has(edge.source) && affectedIds.has(edge.target));
          return (
            <path
              key={`${edge.source}-${edge.target}-${index}`}
              d={`M ${x1} ${y1} C ${midX} ${y1}, ${midX} ${y2}, ${x2} ${y2}`}
              fill="none"
              markerEnd="url(#twin-arrow)"
              strokeWidth={active ? 2 : 1.2}
              strokeDasharray={edge.simulated ? '4 4' : undefined}
              className={cx(active ? 'stroke-sky-400' : 'stroke-ink-600')}
            />
          );
        })}
        {layout.nodes.map(({ node, x, y }) => {
          const isService = node.type === 'service';
          const selected = selectedId === node.id;
          const affected = affectedIds.has(node.id);
          return (
            <g
              key={node.id}
              role="button"
              tabIndex={0}
              aria-label={`${node.name}, ${node.kind}${affected ? ', affected' : ''}`}
              onClick={() => onSelect(node)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault();
                  onSelect(node);
                }
              }}
              className="cursor-pointer focus:outline-none"
            >
              <title>
                {node.name} — {humanize(node.kind)} · {node.failure_domain}
                {node.simulated ? ' · sandbox model' : ''}
              </title>
              <rect
                x={x}
                y={y}
                width={nodeWidth}
                height={nodeHeight}
                rx={10}
                strokeWidth={selected || affected ? 2.5 : 1}
                className={cx(
                  affected ? 'fill-rose-500/15 stroke-rose-400' : selected ? 'fill-sky-500/15 stroke-sky-400' : 'fill-ink-900 stroke-ink-600',
                  'hover:stroke-sky-400',
                )}
              />
              <rect x={x} y={y} width={4} height={nodeHeight} rx={2} className={cx(isService ? 'fill-cyan-400' : 'fill-sky-500')} />
              <text x={x + 14} y={y + 21} className="fill-slate-50 text-[12px] font-semibold">
                {node.name.length > 20 ? `${node.name.slice(0, 19)}…` : node.name}
              </text>
              <text x={x + 14} y={y + 38} className="fill-slate-400 text-[10px]">
                {humanize(node.kind)} · {node.failure_domain}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

// ------------------------------------------------------------------ result reports
function ResultReport({ result }: { result: SimulationResult }) {
  const { impact, recovery } = result;
  return (
    <div className="space-y-4">
      <Notice tone="warning">
        <span className="mb-1 block font-semibold">Simulated result — sandbox only</span>
        <span className="flex flex-wrap items-center gap-2">
          <Badge tone="warning">Simulated</Badge>
          <span>{result.disclaimer}</span>
        </span>
      </Notice>
      <div className="rounded-xl border border-amber-500/30 bg-ink-900/70 p-4">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone="warning">Simulated</Badge>
          <Badge tone={toneFor(impact.severity)}>{humanize(impact.severity)} impact</Badge>
          <Badge tone="neutral">Seed {result.scenario.seed}</Badge>
          <Badge tone="neutral">Uncertainty: {result.uncertainty}</Badge>
        </div>
        <p className="mt-3 text-sm leading-relaxed text-slate-200">{result.summary}</p>
        <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <Stat label="Impact score" value={`${impact.score}/100`} />
          <Stat label="Services affected" value={impact.affected_services} />
          <Stat label="Down / degraded" value={`${impact.services_down} / ${impact.services_degraded}`} />
          <Stat label="Critical affected" value={impact.critical_services_affected} />
          <Stat label="Est. availability" value={pct(impact.availability_estimate_percent, 1)} />
          <Stat label="Est. recovery" value={minutesLabel(recovery.time_to_resolve_minutes)} />
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Affected services" description="Propagated from the injected fault through the dependency graph.">
          {result.affected_services.length === 0 ? (
            <p className="text-sm text-slate-400">No services degraded in this simulation.</p>
          ) : (
            <ul className="space-y-2">
              {result.affected_services.map((item) => (
                <li key={item.node_id} className="rounded-lg border border-ink-700/70 bg-ink-900/60 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-medium text-slate-100">{item.name}</span>
                    <div className="flex items-center gap-2">
                      <Badge tone={contentTone(item.state)}>{humanize(item.state)}</Badge>
                      <Badge tone="neutral">hop {item.hop}</Badge>
                    </div>
                  </div>
                  <p className="mt-1 text-xs text-slate-400">
                    Propagation chance {Math.round(item.propagation_probability * 100)}% · {item.path_names.join(' → ')}
                  </p>
                  {item.reason ? <p className="mt-1 text-xs text-slate-300">{item.reason}</p> : null}
                </li>
              ))}
            </ul>
          )}
        </Panel>
        <Panel title="Root cause candidates" description="Ranked from the affected graph: sources first, then reach and criticality.">
          <ol className="space-y-2">
            {result.suspected_root_causes.slice(0, 5).map((candidate, index) => (
              <li key={candidate.node_id} className="flex items-center justify-between gap-2 rounded-lg border border-ink-700/70 bg-ink-900/60 px-3 py-2">
                <span className="min-w-0 truncate text-sm text-slate-100">
                  <span className="mr-2 text-slate-400">{index + 1}.</span>
                  {candidate.name}
                </span>
                <span className="shrink-0 text-xs text-slate-400">
                  score {candidate.score} · {candidate.is_source ? 'source' : `hop ${candidate.hop}`}
                </span>
              </li>
            ))}
            {result.suspected_root_causes.length === 0 ? (
              <li className="text-sm text-slate-400">No degradation was simulated.</li>
            ) : null}
          </ol>
          {result.affected_resources.length > 0 ? (
            <div className="mt-4">
              <p className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-400">Affected resources</p>
              <div className="flex flex-wrap gap-2">
                {result.affected_resources.map((item) => (
                  <Badge key={item.node_id} tone={contentTone(item.state)}>
                    {item.name} · {humanize(item.state)}
                  </Badge>
                ))}
              </div>
            </div>
          ) : null}
          {result.bottlenecks.length > 0 ? (
            <div className="mt-4">
              <p className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-400">Resource bottlenecks</p>
              <ul className="space-y-1 text-xs text-slate-300">
                {result.bottlenecks.map((item) => (
                  <li key={item.node_id}>
                    {item.name}: {pct(item.utilization, 1)} utilisation ({humanize(item.state)})
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </Panel>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Propagation timeline" description="One tick equals one simulated minute.">
          <ol className="space-y-3">
            {result.timeline.map((entry, index) => (
              <li key={`${entry.tick}-${entry.label}-${index}`} className="border-l-2 border-ink-600 pl-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={entry.label === 'fault_injected' ? 'danger' : entry.label === 'fault_cleared' || entry.label === 'recovery_estimate' ? 'success' : 'warning'}>
                    {humanize(entry.label)}
                  </Badge>
                  <span className="text-xs text-slate-400">minute {entry.minute}</span>
                </div>
                <ul className="mt-1 space-y-1 text-xs text-slate-300">
                  {entry.events.map((event, eventIndex) => (
                    <li key={`${event.node_id ?? event.name ?? event.event}-${eventIndex}`}>
                      {event.name ?? (event.nodes ?? []).join(', ') ?? 'fault'}
                      {event.state ? ` → ${event.state}` : ''}
                      {event.reason ? ` — ${event.reason}` : ''}
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ol>
        </Panel>
        <Panel title="Recovery estimate & verification" description="Advisory estimate after the fault clears; not a measured remediation time.">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            <Stat label="Fault duration" value={`${recovery.fault_duration_minutes} min`} />
            <Stat label="Recovery after clear" value={`${recovery.recovery_minutes_after_clear} min`} />
            <Stat label="Total estimate" value={minutesLabel(recovery.time_to_resolve_minutes)} />
          </div>
          {recovery.sequence.length > 0 ? (
            <div className="mt-4">
              <p className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-400">Recovery sequence</p>
              <ul className="space-y-1 text-xs text-slate-300">
                {recovery.sequence.map((item) => (
                  <li key={item.node_id} className="flex items-center justify-between gap-2">
                    <span className="truncate">{item.name}</span>
                    <span className="shrink-0 text-slate-400">minute {item.expected_recovery_minute}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {recovery.verification_checks.length > 0 ? (
            <div className="mt-4">
              <p className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-400">Verification checks</p>
              <ul className="space-y-1 text-xs text-slate-300">
                {recovery.verification_checks.map((check) => (
                  <li key={check.check}>• {check.check}</li>
                ))}
              </ul>
            </div>
          ) : null}
        </Panel>
      </div>

      <details className="rounded-lg border border-ink-700/70 bg-ink-900/50 p-3">
        <summary className="cursor-pointer text-sm font-medium text-slate-200">Modelling assumptions ({result.assumptions.length})</summary>
        <ul className="mt-2 space-y-1 text-xs text-slate-400">
          {result.assumptions.map((assumption) => (
            <li key={assumption}>• {assumption}</li>
          ))}
        </ul>
      </details>
    </div>
  );
}

function Stat({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <div className="rounded-lg border border-ink-700/70 bg-ink-900/70 px-3 py-2">
      <p className="text-[11px] uppercase tracking-wide text-slate-400">{label}</p>
      <p className="mt-0.5 text-lg font-semibold text-slate-50">{value}</p>
      {hint ? <p className="text-[11px] text-slate-400">{hint}</p> : null}
    </div>
  );
}

function ImpactPanel({ impact, onClear }: { impact: TwinImpact; onClear: () => void }) {
  const blast = impact.blast_radius;
  return (
    <div className="space-y-3">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-xs uppercase tracking-wide text-slate-400">Blast radius preview</p>
          <h3 className="text-base font-semibold text-slate-50">{impact.target.name}</h3>
        </div>
        <Button size="sm" variant="ghost" onClick={onClear}>
          Clear
        </Button>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={toneFor(blast.severity)}>{humanize(blast.severity)} impact</Badge>
        <Badge tone="neutral">Score {blast.impact_score}/100</Badge>
        <Badge tone="neutral">{blast.counts.services} services</Badge>
        <Badge tone="neutral">{blast.counts.resources} resources</Badge>
        {impact.target.simulated ? <Badge tone="warning">Sandbox model</Badge> : null}
      </div>
      {blast.affected_services.length === 0 ? (
        <p className="text-sm text-slate-400">Nothing depends on this component; failing it does not propagate.</p>
      ) : (
        <ul className="space-y-2">
          {blast.affected_services.map((item) => (
            <li key={item.id} className="rounded-lg border border-ink-700/70 bg-ink-900/60 p-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-sm font-medium text-slate-100">{item.name}</span>
                <div className="flex gap-2">
                  <Badge tone={item.tier === 'critical' ? 'danger' : 'neutral'}>{humanize(item.tier ?? 'service')}</Badge>
                  <Badge tone="neutral">hop {item.hop}</Badge>
                </div>
              </div>
              <p className="mt-1 text-xs text-slate-400">
                {Math.round(item.propagation_probability * 100)}% chance · {item.path_names.join(' → ')}
              </p>
            </li>
          ))}
        </ul>
      )}
      {impact.cascading_failure.layers.length > 0 ? (
        <div>
          <p className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-400">
            Cascade layers (max depth {impact.cascading_failure.max_depth})
          </p>
          <ul className="space-y-1 text-xs text-slate-300">
            {impact.cascading_failure.layers.map((layer) => (
              <li key={layer.hop}>
                <span className="text-slate-400">Hop {layer.hop}:</span> {layer.nodes.map((n) => n.name).join(', ')}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

const RESOURCE_KINDS = ['host', 'container', 'database', 'network', 'storage', 'cloud_resource'];
const DEPENDENCY_TYPES = ['hosting', 'data_store', 'network', 'storage', 'cloud', 'queue', 'runtime'];
const CRITICALITIES = ['critical', 'high', 'medium', 'low'];

interface TopologyTabProps {
  topology: TwinTopology;
  impact: TwinImpact | null;
  impactBusy: boolean;
  onSelect: (node: TwinNodeItem) => void;
  onClearImpact: () => void;
  onReload: () => Promise<void>;
  onNotice: (message: string) => void;
  onError: (error: ApiError) => void;
}

function TopologyTab({
  topology,
  impact,
  impactBusy,
  onSelect,
  onClearImpact,
  onReload,
  onNotice,
  onError,
}: TopologyTabProps) {
  const [syncing, setSyncing] = useState(false);
  const [showResourceForm, setShowResourceForm] = useState(false);
  const [showDependencyForm, setShowDependencyForm] = useState(false);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState('');
  const [kind, setKind] = useState('host');
  const [failureDomain, setFailureDomain] = useState('zone-a');
  const [criticality, setCriticality] = useState('medium');
  const [utilization, setUtilization] = useState('40');
  const [serviceId, setServiceId] = useState('');
  const [sourceId, setSourceId] = useState('');
  const [targetId, setTargetId] = useState('');
  const [dependencyType, setDependencyType] = useState('hosting');

  const resources = useMemo(() => topology.nodes.filter((node) => node.type === 'resource'), [topology.nodes]);
  const services = useMemo(() => topology.nodes.filter((node) => node.type === 'service'), [topology.nodes]);
  const affectedIds = useMemo(
    () => new Set(impact?.blast_radius.affected_node_ids ?? []),
    [impact],
  );

  async function syncResources() {
    setSyncing(true);
    try {
      const result = await twinApi.syncResources();
      onNotice(
        `Synced from monitoring: ${result.resources_created} created, ${result.resources_updated} updated from ${result.targets_seen} targets.`,
      );
      await onReload();
    } catch (caught) {
      onError(toApiError(caught));
    } finally {
      setSyncing(false);
    }
  }

  async function submitResource() {
    if (!name.trim()) {
      onError(toApiError(new Error('Resource name is required.')));
      return;
    }
    setSaving(true);
    try {
      await twinApi.createResource({
        name: name.trim(),
        kind,
        environment: 'production',
        failure_domain: failureDomain.trim() || 'default',
        criticality,
        baseline_utilization: Number(utilization) || 0,
        service_id: serviceId || null,
        is_simulated: false,
      });
      onNotice(`Added resource "${name.trim()}" to the digital twin.`);
      setName('');
      setShowResourceForm(false);
      await onReload();
    } catch (caught) {
      onError(toApiError(caught));
    } finally {
      setSaving(false);
    }
  }

  async function submitDependency() {
    const source = resources.find((node) => node.id === sourceId);
    const target = resources.find((node) => node.id === targetId);
    if (!source || !target) {
      onError(toApiError(new Error('Pick both a source and a target resource.')));
      return;
    }
    if (source.ref_id === target.ref_id) {
      onError(toApiError(new Error('A resource cannot depend on itself.')));
      return;
    }
    setSaving(true);
    try {
      await twinApi.createDependency({
        source_resource_id: source.ref_id,
        target_resource_id: target.ref_id,
        dependency_type: dependencyType,
      });
      onNotice(`Linked ${source.name} → ${target.name}.`);
      setShowDependencyForm(false);
      await onReload();
    } catch (caught) {
      onError(toApiError(caught));
    } finally {
      setSaving(false);
    }
  }

  const summary = topology.summary;

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_22rem]">
      <div className="min-w-0 space-y-4">
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          <Stat label="Resources" value={summary.resources} hint={`${summary.simulated_resources} sandbox models`} />
          <Stat label="Services" value={summary.services} />
          <Stat label="Dependencies" value={summary.edges} />
          <Stat label="Failure domains" value={summary.failure_domains} />
          <Stat label="Critical services" value={summary.critical_services} />
          <Stat label="Critical paths" value={topology.critical_paths.length} />
        </div>

        <Panel
          title="Topology map"
          description="Select a component to preview its blast radius. Dashed edges mark sandbox-model links."
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" variant="secondary" onClick={() => void syncResources()} loading={syncing}>
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                Sync from monitoring
              </Button>
              <Button size="sm" variant="secondary" onClick={() => setShowResourceForm((value) => !value)}>
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                Add resource
              </Button>
              <Button size="sm" variant="secondary" onClick={() => setShowDependencyForm((value) => !value)}>
                <GitBranch className="h-3.5 w-3.5" aria-hidden="true" />
                Add dependency
              </Button>
            </div>
          }
        >
          {topology.nodes.length === 0 ? (
            <EmptyState
              title="The digital twin has no components yet"
              description="Sync resources from monitoring targets and the service registry, or add a resource by hand. Every simulation runs against this in-memory copy."
              action={
                <Button variant="primary" size="sm" onClick={() => void syncResources()} loading={syncing}>
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  Sync from monitoring
                </Button>
              }
            />
          ) : (
            <TopologyMap topology={topology} selectedId={impact?.target.id ?? null} affectedIds={affectedIds} onSelect={onSelect} />
          )}
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-400">
            <span className="inline-flex items-center gap-1.5">
              <span className="inline-block h-2.5 w-2.5 rounded-sm bg-sky-500" aria-hidden="true" /> Resource
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="inline-block h-2.5 w-2.5 rounded-sm bg-cyan-400" aria-hidden="true" /> Service
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="inline-block h-2.5 w-2.5 rounded-sm bg-rose-400" aria-hidden="true" /> Affected
            </span>
            <span className="inline-flex items-center gap-1.5">
              <svg width="22" height="8" aria-hidden="true">
                <line x1="0" y1="4" x2="22" y2="4" strokeDasharray="4 4" className="stroke-slate-400" strokeWidth="1.2" />
              </svg>
              Sandbox-model edge
            </span>
          </div>

          {showResourceForm ? (
            <div className="mt-4 rounded-lg border border-ink-700/70 bg-ink-900/60 p-3">
              <p className="mb-3 text-xs font-semibold text-slate-200">Add twin resource</p>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                <Field label="Name" htmlFor="twin-res-name">
                  <Input id="twin-res-name" value={name} onChange={(event) => setName(event.target.value)} placeholder="payments-db-01" />
                </Field>
                <Field label="Kind" htmlFor="twin-res-kind">
                  <Select id="twin-res-kind" value={kind} onChange={(event) => setKind(event.target.value)}>
                    {RESOURCE_KINDS.map((item) => (
                      <option key={item} value={item}>
                        {humanize(item)}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="Failure domain" htmlFor="twin-res-domain">
                  <Input id="twin-res-domain" value={failureDomain} onChange={(event) => setFailureDomain(event.target.value)} />
                </Field>
                <Field label="Criticality" htmlFor="twin-res-criticality">
                  <Select id="twin-res-criticality" value={criticality} onChange={(event) => setCriticality(event.target.value)}>
                    {CRITICALITIES.map((item) => (
                      <option key={item} value={item}>
                        {humanize(item)}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="Baseline utilization (%)" htmlFor="twin-res-util">
                  <Input
                    id="twin-res-util"
                    type="number"
                    min={0}
                    max={100}
                    value={utilization}
                    onChange={(event) => setUtilization(event.target.value)}
                  />
                </Field>
                <Field label="Owning service (optional)" htmlFor="twin-res-service">
                  <Select id="twin-res-service" value={serviceId} onChange={(event) => setServiceId(event.target.value)}>
                    <option value="">None</option>
                    {services.map((node) => (
                      <option key={node.id} value={node.ref_id}>
                        {node.name}
                      </option>
                    ))}
                  </Select>
                </Field>
              </div>
              <div className="mt-3 flex flex-wrap gap-2">
                <Button size="sm" variant="primary" onClick={() => void submitResource()} loading={saving}>
                  Save resource
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setShowResourceForm(false)}>
                  Cancel
                </Button>
              </div>
            </div>
          ) : null}

          {showDependencyForm ? (
            <div className="mt-4 rounded-lg border border-ink-700/70 bg-ink-900/60 p-3">
              <p className="mb-3 text-xs font-semibold text-slate-200">Add resource dependency</p>
              <div className="grid gap-3 sm:grid-cols-3">
                <Field label="Source resource" htmlFor="twin-dep-source">
                  <Select id="twin-dep-source" value={sourceId} onChange={(event) => setSourceId(event.target.value)}>
                    <option value="">Select…</option>
                    {resources.map((node) => (
                      <option key={node.id} value={node.id}>
                        {node.name} ({humanize(node.kind)})
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="Type" htmlFor="twin-dep-type">
                  <Select id="twin-dep-type" value={dependencyType} onChange={(event) => setDependencyType(event.target.value)}>
                    {DEPENDENCY_TYPES.map((item) => (
                      <option key={item} value={item}>
                        {humanize(item)}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="Target resource" htmlFor="twin-dep-target">
                  <Select id="twin-dep-target" value={targetId} onChange={(event) => setTargetId(event.target.value)}>
                    <option value="">Select…</option>
                    {resources.map((node) => (
                      <option key={node.id} value={node.id}>
                        {node.name} ({humanize(node.kind)})
                      </option>
                    ))}
                  </Select>
                </Field>
              </div>
              <p className="mt-2 text-[11px] text-slate-400">Source depends on target: if the target fails, impact flows back to the source.</p>
              <div className="mt-3 flex flex-wrap gap-2">
                <Button size="sm" variant="primary" onClick={() => void submitDependency()} loading={saving}>
                  Save dependency
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setShowDependencyForm(false)}>
                  Cancel
                </Button>
              </div>
            </div>
          ) : null}
        </Panel>

        <div className="grid gap-4 md:grid-cols-2">
          <Panel title="Shared dependencies" description="Components several services rely on at once.">
            {topology.shared_dependencies.length === 0 ? (
              <p className="text-xs text-slate-400">No shared dependencies detected in the current twin.</p>
            ) : (
              <ul className="space-y-2">
                {topology.shared_dependencies.slice(0, 6).map((item) => (
                  <li key={item.node_id} className="rounded-lg border border-ink-700/70 bg-ink-900/60 p-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm font-medium text-slate-100">{item.name}</span>
                      <Badge tone={item.risk_score >= 60 ? 'danger' : item.risk_score >= 35 ? 'warning' : 'neutral'}>
                        risk {Math.round(item.risk_score)}
                      </Badge>
                    </div>
                    <p className="mt-1 text-xs text-slate-400">
                      {item.dependent_count} dependent{item.dependent_count === 1 ? '' : 's'} · {item.dependent_services} service
                      {item.dependent_services === 1 ? '' : 's'} · {humanize(item.kind)}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel title="Failure domains" description="Resources that fail together when a zone or rack goes down.">
            {topology.failure_domains.length === 0 ? (
              <p className="text-xs text-slate-400">No failure domains recorded yet.</p>
            ) : (
              <ul className="space-y-2">
                {topology.failure_domains.slice(0, 6).map((item) => (
                  <li key={item.failure_domain} className="rounded-lg border border-ink-700/70 bg-ink-900/60 p-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm font-medium text-slate-100">{item.failure_domain}</span>
                      <div className="flex flex-wrap gap-1.5">
                        <Badge tone="neutral">{item.resource_count} resources</Badge>
                        {item.single_point_of_failure ? <Badge tone="danger">SPOF</Badge> : null}
                      </div>
                    </div>
                    <p className="mt-1 text-xs text-slate-400">
                      {item.linked_services.length > 0
                        ? `Linked services: ${item.linked_services.join(', ')}`
                        : 'No service linked to resources in this domain.'}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel title="Critical paths" description="Highest-weight dependency chains from entry services to infrastructure." className="md:col-span-2">
            {topology.critical_paths.length === 0 ? (
              <p className="text-xs text-slate-400">No multi-hop paths found. Services without resource links still appear as isolated nodes.</p>
            ) : (
              <ul className="space-y-1.5">
                {topology.critical_paths.slice(0, 6).map((path, index) => (
                  <li
                    key={`${path.node_ids.join('-')}-${index}`}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-ink-700/70 bg-ink-900/60 px-2.5 py-2"
                  >
                    <span className="min-w-0 text-xs text-slate-200">{path.names.join(' → ')}</span>
                    <div className="flex shrink-0 gap-1.5">
                      <Badge tone="neutral">{path.hops} hops</Badge>
                      <Badge tone="info">weight {path.weight.toFixed(2)}</Badge>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </div>

        {topology.assumptions.length > 0 ? (
          <details className="rounded-xl border border-ink-700/70 bg-ink-850/60 px-4 py-3 text-xs text-slate-400">
            <summary className="cursor-pointer font-medium text-slate-300">Model assumptions</summary>
            <ul className="mt-2 list-disc space-y-1 pl-4">
              {topology.assumptions.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </details>
        ) : null}
      </div>

      <aside className="min-w-0">
        {impactBusy ? (
          <Panel title="Blast radius">
            <LoadingState label="Calculating impact…" />
          </Panel>
        ) : impact ? (
          <ImpactPanel impact={impact} onClear={onClearImpact} />
        ) : (
          <Panel title="Blast radius preview" description="Select a component in the map.">
            <div className="flex flex-col items-center gap-2 py-6 text-center">
              <Target className="h-6 w-6 text-slate-400" aria-hidden="true" />
              <p className="text-xs leading-relaxed text-slate-400">
                Pick any node to see which services and resources depend on it, the propagation probability per hop, and the
                cascading failure layers.
              </p>
            </div>
          </Panel>
        )}
      </aside>
    </div>
  );
}

function targetChoices(topology: TwinTopology, targetType: string): { value: string; label: string }[] {
  if (targetType === 'failure_domain') {
    return topology.failure_domains.map((item) => ({
      value: item.failure_domain,
      label: `${item.failure_domain} (${item.resource_count} resources)`,
    }));
  }
  return topology.nodes
    .filter((node) => node.type === targetType)
    .map((node) => ({
      value: node.id,
      label: `${node.name} · ${humanize(node.kind)}${node.simulated ? ' · sandbox model' : ''}`,
    }));
}

function paramsToNumbers(params: Record<string, string>): Record<string, number | string> {
  const result: Record<string, number | string> = {};
  Object.entries(params).forEach(([key, value]) => {
    if (value === '') return;
    const numeric = Number(value);
    result[key] = Number.isNaN(numeric) ? value : numeric;
  });
  return result;
}

function paramLabels(fault: FaultCatalogItem): { key: string; label: string; value: string }[] {
  return Object.entries(fault.defaults ?? {}).map(([key, value]) => ({ key, label: humanize(key), value: String(value) }));
}

interface SimulateTabProps {
  topology: TwinTopology;
  catalog: TwinCatalog;
  runs: SimulationRun[];
  onReload: () => Promise<void>;
  onNotice: (message: string) => void;
  onError: (error: ApiError) => void;
}

function SimulateTab({ topology, catalog, runs, onReload, onNotice, onError }: SimulateTabProps) {
  const firstFault = catalog.faults[0];
  const initialDefaults = firstFault ? paramsToNumbers(Object.fromEntries(paramLabels(firstFault).map((p) => [p.key, p.value]))) : {};
  const initialType = firstFault?.target_types[0] ?? 'resource';
  const [faultKind, setFaultKind] = useState(firstFault?.kind ?? '');
  const [targetType, setTargetType] = useState(initialType);
  const [targetId, setTargetId] = useState(() => targetChoices(topology, initialType)[0]?.value ?? '');
  const [params, setParams] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries(initialDefaults).map(([key, value]) => [key, String(value)])),
  );
  const [seed, setSeed] = useState('42');
  const [name, setName] = useState('');
  const [saveScenario, setSaveScenario] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loadingRun, setLoadingRun] = useState<string | null>(null);
  const [result, setResult] = useState<SimulationResult | null>(null);

  const fault = catalog.faults.find((item) => item.kind === faultKind) ?? firstFault;
  const choices = targetChoices(topology, targetType);
  const paramFields = fault ? paramLabels(fault) : [];
  const hasTargets = choices.length > 0;

  function applyFault(kind: string) {
    const next = catalog.faults.find((item) => item.kind === kind);
    if (!next) return;
    setFaultKind(next.kind);
    const nextType = next.target_types[0] ?? 'resource';
    setTargetType(nextType);
    setTargetId(targetChoices(topology, nextType)[0]?.value ?? '');
    setParams(Object.fromEntries(paramLabels(next).map((p) => [p.key, p.value])));
  }

  function applyTargetType(type: string) {
    setTargetType(type);
    setTargetId(targetChoices(topology, type)[0]?.value ?? '');
  }

  async function runSimulation() {
    if (!fault || !targetId) return;
    setBusy(true);
    try {
      const run = await twinApi.runSimulation({
        fault_kind: fault.kind,
        target_type: targetType,
        target_id: targetId,
        parameters: paramsToNumbers(params),
        seed: Number(seed) || 42,
        name: name.trim() || undefined,
        save_as_scenario: saveScenario,
      });
      setResult(run.result);
      onNotice(`Simulation "${run.name}" completed in the sandbox (seed ${run.seed}).`);
      await onReload();
    } catch (caught) {
      onError(toApiError(caught));
    } finally {
      setBusy(false);
    }
  }

  async function openRun(id: string) {
    setLoadingRun(id);
    try {
      const detail = await twinApi.simulation(id);
      setResult(detail.result);
    } catch (caught) {
      onError(toApiError(caught));
    } finally {
      setLoadingRun(null);
    }
  }

  return (
    <div className="space-y-4">
      <Panel
        title="Fault simulation"
        description="Inject one fault into an in-memory copy of the twin. Nothing is sent to real infrastructure."
      >
        {catalog.faults.length === 0 ? (
          <EmptyState title="No faults in the catalog" description="The simulation catalog is empty; check that the backend loaded the fault catalogue." />
        ) : (
          <>
            <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-4">
              <Field label="Fault" htmlFor="sim-fault">
                <Select id="sim-fault" value={faultKind} onChange={(event) => applyFault(event.target.value)}>
                  {catalog.faults.map((item) => (
                    <option key={item.kind} value={item.kind}>
                      {item.label}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Target type" htmlFor="sim-target-type">
                <Select id="sim-target-type" value={targetType} onChange={(event) => applyTargetType(event.target.value)}>
                  {(fault?.target_types ?? []).map((item) => (
                    <option key={item} value={item}>
                      {humanize(item)}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Target" htmlFor="sim-target" hint={hasTargets ? undefined : 'No matching components in the twin yet.'}>
                <Select id="sim-target" value={targetId} onChange={(event) => setTargetId(event.target.value)} disabled={!hasTargets}>
                  {hasTargets ? (
                    choices.map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.label}
                      </option>
                    ))
                  ) : (
                    <option value="">Nothing to target</option>
                  )}
                </Select>
              </Field>
              <Field label="Seed" htmlFor="sim-seed" hint="Same seed and inputs give the same result.">
                <Input id="sim-seed" type="number" value={seed} onChange={(event) => setSeed(event.target.value)} />
              </Field>
            </div>
            {fault ? <p className="mt-2 text-xs text-slate-400">{fault.description}</p> : null}

            {paramFields.length > 0 ? (
              <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {paramFields.map((field) => (
                  <Field key={field.key} label={field.label} htmlFor={`sim-param-${field.key}`}>
                    <Input
                      id={`sim-param-${field.key}`}
                      type="number"
                      value={params[field.key] ?? field.value}
                      onChange={(event) => setParams((current) => ({ ...current, [field.key]: event.target.value }))}
                    />
                  </Field>
                ))}
              </div>
            ) : null}

            <div className="mt-3 grid gap-3 md:grid-cols-2">
              <Field label="Run name (optional)" htmlFor="sim-name">
                <Input id="sim-name" value={name} onChange={(event) => setName(event.target.value)} placeholder="Leave blank for an automatic name" />
              </Field>
              <label className="flex items-start gap-2 pt-6 text-xs text-slate-300">
                <input
                  type="checkbox"
                  className={checkboxClass}
                  checked={saveScenario}
                  onChange={(event) => setSaveScenario(event.target.checked)}
                />
                Save this run as a reusable scenario
              </label>
            </div>

            <div className="mt-4 flex flex-wrap items-center gap-2">
              <Button variant="primary" onClick={() => void runSimulation()} loading={busy} disabled={!targetId}>
                <Play className="h-4 w-4" aria-hidden="true" />
                Run simulation
              </Button>
              {!targetId ? (
                <span className="text-xs text-slate-400">Add or sync components in the Topology tab before running a simulation.</span>
              ) : null}
            </div>
          </>
        )}
      </Panel>

      {result ? <ResultReport result={result} /> : null}

      <Panel title="Simulation history" description="Sandbox runs recorded in the twin, newest first.">
        {runs.length === 0 ? (
          <EmptyState title="No simulations yet" description="Run a fault simulation above or a what-if scenario to start building history." />
        ) : (
          <ul className="space-y-1.5">
            {runs.map((run) => (
              <li key={run.id}>
                <button
                  type="button"
                  onClick={() => void openRun(run.id)}
                  className="flex w-full flex-wrap items-center justify-between gap-2 rounded-lg border border-ink-700/70 bg-ink-900/60 px-3 py-2 text-left transition hover:border-sky-400/40 hover:bg-ink-800/70"
                >
                  <span className="min-w-0">
                    <span className="block truncate text-sm text-slate-100">{run.name}</span>
                    <span className="block text-[11px] text-slate-400">
                      {humanize(run.category)} · {humanize(run.fault_kind)} · seed {run.seed} · {formatRelative(run.created_at)}
                    </span>
                  </span>
                  <span className="flex shrink-0 items-center gap-1.5">
                    <Badge tone="warning">Simulated</Badge>
                    {loadingRun === run.id ? <span className="text-[11px] text-slate-400">Loading…</span> : null}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}

interface WhatIfTabProps {
  topology: TwinTopology;
  catalog: TwinCatalog;
  onReload: () => Promise<void>;
  onNotice: (message: string) => void;
  onError: (error: ApiError) => void;
}

function WhatIfTab({ topology, catalog, onReload, onNotice, onError }: WhatIfTabProps) {
  const [templateBusy, setTemplateBusy] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<WhatIfResult | null>(null);
  const [faultKind, setFaultKind] = useState(catalog.faults[0]?.kind ?? '');
  const [targetType, setTargetType] = useState(catalog.faults[0]?.target_types[0] ?? 'resource');
  const [targetId, setTargetId] = useState(() => targetChoices(topology, catalog.faults[0]?.target_types[0] ?? 'resource')[0]?.value ?? '');
  const [params, setParams] = useState<Record<string, string>>(() =>
    Object.fromEntries((catalog.faults[0] ? paramLabels(catalog.faults[0]) : []).map((p) => [p.key, p.value])),
  );
  const [seed, setSeed] = useState('42');

  const templates = catalog.what_if_templates.filter((item) => item.key !== 'custom');
  const fault = catalog.faults.find((item) => item.kind === faultKind) ?? catalog.faults[0];
  const choices = targetChoices(topology, targetType);

  function applyFault(kind: string) {
    const next = catalog.faults.find((item) => item.kind === kind);
    if (!next) return;
    setFaultKind(next.kind);
    const nextType = next.target_types[0] ?? 'resource';
    setTargetType(nextType);
    setTargetId(targetChoices(topology, nextType)[0]?.value ?? '');
    setParams(Object.fromEntries(paramLabels(next).map((p) => [p.key, p.value])));
  }

  async function runTemplate(key: string) {
    setTemplateBusy(key);
    try {
      const outcome = await twinApi.whatIf({ template: key, seed: Number(seed) || 42 });
      setResult(outcome);
      onNotice(`What-if scenario stored (${outcome.saved ? 'saved to history' : 'not saved'}).`);
      await onReload();
    } catch (caught) {
      onError(toApiError(caught));
    } finally {
      setTemplateBusy(null);
    }
  }

  async function runCustom() {
    if (!fault || !targetId) return;
    setBusy(true);
    try {
      const outcome = await twinApi.whatIf({
        template: 'custom',
        fault_kind: fault.kind,
        target_type: targetType,
        target_id: targetId,
        parameters: paramsToNumbers(params),
        seed: Number(seed) || 42,
      });
      setResult(outcome);
      onNotice('Custom what-if scenario completed in the sandbox.');
      await onReload();
    } catch (caught) {
      onError(toApiError(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <Panel
        title="What-if templates"
        description="One-tap scenarios that pick a sensible target from the current twin."
      >
        {templates.length === 0 ? (
          <EmptyState title="No templates available" description="Use the custom what-if form below to define a scenario." />
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {templates.map((template) => (
              <div key={template.key} className="flex flex-col justify-between gap-3 rounded-lg border border-ink-700/70 bg-ink-900/60 p-3">
                <div>
                  <p className="text-sm font-semibold text-slate-100">{template.label}</p>
                  <p className="mt-1 text-xs leading-relaxed text-slate-400">{template.question}</p>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <Badge tone="neutral">{humanize(template.fault_kind ?? 'custom')}</Badge>
                  <Button size="sm" variant="secondary" onClick={() => void runTemplate(template.key)} loading={templateBusy === template.key} disabled={templateBusy !== null && templateBusy !== template.key}>
                    <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                    Run what-if
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}
      </Panel>

      <Panel title="Custom what-if" description="Choose any fault, target and parameters from the catalog.">
        <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-4">
          <Field label="Fault" htmlFor="wi-fault">
            <Select id="wi-fault" value={faultKind} onChange={(event) => applyFault(event.target.value)}>
              {catalog.faults.map((item) => (
                <option key={item.kind} value={item.kind}>
                  {item.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Target type" htmlFor="wi-target-type">
            <Select
              id="wi-target-type"
              value={targetType}
              onChange={(event) => {
                const nextType = event.target.value;
                setTargetType(nextType);
                setTargetId(targetChoices(topology, nextType)[0]?.value ?? '');
              }}
            >
              {(fault?.target_types ?? []).map((item) => (
                <option key={item} value={item}>
                  {humanize(item)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Target" htmlFor="wi-target">
            <Select id="wi-target" value={targetId} onChange={(event) => setTargetId(event.target.value)} disabled={choices.length === 0}>
              {choices.length === 0 ? (
                <option value="">Nothing to target</option>
              ) : (
                choices.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))
              )}
            </Select>
          </Field>
          <Field label="Seed" htmlFor="wi-seed">
            <Input id="wi-seed" type="number" value={seed} onChange={(event) => setSeed(event.target.value)} />
          </Field>
        </div>
        {fault ? (
          <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {paramLabels(fault).map((field) => (
              <Field key={field.key} label={field.label} htmlFor={`wi-param-${field.key}`}>
                <Input
                  id={`wi-param-${field.key}`}
                  type="number"
                  value={params[field.key] ?? field.value}
                  onChange={(event) => setParams((current) => ({ ...current, [field.key]: event.target.value }))}
                />
              </Field>
            ))}
          </div>
        ) : null}
        <div className="mt-4">
          <Button variant="primary" onClick={() => void runCustom()} loading={busy} disabled={!targetId}>
            <Sparkles className="h-4 w-4" aria-hidden="true" />
            Run custom what-if
          </Button>
        </div>
      </Panel>

      {result ? (
        <div className="space-y-3">
          <Panel title={result.question} description="Resolved scenario from the what-if engine.">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone="warning">Simulated</Badge>
              <Badge tone="neutral">Template: {humanize(result.template)}</Badge>
              <Badge tone="neutral">{result.saved ? 'Saved to history' : 'Not saved'}</Badge>
            </div>
          </Panel>
          <ResultReport result={result} />
        </div>
      ) : null}
    </div>
  );
}

const ALL_ACTION_LABELS: Record<string, string> = {
  restart_service: 'Restart service',
  restart_container: 'Restart container',
  scale_service: 'Scale service',
  clear_temp_cache: 'Clear temp cache',
  rotate_service: 'Rotate service instance',
  restore_config: 'Restore configuration',
  apply_config_change: 'Apply config change',
};

interface RemediationTabProps {
  topology: TwinTopology;
  catalog: TwinCatalog;
  onNotice: (message: string) => void;
  onError: (error: ApiError) => void;
}

function RemediationTab({ topology, catalog, onNotice, onError }: RemediationTabProps) {
  const services = useMemo(() => topology.nodes.filter((node) => node.type === 'service'), [topology.nodes]);
  const [faultKind, setFaultKind] = useState(catalog.faults[0]?.kind ?? '');
  const [targetType, setTargetType] = useState(catalog.faults[0]?.target_types[0] ?? 'service');
  const [targetId, setTargetId] = useState(() => targetChoices(topology, catalog.faults[0]?.target_types[0] ?? 'service')[0]?.value ?? '');
  const [seed, setSeed] = useState('42');
  const [label, setLabel] = useState('Custom plan');
  const [actions, setActions] = useState<{ action_type: string; targetId: string }[]>([
    { action_type: 'restart_service', targetId: services[0]?.id ?? '' },
  ]);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<RemediationComparison | null>(null);

  const fault = catalog.faults.find((item) => item.kind === faultKind) ?? catalog.faults[0];
  const choices = targetChoices(topology, targetType);
  const nodeChoices = topology.nodes.map((node) => ({
    value: node.id,
    label: `${node.name} · ${humanize(node.kind)} (${node.type})`,
  }));

  function applyFault(kind: string) {
    const next = catalog.faults.find((item) => item.kind === kind);
    if (!next) return;
    setFaultKind(next.kind);
    const nextType = next.target_types[0] ?? 'service';
    setTargetType(nextType);
    setTargetId(targetChoices(topology, nextType)[0]?.value ?? '');
  }

  function updateAction(index: number, patch: Partial<{ action_type: string; targetId: string }>) {
    setActions((current) => current.map((item, i) => (i === index ? { ...item, ...patch } : item)));
  }

  async function compare() {
    if (!fault || !targetId) return;
    const payloadActions = actions
      .map((item) => {
        const node = topology.nodes.find((candidate) => candidate.id === item.targetId);
        if (!node) return null;
        return {
          action_type: item.action_type,
          target_service_id: node.type === 'service' ? node.ref_id : null,
          target_resource_id: node.type === 'resource' ? node.ref_id : null,
          parameters: {},
        };
      })
      .filter((item): item is NonNullable<typeof item> => item !== null);
    if (payloadActions.length === 0) {
      onError(toApiError(new Error('Add at least one action with a target.')));
      return;
    }
    setBusy(true);
    try {
      const outcome = await twinApi.compareRemediation({
        actions: payloadActions,
        label: label.trim() || 'Custom plan',
        fault_kind: fault.kind,
        target_type: targetType,
        target_id: targetId,
        seed: Number(seed) || 42,
      });
      setResult(outcome);
      onNotice(`Compared ${outcome.plans.length} candidate plan${outcome.plans.length === 1 ? '' : 's'} in the sandbox.`);
    } catch (caught) {
      onError(toApiError(caught));
    } finally {
      setBusy(false);
    }
  }

  const rankOf = new Map((result?.ranking ?? []).map((key, index) => [key, index + 1]));

  return (
    <div className="space-y-4">
      <Panel
        title="Compare remediation plans"
        description="Simulate candidate plans against the same injected fault and rank them. No real action is executed."
      >
        <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-4">
          <Field label="Injected fault" htmlFor="rem-fault">
            <Select id="rem-fault" value={faultKind} onChange={(event) => applyFault(event.target.value)}>
              {catalog.faults.map((item) => (
                <option key={item.kind} value={item.kind}>
                  {item.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Target type" htmlFor="rem-target-type">
            <Select
              id="rem-target-type"
              value={targetType}
              onChange={(event) => {
                const nextType = event.target.value;
                setTargetType(nextType);
                setTargetId(targetChoices(topology, nextType)[0]?.value ?? '');
              }}
            >
              {(fault?.target_types ?? []).map((item) => (
                <option key={item} value={item}>
                  {humanize(item)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Fault target" htmlFor="rem-target">
            <Select id="rem-target" value={targetId} onChange={(event) => setTargetId(event.target.value)} disabled={choices.length === 0}>
              {choices.length === 0 ? (
                <option value="">Nothing to target</option>
              ) : (
                choices.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))
              )}
            </Select>
          </Field>
          <Field label="Seed" htmlFor="rem-seed">
            <Input id="rem-seed" type="number" value={seed} onChange={(event) => setSeed(event.target.value)} />
          </Field>
        </div>

        <div className="mt-4 rounded-lg border border-ink-700/70 bg-ink-900/60 p-3">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <Field label="Plan label" htmlFor="rem-label" className="min-w-[12rem] flex-1">
              <Input id="rem-label" value={label} onChange={(event) => setLabel(event.target.value)} />
            </Field>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => setActions((current) => [...current, { action_type: 'restart_service', targetId: nodeChoices[0]?.value ?? '' }])}
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              Add action
            </Button>
          </div>
          <p className="mb-2 mt-3 text-xs font-semibold text-slate-200">Plan actions (run in order)</p>
          <div className="space-y-2">
            {actions.map((action, index) => (
              <div key={index} className="flex flex-wrap items-end gap-2">
                <span className="mb-2 w-5 shrink-0 text-xs text-slate-400">{index + 1}.</span>
                <Field label="Action" htmlFor={`rem-action-type-${index}`} className="min-w-[10rem] flex-1">
                  <Select
                    id={`rem-action-type-${index}`}
                    value={action.action_type}
                    onChange={(event) => updateAction(index, { action_type: event.target.value })}
                  >
                    {REMEDIATION_ACTIONS.map((item) => (
                      <option key={item} value={item}>
                        {ALL_ACTION_LABELS[item] ?? humanize(item)}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="Target" htmlFor={`rem-action-target-${index}`} className="min-w-[12rem] flex-[2]">
                  <Select
                    id={`rem-action-target-${index}`}
                    value={action.targetId}
                    onChange={(event) => updateAction(index, { targetId: event.target.value })}
                  >
                    <option value="">Select…</option>
                    {nodeChoices.map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.label}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setActions((current) => current.filter((_, i) => i !== index))}
                  disabled={actions.length <= 1}
                  aria-label={`Remove action ${index + 1}`}
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                </Button>
              </div>
            ))}
          </div>
        </div>

        <div className="mt-4">
          <Button variant="primary" onClick={() => void compare()} loading={busy} disabled={!targetId || actions.length === 0}>
            <Wrench className="h-4 w-4" aria-hidden="true" />
            Compare plans
          </Button>
        </div>
      </Panel>

      {result ? (
        <div className="space-y-4">
          <Notice tone="warning">
            <span className="mb-1 block font-semibold">Simulated comparison — sandbox only</span>
            <span className="flex flex-wrap items-center gap-2">
              <Badge tone="warning">Simulated</Badge>
              <span>{result.disclaimer}</span>
            </span>
          </Notice>

          <div className="rounded-xl border border-emerald-500/35 bg-emerald-500/5 p-4">
            <p className="text-xs uppercase tracking-wide text-emerald-300">Recommended plan</p>
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <h3 className="text-base font-semibold text-slate-50">{result.recommendation.plan_label}</h3>
              <Badge tone="success">Score {result.recommendation.score.toFixed(1)}</Badge>
              <Badge tone="neutral">Fault: {humanize(result.scenario.fault_kind)} on {result.scenario.target_name}</Badge>
            </div>
            <p className="mt-2 text-sm leading-relaxed text-slate-200">{result.recommendation.reason}</p>
          </div>

          <Panel title="Baseline (no remediation)" description="Impact of leaving the fault in place until it clears on its own.">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <Stat label="Impact score" value={`${result.baseline.impact.score}/100`} />
              <Stat label="Affected services" value={result.baseline.affected_services.length} />
              <Stat label="Est. availability" value={pct(result.baseline.availability_percent, 1)} />
              <Stat label="Est. resolve" value={minutesLabel(result.baseline.time_to_resolve_minutes)} />
            </div>
            <p className="mt-3 text-xs leading-relaxed text-slate-400">{result.baseline.summary}</p>
          </Panel>

          <div className="grid gap-4 lg:grid-cols-2">
            {result.plans.map((plan) => {
              const recommended = plan.key === result.recommendation.plan_key;
              return (
                <div
                  key={plan.key}
                  className={cx(
                    'rounded-xl border bg-ink-850/70 p-4',
                    recommended ? 'border-emerald-500/50' : 'border-ink-700/70',
                  )}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold text-slate-50">{plan.label}</span>
                      <Badge tone="neutral">#{rankOf.get(plan.key) ?? '—'} ranked</Badge>
                      {recommended ? <Badge tone="success">Recommended</Badge> : null}
                    </div>
                    <Badge tone={plan.score >= 70 ? 'success' : plan.score >= 40 ? 'warning' : 'danger'}>
                      Score {plan.score.toFixed(1)}
                    </Badge>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    <Badge tone={plan.resolves_fault ? 'success' : 'danger'}>
                      {plan.resolves_fault ? 'Resolves fault' : 'Does not resolve'}
                    </Badge>
                    <Badge tone={plan.remediation_success ? 'success' : 'warning'}>
                      {plan.remediation_success ? 'Success' : 'Not verified'}
                    </Badge>
                    <Badge tone={plan.recovery_verified ? 'success' : 'warning'}>
                      {plan.recovery_verified ? 'Recovery verified' : 'Recovery unverified'}
                    </Badge>
                    <Badge tone={plan.rollback.reversible ? 'info' : 'warning'}>
                      {plan.rollback.reversible ? 'Reversible' : 'Hard to reverse'}
                    </Badge>
                  </div>
                  <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
                    <Stat label="Resolve time" value={minutesLabel(plan.time_to_resolve_minutes)} />
                    <Stat label="Availability" value={pct(plan.expected_availability_percent, 1)} />
                    <Stat
                      label="vs baseline"
                      value={`${plan.availability_improvement_percent >= 0 ? '+' : ''}${plan.availability_improvement_percent.toFixed(1)} pts`}
                    />
                    <Stat label="Transient downtime" value={`${plan.transient_downtime_minutes} min`} />
                    <Stat label="Data-loss potential" value={humanize(plan.rollback.data_loss_potential)} />
                    <Stat label="Rollback downtime" value={`${plan.rollback.rollback_downtime_minutes} min`} />
                  </div>
                  <p className="mb-1 mt-3 text-xs font-medium uppercase tracking-wide text-slate-400">Actions</p>
                  <ol className="space-y-1 text-xs text-slate-200">
                    {plan.actions.map((action, index) => (
                      <li key={`${plan.key}-${index}`} className="flex flex-wrap items-center gap-2">
                        <span>{index + 1}.</span>
                        <span>{ALL_ACTION_LABELS[action.action_type] ?? humanize(action.action_type)}</span>
                        <span className="text-slate-400">on {action.target_name ?? action.target ?? 'unknown target'}</span>
                        {action.supported === false ? <Badge tone="warning">unsupported</Badge> : null}
                      </li>
                    ))}
                  </ol>
                  {plan.services_temporarily_affected.length > 0 ? (
                    <p className="mt-2 text-xs text-slate-400">
                      Temporarily affects: {plan.services_temporarily_affected.join(', ')}
                    </p>
                  ) : null}
                  {plan.risks.length > 0 ? (
                    <ul className="mt-2 space-y-1 text-xs text-amber-200/90">
                      {plan.risks.map((risk) => (
                        <li key={risk}>• {risk}</li>
                      ))}
                    </ul>
                  ) : null}
                </div>
              );
            })}
          </div>

          {result.assumptions.length > 0 ? (
            <details className="rounded-lg border border-ink-700/70 bg-ink-900/50 p-3">
              <summary className="cursor-pointer text-sm font-medium text-slate-200">
                Comparison assumptions ({result.assumptions.length})
              </summary>
              <ul className="mt-2 space-y-1 text-xs text-slate-400">
                {result.assumptions.map((item) => (
                  <li key={item}>• {item}</li>
                ))}
              </ul>
            </details>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

interface CapacityTabProps {
  topology: TwinTopology;
  onError: (error: ApiError) => void;
}

function CapacityTab({ topology, onError }: CapacityTabProps) {
  const [growth, setGrowth] = useState('25');
  const [horizon, setHorizon] = useState('30');
  const [extraCpu, setExtraCpu] = useState('0');
  const [extraMemory, setExtraMemory] = useState('0');
  const [report, setReport] = useState<CapacityReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);

  const load = useCallback(async () => {
    setBusy(true);
    try {
      const next = await twinApi.capacity({
        growth_percent: Number(growth) || 0,
        horizon_days: Number(horizon) || 30,
        additional_cpu_percent: Number(extraCpu) || 0,
        additional_memory_percent: Number(extraMemory) || 0,
      });
      setReport(next);
      setLoaded(true);
    } catch (caught) {
      onError(toApiError(caught));
    } finally {
      setBusy(false);
    }
  }, [growth, horizon, extraCpu, extraMemory, onError]);

  useEffect(() => {
    if (!loaded) void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loaded]);

  const summary = report?.summary;

  return (
    <div className="space-y-4">
      <Panel
        title="Capacity planning"
        description="Project utilization forward from telemetry history and baseline values. Estimates are advisory."
      >
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <Field label="Growth per horizon (%)" htmlFor="cap-growth">
            <Input id="cap-growth" type="number" value={growth} onChange={(event) => setGrowth(event.target.value)} />
          </Field>
          <Field label="Horizon" htmlFor="cap-horizon">
            <Select id="cap-horizon" value={horizon} onChange={(event) => setHorizon(event.target.value)}>
              <option value="7">7 days</option>
              <option value="30">30 days</option>
              <option value="90">90 days</option>
              <option value="180">180 days</option>
            </Select>
          </Field>
          <Field label="Extra CPU load (%)" htmlFor="cap-cpu">
            <Input id="cap-cpu" type="number" value={extraCpu} onChange={(event) => setExtraCpu(event.target.value)} />
          </Field>
          <Field label="Extra memory load (%)" htmlFor="cap-mem">
            <Input id="cap-mem" type="number" value={extraMemory} onChange={(event) => setExtraMemory(event.target.value)} />
          </Field>
          <div className="flex items-end">
            <Button variant="primary" onClick={() => void load()} loading={busy} className="w-full">
              <Gauge className="h-4 w-4" aria-hidden="true" />
              Recalculate
            </Button>
          </div>
        </div>
        <p className="mt-2 text-xs text-slate-400">
          Applies extra load to CPU and memory entries ({topology.summary.resources} resources in the twin). Sandbox-model resources are
          shown separately and never mixed into production bottlenecks.
        </p>
      </Panel>

      {report && summary ? (
        <>
          <Notice tone="info">
            <span className="mb-1 block font-semibold">Advisory estimate</span>
            {report.advisory
              ? 'Capacity projections are advisory estimates built from telemetry history where available and baseline configuration otherwise.'
              : 'Capacity report generated from the current twin.'}
          </Notice>

          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
            <Stat label="Assessed" value={summary.assessed} />
            <Stat label="Healthy" value={summary.healthy} />
            <Stat label="Watch" value={summary.watch} />
            <Stat label="Bottleneck" value={summary.bottleneck} />
            <Stat label="Critical" value={summary.critical} />
            <Stat label="Telemetry-backed" value={summary.telemetry_backed} hint={`of ${summary.assessed}`} />
            <Stat label="Lowest headroom" value={pct(summary.lowest_headroom_percent, 1)} />
          </div>

          {report.bottlenecks.length > 0 || report.recommendations.length > 0 ? (
            <Panel title="Bottlenecks & recommendations">
              {report.bottlenecks.length > 0 ? (
                <ul className="space-y-1.5">
                  {report.bottlenecks.map((entry) => (
                    <li key={entry.node_id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-ink-700/70 bg-ink-900/60 px-3 py-2">
                      <span className="text-sm text-slate-100">
                        {entry.name} <span className="text-slate-400">· {entry.label ?? humanize(entry.metric)}</span>
                      </span>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge tone="neutral">projected {pct(entry.projected_utilization, 1)}</Badge>
                        <Badge tone={toneFor(entry.status)}>{humanize(entry.status)}</Badge>
                        {entry.eta_days !== null ? <Badge tone="neutral">~{Math.round(entry.eta_days)} d to threshold</Badge> : null}
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-sm text-slate-400">No bottlenecks at the current growth and horizon.</p>
              )}
              {report.recommendations.length > 0 ? (
                <ul className="mt-3 space-y-1 text-xs text-slate-300">
                  {report.recommendations.map((item) => (
                    <li key={item}>• {item}</li>
                  ))}
                </ul>
              ) : null}
            </Panel>
          ) : null}

          <Panel
            title="Entries"
            description={`Projected over ${report.horizon_days} days at ${report.growth_percent}% growth. Telemetry-backed entries use observed samples.`}
          >
            {report.entries.length === 0 ? (
              <EmptyState title="Nothing to assess" description="Add resources with CPU, memory or storage metrics to the twin." />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[46rem] text-left text-xs">
                  <thead className="text-[11px] uppercase tracking-wide text-slate-400">
                    <tr className="border-b border-ink-700/70">
                      <th className="py-2 pr-3 font-medium">Component</th>
                      <th className="py-2 pr-3 font-medium">Metric</th>
                      <th className="py-2 pr-3 font-medium">Source</th>
                      <th className="py-2 pr-3 text-right font-medium">Current</th>
                      <th className="py-2 pr-3 text-right font-medium">Projected</th>
                      <th className="py-2 pr-3 text-right font-medium">Headroom</th>
                      <th className="py-2 pr-3 font-medium">Status</th>
                      <th className="py-2 pr-3 text-right font-medium">ETA</th>
                      <th className="py-2 text-right font-medium">Confidence</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.entries.map((entry) => (
                      <tr key={entry.node_id} className="border-b border-ink-800/70 last:border-b-0">
                        <td className="py-2 pr-3">
                          <span className="block font-medium text-slate-100">{entry.name}</span>
                          {entry.service ? <span className="block text-[11px] text-slate-400">{entry.service}</span> : null}
                        </td>
                        <td className="py-2 pr-3 text-slate-300">{entry.label ?? humanize(entry.metric)}</td>
                        <td className="py-2 pr-3 text-slate-400">{humanize(entry.source)}</td>
                        <td className="py-2 pr-3 text-right tabular-nums text-slate-200">{pct(entry.current_utilization, 1)}</td>
                        <td className="py-2 pr-3 text-right tabular-nums text-slate-100">{pct(entry.projected_utilization, 1)}</td>
                        <td className="py-2 pr-3 text-right tabular-nums text-slate-200">{pct(entry.headroom_percent, 1)}</td>
                        <td className="py-2 pr-3">
                          <Badge tone={toneFor(entry.status)}>{humanize(entry.status)}</Badge>
                        </td>
                        <td className="py-2 pr-3 text-right tabular-nums text-slate-300">
                          {entry.eta_days !== null ? `${Math.round(entry.eta_days)} d` : '—'}
                        </td>
                        <td className="py-2 text-right tabular-nums text-slate-300">{pct(entry.confidence * 100, 0)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {report.simulated_entries.length > 0 ? (
              <div className="mt-4">
                <p className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-400">
                  Sandbox-model resources ({report.simulated_entries.length}) — excluded from production bottlenecks
                </p>
                <ul className="space-y-1.5">
                  {report.simulated_entries.map((entry) => (
                    <li key={entry.node_id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/25 bg-amber-500/5 px-3 py-2 text-xs">
                      <span className="text-slate-100">
                        {entry.name} <span className="text-slate-400">· {entry.label ?? humanize(entry.metric)}</span>
                      </span>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge tone="warning">Sandbox model</Badge>
                        <Badge tone="neutral">projected {pct(entry.projected_utilization, 1)}</Badge>
                        <Badge tone={toneFor(entry.status)}>{humanize(entry.status)}</Badge>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </Panel>

          {report.assumptions.length > 0 ? (
            <details className="rounded-lg border border-ink-700/70 bg-ink-900/50 p-3">
              <summary className="cursor-pointer text-sm font-medium text-slate-200">
                Capacity assumptions ({report.assumptions.length})
              </summary>
              <ul className="mt-2 space-y-1 text-xs text-slate-400">
                {report.assumptions.map((item) => (
                  <li key={item}>• {item}</li>
                ))}
              </ul>
            </details>
          ) : null}
        </>
      ) : busy ? (
        <LoadingState label="Building capacity projection…" />
      ) : (
        <EmptyState title="No capacity report yet" description="Press Recalculate to project utilization across the twin." />
      )}
    </div>
  );
}

interface EvaluationTabProps {
  onNotice: (message: string) => void;
  onError: (error: ApiError) => void;
  onReload: () => Promise<void>;
}

function EvaluationTab({ onNotice, onError, onReload }: EvaluationTabProps) {
  const [result, setResult] = useState<EvaluationRunResult | null>(null);
  const [rows, setRows] = useState<EvaluationRow[]>([]);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  const loadRows = useCallback(async () => {
    try {
      const next = await twinApi.evaluations(20);
      setRows(next);
    } catch (caught) {
      onError(toApiError(caught));
    } finally {
      setLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    void loadRows();
  }, [loadRows]);

  async function runEvaluation() {
    setBusy(true);
    try {
      const outcome = await twinApi.runEvaluation(42);
      setResult(outcome);
      onNotice(`Evaluation suite "${outcome.suite}" finished: ${outcome.aggregate.passed}/${outcome.aggregate.scenario_count} scenarios passed.`);
      await loadRows();
      await onReload();
    } catch (caught) {
      onError(toApiError(caught));
    } finally {
      setBusy(false);
    }
  }

  const aggregate = result?.aggregate;

  return (
    <div className="space-y-4">
      <Panel
        title="Sandbox evaluation harness"
        description="Replays outage scenarios against the fixture twin and scores detection, correlation, root-cause ranking, blast radius and remediation."
        actions={
          <Button variant="primary" size="sm" onClick={() => void runEvaluation()} loading={busy}>
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            Run evaluation suite
          </Button>
        }
      >
        <Notice tone="warning">
          <span className="flex flex-wrap items-center gap-2">
            <Badge tone="warning">Simulated</Badge>
            <span>
              Evaluation metrics come from the sandbox fixture and are stored separately from production metrics
              (production_metrics = false).
            </span>
          </span>
        </Notice>
        {result ? (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Badge tone="neutral">Suite: {result.suite}</Badge>
            <Badge tone="neutral">Seed {result.seed}</Badge>
            <Badge tone={aggregate && aggregate.failed === 0 ? 'success' : 'danger'}>
              {aggregate ? `${aggregate.passed}/${aggregate.scenario_count} passed` : ''}
            </Badge>
            {result.persisted ? <Badge tone="neutral">Stored ({result.evaluation_ids?.length ?? 0} rows)</Badge> : null}
          </div>
        ) : null}
      </Panel>

      {aggregate ? (
        <>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
            <Stat label="Passed" value={`${aggregate.passed}/${aggregate.scenario_count}`} hint={`${aggregate.failed} failed`} />
            <Stat label="Detection" value={pct(aggregate.detection_accuracy * 100, 0)} />
            <Stat label="Correlation" value={pct(aggregate.correlation_accuracy * 100, 0)} />
            <Stat label="Root cause top-1" value={pct(aggregate.root_cause_top1_accuracy * 100, 0)} />
            <Stat label="Blast radius" value={pct(aggregate.blast_radius_accuracy * 100, 0)} />
            <Stat label="Remediation" value={pct(aggregate.remediation_success_rate * 100, 0)} />
            <Stat label="Recovery checks" value={pct(aggregate.recovery_verification_rate * 100, 0)} />
            <Stat label="Mean resolve" value={`${Math.round(aggregate.mean_time_to_resolve_seconds)} s`} hint={`detect ${Math.round(aggregate.mean_time_to_detect_seconds)} s`} />
          </div>

          <Panel title="Scenario results" description="Each scenario replays an expected outage against the fixture topology.">
            <div className="space-y-3">
              {result.scenarios.map((scenario) => {
                const metrics = scenario.metrics;
                return (
                  <div
                    key={scenario.scenario_key}
                    className={cx(
                      'rounded-xl border p-3',
                      scenario.passed ? 'border-emerald-500/30 bg-emerald-500/[0.04]' : 'border-rose-500/35 bg-rose-500/[0.05]',
                    )}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        {scenario.passed ? (
                          <CheckCircle2 className="h-4 w-4 text-emerald-400" aria-hidden="true" />
                        ) : (
                          <XCircle className="h-4 w-4 text-rose-400" aria-hidden="true" />
                        )}
                        <span className="text-sm font-semibold text-slate-50">{scenario.name}</span>
                        <Badge tone={scenario.passed ? 'success' : 'danger'}>{scenario.passed ? 'Passed' : 'Failed'}</Badge>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        <Badge tone="neutral">Root cause rank {metrics.root_cause_rank ?? '—'}</Badge>
                        <Badge tone="neutral">Blast F1 {pct(metrics.blast_radius_f1 * 100, 0)}</Badge>
                        <Badge tone="neutral">Detect {metrics.time_to_detect_seconds ?? 0} s</Badge>
                        <Badge tone="neutral">Resolve {metrics.time_to_resolve_seconds} s</Badge>
                      </div>
                    </div>
                    <div className="mt-2 grid gap-x-6 gap-y-1 text-xs text-slate-300 sm:grid-cols-2">
                      <p>
                        <span className="text-slate-400">Expected services:</span> {scenario.expected.affected_services.join(', ') || '—'}
                      </p>
                      <p>
                        <span className="text-slate-400">Observed services:</span> {scenario.observed.affected_services.join(', ') || '—'}
                      </p>
                      <p>
                        <span className="text-slate-400">Detection:</span> {pct(metrics.detection_accuracy * 100, 0)} · false alerts {metrics.false_alerts}
                      </p>
                      <p>
                        <span className="text-slate-400">Correlation:</span> {pct(metrics.correlation_accuracy * 100, 0)} · clusters {metrics.correlation_clusters}
                      </p>
                      <p>
                        <span className="text-slate-400">Remediation:</span>{' '}
                        {metrics.remediation_success ? 'succeeded' : 'not applicable / failed'} · recovery{' '}
                        {metrics.recovery_verified ? 'verified' : 'unverified'}
                      </p>
                      <p>
                        <span className="text-slate-400">Baseline resolve:</span> {metrics.baseline_time_to_resolve_seconds} s
                      </p>
                    </div>
                    <p className="mt-2 text-xs leading-relaxed text-slate-400">{scenario.observed.summary}</p>
                  </div>
                );
              })}
            </div>
          </Panel>
        </>
      ) : null}

      <Panel title="Stored evaluations" description="Sandbox evaluation rows saved to the database.">
        {loading ? (
          <LoadingState label="Loading evaluations…" />
        ) : rows.length === 0 ? (
          <EmptyState
            title="No evaluations stored yet"
            description="Run the evaluation suite to score the fixture scenarios and store the results separately from production metrics."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[42rem] text-left text-xs">
              <thead className="text-[11px] uppercase tracking-wide text-slate-400">
                <tr className="border-b border-ink-700/70">
                  <th className="py-2 pr-3 font-medium">Scenario</th>
                  <th className="py-2 pr-3 font-medium">Suite</th>
                  <th className="py-2 pr-3 text-right font-medium">Seed</th>
                  <th className="py-2 pr-3 font-medium">Result</th>
                  <th className="py-2 pr-3 text-right font-medium">Blast F1</th>
                  <th className="py-2 font-medium">Recorded</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id} className="border-b border-ink-800/70 last:border-b-0">
                    <td className="py-2 pr-3">
                      <span className="block font-medium text-slate-100">{row.name}</span>
                      <span className="block text-[11px] text-slate-400">{humanize(row.scenario_key)}</span>
                    </td>
                    <td className="py-2 pr-3 text-slate-300">
                      {row.suite}
                      <span className="block text-[11px] text-slate-400">production metrics: {row.production_metrics ? 'yes' : 'no'}</span>
                    </td>
                    <td className="py-2 pr-3 text-right tabular-nums text-slate-300">{row.seed}</td>
                    <td className="py-2 pr-3">
                      <Badge tone={row.passed ? 'success' : 'danger'}>{row.passed ? 'Passed' : 'Failed'}</Badge>
                    </td>
                    <td className="py-2 pr-3 text-right tabular-nums text-slate-300">{pct(row.metrics.blast_radius_f1 * 100, 0)}</td>
                    <td className="py-2 text-slate-400" title={formatDateTime(row.created_at)}>
                      {formatRelative(row.created_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  );
}

export default function SimulationLabPage() {
  const [tab, setTab] = useState<TabKey>('topology');
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [impact, setImpact] = useState<TwinImpact | null>(null);
  const [impactBusy, setImpactBusy] = useState(false);

  const bootstrap = useResource<Bootstrap>(async () => {
    const [overview, topology, catalog, runs, resources, dependencies] = await Promise.all([
      twinApi.overview(),
      twinApi.topology(),
      twinApi.catalog(),
      twinApi.simulations(undefined, 25),
      twinApi.resources(),
      twinApi.dependencies(),
    ]);
    return { overview, topology, catalog, runs, resources, dependencies };
  }, []);

  const data = bootstrap.data;

  const reloadSilent = useCallback(async () => {
    await bootstrap.reload({ silent: true });
  }, [bootstrap]);

  const reportError = useCallback((error: ApiError) => {
    setActionError(error);
  }, []);

  const notify = useCallback((message: string) => {
    setNotice(message);
    setActionError(null);
  }, []);

  const selectNode = useCallback(async (node: TwinNodeItem) => {
    setImpactBusy(true);
    setActionError(null);
    try {
      const result = await twinApi.impact(node.id, node.type);
      setImpact(result);
    } catch (caught) {
      setActionError(toApiError(caught));
    } finally {
      setImpactBusy(false);
    }
  }, []);

  if (bootstrap.loading && !data) {
    return <LoadingState label="Loading simulation lab…" />;
  }

  if (bootstrap.error && !data) {
    return (
      <div className="space-y-4">
        <PageHeader title="Simulation Lab" description="Digital twin, capacity planning and sandbox simulation." />
        <ErrorNotice error={bootstrap.error} title="Could not load the simulation lab" onRetry={() => void bootstrap.reload()} />
      </div>
    );
  }

  if (!data) return null;

  return (
    <div className="space-y-4">
      <PageHeader
        title="Simulation Lab"
        description="Model the infrastructure as a digital twin, then explore failure, capacity and remediation scenarios in an isolated sandbox."
        actions={
          <>
            <Badge tone="warning">Sandbox</Badge>
            <RefreshButton onClick={() => void bootstrap.reload()} busy={bootstrap.refreshing} />
          </>
        }
      />

      <Notice tone="warning">
        <span className="flex flex-wrap items-center gap-2">
          <Badge tone="warning">Sandbox only</Badge>
          <span>
            Simulation sandbox — estimates only. Scenarios run on an in-memory copy of the twin and no real infrastructure is contacted
            or changed.
          </span>
        </span>
      </Notice>

      {actionError ? <ErrorNotice error={actionError} title="Action failed" /> : null}
      {notice ? <Notice tone="success">{notice}</Notice> : null}

      <div role="tablist" aria-label="Simulation Lab sections" className="flex flex-wrap gap-1.5">
        {TABS.map((item) => {
          const Icon = item.icon;
          const active = tab === item.key;
          return (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => {
                setTab(item.key);
                setActionError(null);
              }}
              className={cx(
                'inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition',
                active
                  ? 'bg-sky-500/15 text-slate-50 ring-1 ring-inset ring-sky-400/30'
                  : 'text-slate-300 ring-1 ring-inset ring-ink-700/70 hover:bg-ink-800/70 hover:text-slate-100',
              )}
            >
              <Icon className="h-3.5 w-3.5" aria-hidden="true" />
              {item.label}
            </button>
          );
        })}
      </div>

      {tab === 'topology' ? (
        <TopologyTab
          topology={data.topology}
          impact={impact}
          impactBusy={impactBusy}
          onSelect={(node) => void selectNode(node)}
          onClearImpact={() => setImpact(null)}
          onReload={reloadSilent}
          onNotice={notify}
          onError={reportError}
        />
      ) : null}

      {tab === 'simulate' ? (
        <SimulateTab
          topology={data.topology}
          catalog={data.catalog}
          runs={data.runs}
          onReload={reloadSilent}
          onNotice={notify}
          onError={reportError}
        />
      ) : null}

      {tab === 'whatif' ? (
        <WhatIfTab
          topology={data.topology}
          catalog={data.catalog}
          onReload={reloadSilent}
          onNotice={notify}
          onError={reportError}
        />
      ) : null}

      {tab === 'remediation' ? (
        <RemediationTab topology={data.topology} catalog={data.catalog} onNotice={notify} onError={reportError} />
      ) : null}

      {tab === 'capacity' ? <CapacityTab topology={data.topology} onError={reportError} /> : null}

      {tab === 'evaluation' ? <EvaluationTab onNotice={notify} onError={reportError} onReload={reloadSilent} /> : null}
    </div>
  );
}
