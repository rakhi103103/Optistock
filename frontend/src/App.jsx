
import { Routes, Route } from 'react-router-dom';

import { AuthProvider, useAuth } from './auth/AuthContext.jsx';
import { RequireAuth, RequireRole, PublicOnly } from './auth/guards.jsx';
import RequireBusinessData from './auth/RequireBusinessData.jsx';

import { ToastProvider } from './context/ToastContext.jsx';
import { AppDataProvider } from './context/AppDataContext.jsx';
import { FiltersProvider } from './context/FiltersContext.jsx';
import { ScenarioProvider } from './context/ScenarioContext.jsx';

import AppLayout from './components/layout/AppLayout.jsx';
import { ROUTE_ROLES } from './navigation.js';

import HomePage from './pages/HomePage.jsx';
import LoginPage from './pages/LoginPage.jsx';
import RegisterPage from './pages/RegisterPage.jsx';
import AcceptInvitePage from './pages/AcceptInvitePage.jsx';
import DashboardPage from './pages/DashboardPage.jsx';
import ForecastPage from './pages/ForecastPage.jsx';
import InventoryPage from './pages/InventoryPage.jsx';
import ReorderPage from './pages/ReorderPage.jsx';
import PricingPage from './pages/PricingPage.jsx';
import DeadStockPage from './pages/DeadStockPage.jsx';
import WhatIfPage from './pages/WhatIfPage.jsx';
import SuppliersPage from './pages/SuppliersPage.jsx';
import PerformancePage from './pages/PerformancePage.jsx';
import AlertsPage from './pages/AlertsPage.jsx';
import SettingsPage from './pages/SettingsPage.jsx';
import UsersPage from './pages/UsersPage.jsx';
import UploadPage from './pages/UploadPage.jsx';
import NotFoundPage from './pages/NotFoundPage.jsx';

const PAGES = {
  '/forecast': ForecastPage,
  '/inventory': InventoryPage,
  '/reorder': ReorderPage,
  '/pricing': PricingPage,
  '/dead-stock': DeadStockPage,
  '/what-if': WhatIfPage,
  '/suppliers': SuppliersPage,
  '/performance': PerformancePage,
  '/alerts': AlertsPage,
  '/settings': SettingsPage,
  '/users': UsersPage,
  '/upload': UploadPage,
};

function SessionScope() {
  const { sessionKey } = useAuth();

  return (
    <AppDataProvider key={sessionKey}>
      <FiltersProvider>
        <ScenarioProvider>
          <RequireBusinessData>
            <AppLayout />
          </RequireBusinessData>
        </ScenarioProvider>
      </FiltersProvider>
    </AppDataProvider>
  );
}

function AppRoutes() {
  const { user } = useAuth();

  return (
    <Routes>
      <Route
        path="/login"
        element={
          <PublicOnly>
            <LoginPage />
          </PublicOnly>
        }
      />

      <Route
        path="/register"
        element={
          <PublicOnly>
            <RegisterPage />
          </PublicOnly>
        }
      />

      <Route
        path="/accept-invite"
        element={
          <PublicOnly>
            <AcceptInvitePage />
          </PublicOnly>
        }
      />

      {!user && <Route path="/" element={<HomePage />} />}

      <Route
        element={
          <RequireAuth>
            <SessionScope />
          </RequireAuth>
        }
      >
        <Route index element={<DashboardPage />} />

        {Object.entries(PAGES).map(([path, Page]) => (
          <Route
            key={path}
            path={path}
            element={
              <RequireRole roles={ROUTE_ROLES[path]}>
                <Page />
              </RequireRole>
            }
          />
        ))}

        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}

export default function App() {
  return (
    <ToastProvider>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </ToastProvider>
  );
}
