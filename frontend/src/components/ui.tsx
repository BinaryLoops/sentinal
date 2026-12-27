import { useEffect } from 'react';
import type {
  ButtonHTMLAttributes,
  InputHTMLAttributes,
  ReactNode,
  SelectHTMLAttributes,
  TextareaHTMLAttributes,
} from 'react';
import { AlertCircle, Inbox, Info, Loader2, RefreshCw, TriangleAlert, X } from 'lucide-react';

import type { ApiError } from '../api/client';
import type { AlertSeverity, AlertStatus, IncidentStatus, ServiceStatus } from '../api/types';
import { cx, titleCase } from '../lib/format';

export type Tone = 'neutral' | 'info' | 'accent' | 'success' | 'warning' | 'amber' | 'orange' | 'danger';

const TONE_CLASS: Record<Tone, string> = {
  neutral: 'bg-ink-800 text-slate-300 ring-ink-600',
  info: 'bg-sky-500/10 text-sky-300 ring-sky-500/30',
  accent: 'bg-cyan-500/10 text-cyan-300 ring-cyan-500/30',
  success: 'bg-emerald-500/10 text-emerald-300 ring-emerald-500/30',
  warning: 'bg-amber-500/10 text-amber-300 ring-amber-500/30',
  amber: 'bg-amber-500/10 text-amber-200 ring-amber-500/30',
  orange: 'bg-orange-500/10 text-orange-300 ring-orange-500/30',
  danger: 'bg-rose-500/10 text-rose-300 ring-rose-500/30',
};

export function Badge({
  tone = 'neutral',
  children,
  className,
}: {
  tone?: Tone;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={cx(
        'inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset',
        TONE_CLASS[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

const SERVICE_STATUS_TONE: Record<ServiceStatus, Tone> = {
  healthy: 'success',
  degraded: 'warning',
  down: 'danger',
  unknown: 'neutral',
};

const ALERT_STATUS_TONE: Record<AlertStatus, Tone> = {
  open: 'danger',
  acknowledged: 'warning',
  resolved: 'success',
};

const INCIDENT_STATUS_TONE: Record<IncidentStatus, Tone> = {
  open: 'danger',
  investigating: 'accent',
  identified: 'orange',
  monitoring: 'info',
  resolved: 'success',
  closed: 'neutral',
};

const SEVERITY_TONE: Record<AlertSeverity, Tone> = {
  critical: 'danger',
  high: 'orange',
  medium: 'amber',
  low: 'info',
};

export function SeverityBadge({ severity }: { severity: AlertSeverity }) {
  return <Badge tone={SEVERITY_TONE[severity]}>{severity.toUpperCase()}</Badge>;
}

export function StatusBadge({
  kind,
  status,
}: {
  kind: 'service' | 'alert' | 'incident';
  status: ServiceStatus | AlertStatus | IncidentStatus;
}) {
  const map =
    kind === 'service' ? SERVICE_STATUS_TONE : kind === 'alert' ? ALERT_STATUS_TONE : INCIDENT_STATUS_TONE;
  const tone = (map as Record<string, Tone>)[status] ?? 'neutral';
  return <Badge tone={tone}>{titleCase(status)}</Badge>;
}

export function Panel({
  title,
  description,
  actions,
  children,
  className,
  bodyClassName,
}: {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
}) {
  return (
    <section
      className={cx(
        'rounded-xl border border-ink-700/80 bg-ink-850/80 shadow-[inset_0_1px_0_0_rgba(255,255,255,0.03),0_16px_40px_-24px_rgba(0,0,0,0.9)]',
        className,
      )}
    >
      {(title || actions) && (
        <header className="flex flex-wrap items-start justify-between gap-3 border-b border-ink-700/70 px-4 py-3 sm:px-5">
          <div className="min-w-0">
            {title && <h2 className="text-sm font-semibold text-slate-100">{title}</h2>}
            {description && <p className="mt-0.5 text-xs text-slate-400">{description}</p>}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className={cx(bodyClassName ?? 'p-4 sm:p-5')}>{children}</div>
    </section>
  );
}

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger';

const BUTTON_VARIANT: Record<ButtonVariant, string> = {
  primary:
    'bg-sky-500 text-ink-950 hover:bg-sky-400 border border-sky-400/60 font-semibold shadow-[0_6px_18px_-8px_rgba(56,189,248,0.7)]',
  secondary: 'bg-ink-800 text-slate-100 hover:bg-ink-700 border border-ink-600',
  ghost: 'bg-transparent text-slate-300 hover:bg-ink-800 hover:text-slate-100 border border-transparent',
  danger: 'bg-rose-500/15 text-rose-200 hover:bg-rose-500/25 border border-rose-500/40',
};

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: 'sm' | 'md';
  loading?: boolean;
}

export function Button({
  variant = 'secondary',
  size = 'md',
  loading = false,
  className,
  children,
  disabled,
  type = 'button',
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      disabled={disabled || loading}
      className={cx(
        'inline-flex items-center justify-center gap-1.5 rounded-lg transition-colors disabled:cursor-not-allowed disabled:opacity-55',
        size === 'sm' ? 'px-2.5 py-1.5 text-xs' : 'px-3.5 py-2 text-sm',
        BUTTON_VARIANT[variant],
        className,
      )}
      {...rest}
    >
      {loading && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />}
      {children}
    </button>
  );
}

const CONTROL_CLASS =
  'w-full rounded-lg border border-ink-600 bg-ink-900/80 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-400 transition-colors focus:border-accent-500 focus:outline-none disabled:opacity-60';

export function Input({ className, ...rest }: InputHTMLAttributes<HTMLInputElement>) {
  return <input className={cx(CONTROL_CLASS, className)} {...rest} />;
}

export function Select({ className, children, ...rest }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select className={cx(CONTROL_CLASS, 'appearance-none bg-ink-900', className)} {...rest}>
      {children}
    </select>
  );
}

export function Textarea({ className, ...rest }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={cx(CONTROL_CLASS, 'min-h-[84px] resize-y', className)} {...rest} />;
}

export function Field({
  label,
  htmlFor,
  hint,
  error,
  children,
  className,
}: {
  label: string;
  htmlFor?: string;
  hint?: ReactNode;
  error?: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={cx('space-y-1.5', className)}>
      <label htmlFor={htmlFor} className="block text-xs font-medium text-slate-300">
        {label}
      </label>
      {children}
      {hint && !error && <p className="text-[11px] leading-relaxed text-slate-400">{hint}</p>}
      {error && (
        <p role="alert" className="text-[11px] leading-relaxed text-rose-300">
          {error}
        </p>
      )}
    </div>
  );
}

function useOverlay(open: boolean, onClose: () => void) {
  useEffect(() => {
    if (!open) return;
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handleKey);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', handleKey);
      document.body.style.overflow = previousOverflow;
    };
  }, [open, onClose]);
}

export function Modal({
  open,
  title,
  description,
  onClose,
  children,
  footer,
  width = 'md',
}: {
  open: boolean;
  title: string;
  description?: ReactNode;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  width?: 'sm' | 'md' | 'lg';
}) {
  useOverlay(open, onClose);
  if (!open) return null;
  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/65 backdrop-blur-sm sm:items-center sm:p-4"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={cx(
          'flex max-h-[92vh] w-full flex-col overflow-hidden rounded-t-2xl border border-ink-700 bg-ink-850 shadow-2xl sm:rounded-2xl',
          width === 'lg' ? 'sm:max-w-3xl' : width === 'sm' ? 'sm:max-w-md' : 'sm:max-w-xl',
        )}
      >
        <header className="flex items-start justify-between gap-4 border-b border-ink-700 px-5 py-4">
          <div className="min-w-0">
            <h2 className="text-base font-semibold text-slate-100">{title}</h2>
            {description && <p className="mt-0.5 text-xs text-slate-400">{description}</p>}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close dialog"
            className="rounded-md p-1 text-slate-400 transition-colors hover:bg-ink-700 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </header>
        <div className="overflow-y-auto px-5 py-4">{children}</div>
        {footer && (
          <footer className="flex flex-wrap justify-end gap-2 border-t border-ink-700 bg-ink-900/50 px-5 py-3">
            {footer}
          </footer>
        )}
      </div>
    </div>
  );
}

export function Drawer({
  open,
  title,
  onClose,
  children,
}: {
  open: boolean;
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  useOverlay(open, onClose);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/60 backdrop-blur-sm" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="flex h-full w-full max-w-xl flex-col border-l border-ink-700 bg-ink-900 shadow-2xl"
      >
        <header className="flex items-center justify-between gap-3 border-b border-ink-700 px-5 py-4">
          <h2 className="text-base font-semibold text-slate-100">{title}</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close panel"
            className="rounded-md p-1 text-slate-400 transition-colors hover:bg-ink-700 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </header>
        <div className="flex-1 overflow-y-auto px-5 py-4">{children}</div>
      </aside>
    </div>
  );
}

export function Notice({
  tone = 'info',
  children,
  action,
}: {
  tone?: 'info' | 'warning' | 'success';
  children: ReactNode;
  action?: ReactNode;
}) {
  const styles =
    tone === 'warning'
      ? 'border-amber-500/30 bg-amber-500/[0.07] text-amber-100'
      : tone === 'success'
        ? 'border-emerald-500/30 bg-emerald-500/[0.07] text-emerald-100'
        : 'border-sky-500/25 bg-sky-500/[0.06] text-sky-100';
  const Icon = tone === 'warning' ? TriangleAlert : tone === 'success' ? Info : Info;
  return (
    <div className={cx('flex flex-wrap items-start gap-3 rounded-xl border px-4 py-3 text-xs leading-relaxed', styles)}>
      <Icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
      <div className="min-w-0 flex-1">{children}</div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}

export function ErrorNotice({
  error,
  title = 'Something went wrong',
  onRetry,
}: {
  error: ApiError | null;
  title?: string;
  onRetry?: () => void;
}) {
  if (!error) return null;
  const fieldErrors = Object.entries(error.fieldErrors);
  return (
    <div
      role="alert"
      className="flex flex-wrap items-start gap-3 rounded-xl border border-rose-500/35 bg-rose-500/[0.08] px-4 py-3 text-xs leading-relaxed text-rose-100"
    >
      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-300" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="font-semibold text-rose-200">{title}</p>
        <p className="mt-0.5">{error.message}</p>
        {fieldErrors.length > 0 && (
          <ul className="mt-1 list-disc space-y-0.5 pl-4 text-rose-200">
            {fieldErrors.map(([field, message]) => (
              <li key={field}>
                <span className="font-mono text-[11px]">{field}</span>: {message}
              </li>
            ))}
          </ul>
        )}
      </div>
      {onRetry && (
        <Button size="sm" variant="secondary" onClick={onRetry}>
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          Retry
        </Button>
      )}
    </div>
  );
}

export function LoadingState({ label = 'Loading…' }: { label?: string }) {
  return (
    <div role="status" className="flex items-center justify-center gap-3 px-4 py-12 text-sm text-slate-400">
      <Loader2 className="h-4 w-4 animate-spin text-accent-400" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-ink-600 px-4 py-10 text-center">
      <Inbox className="h-6 w-6 text-slate-400" aria-hidden="true" />
      <p className="text-sm font-medium text-slate-200">{title}</p>
      {description && <p className="max-w-md text-xs leading-relaxed text-slate-400">{description}</p>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        <h1 className="text-xl font-semibold tracking-tight text-slate-50 sm:text-2xl">{title}</h1>
        {description && <p className="mt-1 max-w-3xl text-sm text-slate-400">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function RefreshButton({ onClick, busy }: { onClick: () => void; busy?: boolean }) {
  return (
    <Button variant="secondary" size="sm" onClick={onClick} disabled={busy} aria-label="Refresh data">
      <RefreshCw className={cx('h-3.5 w-3.5', busy && 'animate-spin')} aria-hidden="true" />
      Refresh
    </Button>
  );
}

export const checkboxClass = 'h-4 w-4 rounded border-ink-600 bg-ink-900 accent-sky-500';
