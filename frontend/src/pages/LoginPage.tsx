import { useState } from 'react';
import type { FormEvent } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { ShieldCheck } from 'lucide-react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';
import { useAuth } from '../auth/AuthContext';
import { Button, ErrorNotice, Field, Input, LoadingState } from '../components/ui';

const SHOW_DEMO_HINT = ((import.meta.env.VITE_SHOW_DEMO_HINT as string | undefined) ?? 'true') !== 'false';
const DEMO_EMAIL = (import.meta.env.VITE_DEMO_EMAIL as string | undefined) ?? 'admin@sentinel.local';
const DEMO_PASSWORD = (import.meta.env.VITE_DEMO_PASSWORD as string | undefined) ?? 'sentinel-demo';

export default function LoginPage() {
  const { user, initializing, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  if (initializing) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <LoadingState label="Restoring your session…" />
      </div>
    );
  }

  const fromState = (location.state as { from?: string } | null)?.from;
  const from = fromState && fromState.startsWith('/') && !fromState.startsWith('//') ? fromState : '/';

  if (user) return <Navigate to={from} replace />;

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email.trim(), password);
      navigate(from, { replace: true });
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="flex min-h-screen items-center justify-center px-4 py-10">
      <div className="w-full max-w-md">
        <div className="mb-6 flex items-center justify-center gap-3">
          <span className="flex h-11 w-11 items-center justify-center rounded-2xl bg-sky-500/15 ring-1 ring-sky-400/40">
            <ShieldCheck className="h-6 w-6 text-accent-400" aria-hidden="true" />
          </span>
          <div className="leading-tight">
            <p className="text-base font-semibold tracking-[0.2em] text-slate-50">SENTINEL</p>
            <p className="text-xs text-slate-400">AIOps control plane</p>
          </div>
        </div>

        <div className="rounded-2xl border border-ink-700 bg-ink-850/90 p-6 shadow-2xl sm:p-7">
          <h1 className="text-lg font-semibold text-slate-50">Sign in to SENTINEL</h1>
          <p className="mt-1 text-sm text-slate-400">
            Monitor services, triage alerts and track incidents across your environment.
          </p>

          <form onSubmit={handleSubmit} className="mt-5 space-y-4" noValidate>
            {error && <ErrorNotice error={error} title="Sign in failed" />}
            <Field label="Email" htmlFor="login-email">
              <Input
                id="login-email"
                type="email"
                name="email"
                autoComplete="username"
                required
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                placeholder="you@company.com"
              />
            </Field>
            <Field label="Password" htmlFor="login-password">
              <Input
                id="login-password"
                type="password"
                name="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                placeholder="••••••••"
              />
            </Field>
            <Button type="submit" variant="primary" loading={busy} className="w-full">
              Sign in
            </Button>
          </form>

          {SHOW_DEMO_HINT && (
            <div className="mt-5 rounded-xl border border-ink-700 bg-ink-900/70 px-4 py-3 text-xs leading-relaxed text-slate-400">
              <p className="font-medium text-slate-300">Local demo account</p>
              <p className="mt-1">
                Seeded by <span className="font-mono text-[11px] text-slate-300">python -m app.cli.seed</span> for
                development. Not for production use.
              </p>
              <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono text-[11px] text-slate-300">
                  {DEMO_EMAIL} / {DEMO_PASSWORD}
                </span>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setEmail(DEMO_EMAIL);
                    setPassword(DEMO_PASSWORD);
                  }}
                >
                  Use demo credentials
                </Button>
              </div>
            </div>
          )}
        </div>
      </div>
    </main>
  );
}
