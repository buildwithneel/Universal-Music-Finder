import { lazy, Suspense, type ReactNode } from 'react';
import { BrowserRouter, Link, Navigate, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AuthProvider } from '@/contexts/AuthContext';
import { ToastProvider } from '@/contexts/ToastContext';
import { PublicLayout } from '@/components/layout/PublicLayout';
import { AppShell } from '@/components/layout/AppShell';
import { ProtectedRoute } from '@/components/layout/ProtectedRoute';
import { Skeleton } from '@/components/ui/Skeleton';
import { Button } from '@/components/ui/Button';

const LandingPage = lazy(() =>
  import('@/pages/public/LandingPage').then((m) => ({ default: m.LandingPage })),
);
const AboutPage = lazy(() =>
  import('@/pages/public/InfoPages').then((m) => ({ default: m.AboutPage })),
);
const FaqPage = lazy(() =>
  import('@/pages/public/InfoPages').then((m) => ({ default: m.FaqPage })),
);
const ContactPage = lazy(() =>
  import('@/pages/public/InfoPages').then((m) => ({ default: m.ContactPage })),
);
const PrivacyPage = lazy(() =>
  import('@/pages/public/InfoPages').then((m) => ({ default: m.PrivacyPage })),
);
const TermsPage = lazy(() =>
  import('@/pages/public/InfoPages').then((m) => ({ default: m.TermsPage })),
);

const LoginPage = lazy(() =>
  import('@/pages/auth/AuthPages').then((m) => ({ default: m.LoginPage })),
);
const RegisterPage = lazy(() =>
  import('@/pages/auth/AuthPages').then((m) => ({ default: m.RegisterPage })),
);
const ForgotPasswordPage = lazy(() =>
  import('@/pages/auth/AuthPages').then((m) => ({ default: m.ForgotPasswordPage })),
);
const ResetPasswordPage = lazy(() =>
  import('@/pages/auth/AuthPages').then((m) => ({ default: m.ResetPasswordPage })),
);

const DashboardPage = lazy(() =>
  import('@/pages/app/DashboardPage').then((m) => ({ default: m.DashboardPage })),
);
const RecognizePage = lazy(() =>
  import('@/pages/app/RecognizePage').then((m) => ({ default: m.RecognizePage })),
);
const RecognitionResultPage = lazy(() =>
  import('@/pages/app/RecognitionResultPage').then((m) => ({ default: m.RecognitionResultPage })),
);
const HistoryPage = lazy(() =>
  import('@/pages/app/HistoryPage').then((m) => ({ default: m.HistoryPage })),
);
const FavoritesPage = lazy(() =>
  import('@/pages/app/FavoritesPage').then((m) => ({ default: m.FavoritesPage })),
);
const SettingsPage = lazy(() =>
  import('@/pages/app/SettingsPage').then((m) => ({ default: m.SettingsPage })),
);

function RouteLoader({ children }: { children: ReactNode }) {
  return (
    <Suspense
      fallback={
        <div className="mx-auto w-full max-w-4xl space-y-4 px-4 py-12">
          <Skeleton className="h-8 w-56" />
          <Skeleton className="h-4 w-80" />
          <Skeleton className="h-64 w-full rounded-xl" />
        </div>
      }
    >
      {children}
    </Suspense>
  );
}

function NotFoundPage() {
  return (
    <div className="mx-auto flex min-h-[70vh] max-w-lg flex-col items-center justify-center px-6 py-16 text-center">
      <p className="text-sm font-semibold uppercase tracking-widest text-indigo-600">404</p>
      <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-900">Page not found</h1>
      <p className="mt-3 text-sm text-slate-600">
        The page you requested does not exist or may have been moved.
      </p>
      <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
        <Link to="/">
          <Button>Go home</Button>
        </Link>
        <Link to="/recognize">
          <Button variant="secondary">Open recognizer</Button>
        </Link>
      </div>
    </div>
  );
}

export function createAppQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: 1,
        staleTime: 30_000,
        refetchOnWindowFocus: false,
      },
    },
  });
}

const defaultQueryClient = createAppQueryClient();

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<PublicLayout />}>
        <Route path="/" element={<RouteLoader><LandingPage /></RouteLoader>} />
        <Route path="/about" element={<RouteLoader><AboutPage /></RouteLoader>} />
        <Route path="/faq" element={<RouteLoader><FaqPage /></RouteLoader>} />
        <Route path="/contact" element={<RouteLoader><ContactPage /></RouteLoader>} />
        <Route path="/privacy" element={<RouteLoader><PrivacyPage /></RouteLoader>} />
        <Route path="/terms" element={<RouteLoader><TermsPage /></RouteLoader>} />
        <Route path="/login" element={<RouteLoader><LoginPage /></RouteLoader>} />
        <Route path="/register" element={<RouteLoader><RegisterPage /></RouteLoader>} />
        <Route path="/forgot-password" element={<RouteLoader><ForgotPasswordPage /></RouteLoader>} />
        <Route path="/reset-password" element={<RouteLoader><ResetPasswordPage /></RouteLoader>} />
      </Route>

      <Route element={<ProtectedRoute />}>
        <Route element={<AppShell />}>
          <Route path="/dashboard" element={<RouteLoader><DashboardPage /></RouteLoader>} />
          <Route path="/recognize" element={<RouteLoader><RecognizePage /></RouteLoader>} />
          <Route
            path="/recognitions/:recognitionId"
            element={<RouteLoader><RecognitionResultPage /></RouteLoader>}
          />
          <Route path="/history" element={<RouteLoader><HistoryPage /></RouteLoader>} />
          <Route path="/favorites" element={<RouteLoader><FavoritesPage /></RouteLoader>} />
          <Route path="/profile" element={<Navigate to="/settings" replace />} />
          <Route path="/settings" element={<RouteLoader><SettingsPage /></RouteLoader>} />
        </Route>
      </Route>

      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}

export function App() {
  return (
    <QueryClientProvider client={defaultQueryClient}>
      <ToastProvider>
        <AuthProvider>
          <BrowserRouter>
            <AppRoutes />
          </BrowserRouter>
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>
  );
}

export default App;
