import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom';

import { AuthProvider, useAuth } from './auth/AuthContext';
import AppShell from './components/AppShell';
import { LoadingState } from './components/ui';
import AlertsPage from './pages/AlertsPage';
import CommandCenterPage from './pages/CommandCenterPage';
import CommandSettingsPage from './pages/CommandSettingsPage';
import IncidentCommandPage from './pages/IncidentCommandPage';
import IncidentDetailPage from './pages/IncidentDetailPage';
import IncidentsPage from './pages/IncidentsPage';
import InfrastructurePage from './pages/InfrastructurePage';
import IntelligencePage from './pages/IntelligencePage';
import LoginPage from './pages/LoginPage';
import OperationsCenterPage from './pages/OperationsCenterPage';
import PredictivePage from './pages/PredictivePage';
import SLODetailPage from './pages/SLODetailPage';
import SREPage from './pages/SREPage';
import SREReportsPage from './pages/SREReportsPage';
import OverviewPage from './pages/OverviewPage';
import RemediationPage from './pages/RemediationPage';
import ServiceDetailPage from './pages/ServiceDetailPage';
import SimulationLabPage from './pages/SimulationLabPage';
import ServicesPage from './pages/ServicesPage';
import SettingsPage from './pages/SettingsPage';
import TargetDetailPage from './pages/TargetDetailPage';

function Splash() {
  return (
    <div className="flex min-h-screen items-center justify-center">
      <LoadingState label="Restoring your session…" />
    </div>
  );
}

function ProtectedLayout() {
  const { user, initializing } = useAuth();
  const location = useLocation();

  if (initializing) return <Splash />;
  if (!user) {
    return (
      <Navigate to="/login" replace state={{ from: `${location.pathname}${location.search}` }} />
    );
  }
  return <AppShell />;
}

function LoginRoute() {
  const { user, initializing } = useAuth();
  const location = useLocation();
  if (initializing) return <Splash />;
  if (user) {
    const from = (location.state as { from?: string } | null)?.from;
    const target = from && from.startsWith('/') && !from.startsWith('//') ? from : '/';
    return <Navigate to={target} replace />;
  }
  return <LoginPage />;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginRoute />} />
      <Route element={<ProtectedLayout />}>
        <Route path="/" element={<OverviewPage />} />
        <Route path="/infrastructure" element={<InfrastructurePage />} />
        <Route path="/infrastructure/targets/:id" element={<TargetDetailPage />} />
        <Route path="/services" element={<ServicesPage />} />
        <Route path="/services/:id" element={<ServiceDetailPage />} />
        <Route path="/alerts" element={<AlertsPage />} />
        <Route path="/incidents" element={<IncidentsPage />} />
        <Route path="/incidents/:id" element={<IncidentDetailPage />} />
        <Route path="/incidents/:incidentId/command" element={<IncidentCommandPage />} />
        <Route path="/command" element={<CommandCenterPage />} />
        <Route path="/command/settings" element={<CommandSettingsPage />} />
        <Route path="/intelligence" element={<IntelligencePage />} />
        <Route path="/predictive" element={<PredictivePage />} />
        <Route path="/sre" element={<SREPage />} />
        <Route path="/sre/reports" element={<SREReportsPage />} />
        <Route path="/sre/:id" element={<SLODetailPage />} />
        <Route path="/remediation" element={<RemediationPage />} />
        <Route path="/operations" element={<OperationsCenterPage />} />
        <Route path="/simulation" element={<SimulationLabPage />} />
        <Route path="/settings" element={<SettingsPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </BrowserRouter>
  );
}
