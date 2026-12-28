import { useEffect, useState } from 'react';
import { NavLink, Outlet, useLocation } from 'react-router-dom';
import {
  BellRing,
  Boxes,
  BrainCircuit,
  FlaskConical,
  FileBarChart,
  Gauge,
  TrendingUp,
  LayoutDashboard,
  LogOut,
  Megaphone,
  Menu,
  Server,
  Settings,
  ShieldCheck,
  Siren,
  Workflow,
  Wrench,
  X,
} from 'lucide-react';

import { useAuth } from '../auth/AuthContext';
import { cx } from '../lib/format';
import { Badge } from './ui';

const NAV_ITEMS = [
  { to: '/', label: 'Overview', icon: LayoutDashboard, end: true },
  { to: '/infrastructure', label: 'Infrastructure', icon: Server, end: false },
  { to: '/services', label: 'Services', icon: Boxes, end: false },
  { to: '/alerts', label: 'Alerts', icon: BellRing, end: false },
  { to: '/incidents', label: 'Incidents', icon: Siren, end: false },
  { to: '/command', label: 'Command Center', icon: Megaphone, end: false },
  { to: '/intelligence', label: 'Intelligence', icon: BrainCircuit, end: false },
  { to: '/predictive', label: 'Predictive', icon: TrendingUp, end: false },
  { to: '/sre', label: 'SRE', icon: Gauge, end: true },
  { to: '/sre/reports', label: 'SRE Reports', icon: FileBarChart, end: true },
  { to: '/remediation', label: 'Remediation', icon: Wrench, end: false },
  { to: '/operations', label: 'Operations', icon: Workflow, end: false },
  { to: '/simulation', label: 'Simulation', icon: FlaskConical, end: false },
  { to: '/settings', label: 'Settings', icon: Settings, end: false },
];

function Brand() {
  return (
    <div className="flex items-center gap-3">
      <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-sky-500/15 ring-1 ring-sky-400/40">
        <ShieldCheck className="h-5 w-5 text-accent-400" aria-hidden="true" />
      </span>
      <div className="leading-tight">
        <p className="text-sm font-semibold tracking-[0.18em] text-slate-50">SENTINEL</p>
        <p className="text-[11px] text-slate-400">AIOps control plane</p>
      </div>
    </div>
  );
}

function NavList({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <nav aria-label="Primary" className="flex-1 space-y-1 px-3 py-4">
      {NAV_ITEMS.map((item) => {
        const Icon = item.icon;
        return (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            onClick={onNavigate}
            className={({ isActive }) =>
              cx(
                'flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors',
                isActive
                  ? 'bg-sky-500/12 font-medium text-slate-50 ring-1 ring-inset ring-sky-400/25'
                  : 'text-slate-400 hover:bg-ink-800 hover:text-slate-100',
              )
            }
          >
            {({ isActive }) => (
              <>
                <Icon className={cx('h-4 w-4 shrink-0', isActive ? 'text-accent-400' : 'text-slate-400')} aria-hidden="true" />
                {item.label}
              </>
            )}
          </NavLink>
        );
      })}
    </nav>
  );
}

function UserCard() {
  const { user, logout } = useAuth();
  if (!user) return null;
  return (
    <div className="border-t border-ink-700/70 p-3">
      <div className="flex items-center gap-3 rounded-lg bg-ink-850/70 px-3 py-2.5">
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-ink-700 text-xs font-semibold text-slate-200">
          {user.full_name
            .split(' ')
            .map((part) => part.charAt(0))
            .slice(0, 2)
            .join('')
            .toUpperCase()}
        </span>
        <div className="min-w-0 flex-1 leading-tight">
          <p className="truncate text-xs font-medium text-slate-100">{user.full_name}</p>
          <p className="truncate text-[11px] text-slate-400">{user.email}</p>
        </div>
      </div>
      <div className="mt-2 flex items-center justify-between gap-2 px-1">
        <Badge tone="accent">{user.role}</Badge>
        <button
          type="button"
          onClick={logout}
          className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-slate-400 transition-colors hover:bg-ink-800 hover:text-slate-100"
        >
          <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
          Sign out
        </button>
      </div>
    </div>
  );
}

export default function AppShell() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const location = useLocation();

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[16rem_minmax(0,1fr)]">
      <aside
        aria-label="Sidebar"
        className="sticky top-0 hidden h-screen flex-col border-r border-ink-700/70 bg-ink-900/80 backdrop-blur lg:flex"
      >
        <div className="border-b border-ink-700/70 px-4 py-4">
          <Brand />
        </div>
        <NavList />
        <UserCard />
      </aside>

      <div className="flex min-w-0 flex-col">
        <header className="sticky top-0 z-30 flex items-center justify-between gap-3 border-b border-ink-700/70 bg-ink-900/85 px-4 py-3 backdrop-blur lg:hidden">
          <button
            type="button"
            onClick={() => setMobileOpen(true)}
            aria-label="Open navigation"
            aria-expanded={mobileOpen}
            className="rounded-lg border border-ink-700 bg-ink-850 p-2 text-slate-300 hover:text-slate-100"
          >
            <Menu className="h-4 w-4" />
          </button>
          <Brand />
          <span className="w-9" aria-hidden="true" />
        </header>

        {mobileOpen && (
          <div
            className="fixed inset-0 z-50 flex bg-black/65 backdrop-blur-sm lg:hidden"
            onMouseDown={(event) => event.target === event.currentTarget && setMobileOpen(false)}
          >
            <aside
              aria-label="Mobile navigation"
              className="flex h-full w-72 max-w-[85vw] flex-col border-r border-ink-700 bg-ink-900 shadow-2xl"
            >
              <div className="flex items-center justify-between border-b border-ink-700/70 px-4 py-4">
                <Brand />
                <button
                  type="button"
                  onClick={() => setMobileOpen(false)}
                  aria-label="Close navigation"
                  className="rounded-md p-1 text-slate-400 hover:bg-ink-700 hover:text-slate-100"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
              <NavList onNavigate={() => setMobileOpen(false)} />
              <UserCard />
            </aside>
          </div>
        )}

        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-5 sm:px-6 sm:py-7">
          <Outlet />
        </main>
        <footer className="px-4 pb-6 text-center text-[11px] text-slate-400">
          SENTINEL · operational records come from your database · simulated telemetry is labelled wherever it appears
        </footer>
      </div>
    </div>
  );
}
