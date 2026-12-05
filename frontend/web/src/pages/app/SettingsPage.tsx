import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { Download, LogOut, Server, Shield, Smartphone, User } from 'lucide-react';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/Card';
import { useAuth } from '@/contexts/AuthContext';
import { useToast } from '@/contexts/ToastContext';
import { useOnlineStatus, usePwaInstall } from '@/hooks/usePwa';
import { getPersistPreference } from '@/lib/tokenStorage';
import { healthService } from '@/services/catalogService';
import { formatDateTime } from '@/utils/format';

export function SettingsPage() {
  const { user, logout } = useAuth();
  const { showToast } = useToast();
  const { canInstall, isStandalone, promptInstall } = usePwaInstall();
  const isOnline = useOnlineStatus();
  const navigate = useNavigate();
  const [loggingOut, setLoggingOut] = useState(false);

  const readinessQuery = useQuery({
    queryKey: ['health', 'ready'],
    queryFn: () => healthService.readiness(),
  });

  async function handleLogout() {
    setLoggingOut(true);
    await logout();
    showToast({ title: 'Signed out', variant: 'info' });
    navigate('/login', { replace: true });
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900">Profile &amp; Settings</h1>
        <p className="mt-1 text-sm text-slate-500">
          Review your authenticated account details, session persistence, and backend status.
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        {/* Account Details */}
        <Card>
          <CardHeader>
            <div className="flex items-center gap-2">
              <User className="h-4 w-4 text-brand-600" aria-hidden="true" />
              <CardTitle>Account Profile</CardTitle>
            </div>
            <CardDescription>Information returned by GET /api/v1/auth/me</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <dl className="divide-y divide-slate-100 text-sm">
              <div className="flex flex-col gap-1 py-2.5 sm:flex-row sm:items-center sm:justify-between">
                <dt className="text-slate-500">Full Name</dt>
                <dd className="font-medium text-slate-900 break-words">{user?.full_name || '—'}</dd>
              </div>
              <div className="flex flex-col gap-1 py-2.5 sm:flex-row sm:items-center sm:justify-between">
                <dt className="text-slate-500">Email</dt>
                <dd className="font-medium text-slate-900 break-all">{user?.email}</dd>
              </div>
              <div className="flex flex-col gap-1 py-2.5 sm:flex-row sm:items-center sm:justify-between">
                <dt className="text-slate-500">Account Status</dt>
                <dd>
                  <Badge variant={user?.is_active ? 'success' : 'danger'}>
                    {user?.is_active ? 'Active' : 'Inactive'}
                  </Badge>
                </dd>
              </div>
              <div className="flex flex-col gap-1 py-2.5 sm:flex-row sm:items-center sm:justify-between">
                <dt className="text-slate-500">Member Since</dt>
                <dd className="text-slate-700">{formatDateTime(user?.created_at)}</dd>
              </div>
              <div className="flex flex-col gap-1 py-2.5 sm:flex-row sm:items-center sm:justify-between">
                <dt className="text-slate-500">Session Storage</dt>
                <dd className="text-slate-700 sm:text-right">
                  {getPersistPreference()
                    ? 'Persistent refresh token (localStorage)'
                    : 'Tab-scoped refresh token (sessionStorage)'}
                </dd>
              </div>
            </dl>

            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-xs text-slate-600">
              Profile editing, password rotation, and self-service account deletion endpoints are not
              currently exposed on the FastAPI backend.
            </div>
          </CardContent>
        </Card>

        {/* Security & Readiness */}
        <div className="space-y-6">
          <Card>
            <CardHeader>
              <div className="flex items-center gap-2">
                <Shield className="h-4 w-4 text-brand-600" aria-hidden="true" />
                <CardTitle>Session Security</CardTitle>
              </div>
              <CardDescription>Sign out to revoke the active refresh token session.</CardDescription>
            </CardHeader>
            <CardContent>
              <Button variant="danger" isLoading={loggingOut} onClick={() => void handleLogout()}>
                <LogOut className="h-4 w-4" aria-hidden="true" />
                Sign Out &amp; Revoke Session
              </Button>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <div className="flex items-center gap-2">
                <Server className="h-4 w-4 text-brand-600" aria-hidden="true" />
                <CardTitle>Backend Service Readiness</CardTitle>
              </div>
              <CardDescription>Live capability report from /api/v1/health/ready</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {readinessQuery.isLoading ? (
                <p className="text-sm text-slate-500">Checking backend services…</p>
              ) : readinessQuery.data ? (
                <>
                  <div className="flex flex-wrap gap-2">
                    {Object.entries(readinessQuery.data.dependencies).map(([k, v]) => (
                      <Badge key={k} variant={v === 'up' || v === 'available' ? 'success' : 'warning'}>
                        {k}: {v}
                      </Badge>
                    ))}
                  </div>
                  {readinessQuery.data.disabled_notes.length > 0 && (
                    <ul className="list-disc space-y-1 pl-4 text-xs text-slate-600">
                      {readinessQuery.data.disabled_notes.map((note, idx) => (
                        <li key={idx}>{note}</li>
                      ))}
                    </ul>
                  )}
                </>
              ) : (
                <p className="text-xs text-red-600">Unable to retrieve readiness information.</p>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <div className="flex items-center gap-2">
                <Smartphone className="h-4 w-4 text-brand-600" aria-hidden="true" />
                <CardTitle>Progressive Web App (PWA)</CardTitle>
              </div>
              <CardDescription>
                Install on mobile or desktop while keeping user API data strictly out of shared caches.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="flex flex-wrap gap-2">
                <Badge variant={isOnline ? 'success' : 'warning'}>
                  Network: {isOnline ? 'Online' : 'Offline'}
                </Badge>
                <Badge variant={isStandalone ? 'brand' : 'neutral'}>
                  Mode: {isStandalone ? 'Installed Standalone' : 'Browser Tab'}
                </Badge>
              </div>
              {canInstall ? (
                <Button size="sm" variant="outline" onClick={() => void promptInstall()}>
                  <Download className="h-4 w-4" aria-hidden="true" />
                  Install Universal Music Finder
                </Button>
              ) : !isStandalone ? (
                <p className="text-xs text-slate-500">
                  On Chrome/Edge tap the browser install button, or on iOS Safari use Share → Add to
                  Home Screen.
                </p>
              ) : null}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
