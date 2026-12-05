import { useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import {
  AudioWaveform,
  ChevronDown,
  Heart,
  History,
  LayoutDashboard,
  LogOut,
  Menu,
  Settings,
  User,
  X,
} from 'lucide-react';
import { BrandLogo } from '@/components/common/StateViews';
import { DropdownMenu } from '@/components/ui/DropdownMenu';
import { useAuth } from '@/contexts/AuthContext';
import { useToast } from '@/contexts/ToastContext';
import { cn } from '@/utils/format';

const SIDEBAR_ITEMS = [
  { label: 'Dashboard', to: '/dashboard', icon: LayoutDashboard },
  { label: 'Recognize Audio', to: '/recognize', icon: AudioWaveform },
  { label: 'History', to: '/history', icon: History },
  { label: 'Favorites', to: '/favorites', icon: Heart },
  { label: 'Profile & Settings', to: '/settings', icon: Settings },
];

const BREADCRUMB_LABELS: Record<string, string> = {
  dashboard: 'Dashboard',
  recognize: 'Recognize Media',
  history: 'Recognition History',
  favorites: 'Favorites',
  recognitions: 'Recognition Result',
  profile: 'Profile',
  settings: 'Profile & Settings',
};

export function AppShell() {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const { user, logout } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const location = useLocation();

  const segments = location.pathname.split('/').filter(Boolean);
  const primarySection = segments[0] || 'dashboard';
  const sectionLabel = BREADCRUMB_LABELS[primarySection] || 'Workspace';

  async function handleLogout() {
    await logout();
    showToast({ title: 'Signed out', description: 'Your session has been revoked.', variant: 'info' });
    navigate('/login', { replace: true });
  }

  return (
    <div className="flex min-h-screen bg-surface-page">
      {/* Desktop Sidebar */}
      <aside className="hidden w-64 shrink-0 border-r border-slate-200 bg-white lg:flex lg:flex-col">
        <div className="flex h-16 items-center border-b border-slate-100 px-5">
          <Link to="/dashboard">
            <BrandLogo />
          </Link>
        </div>

        <nav aria-label="Workspace navigation" className="flex-1 space-y-1 px-3 py-4">
          {SIDEBAR_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                className={({ isActive }) =>
                  cn(
                    'flex items-center gap-3 rounded-xl px-3.5 py-2.5 text-sm font-medium transition-colors',
                    isActive
                      ? 'bg-brand-50 text-brand-700'
                      : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900',
                  )
                }
              >
                <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{item.label}</span>
              </NavLink>
            );
          })}
        </nav>

        <div className="border-t border-slate-100 p-4">
          <div className="rounded-xl bg-slate-50 p-3">
            <p className="truncate text-xs font-semibold text-slate-900">
              {user?.full_name || 'Account'}
            </p>
            <p className="truncate text-xs text-slate-500">{user?.email}</p>
          </div>
        </div>
      </aside>

      {/* Mobile Drawer */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-50 bg-slate-900/50 lg:hidden"
          onClick={() => setSidebarOpen(false)}
          role="presentation"
        >
          <aside
            className="flex h-full w-72 flex-col bg-white p-4 shadow-elevated"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-100 pb-4">
              <BrandLogo />
              <button
                type="button"
                aria-label="Close sidebar"
                onClick={() => setSidebarOpen(false)}
                className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <nav aria-label="Mobile workspace navigation" className="mt-4 space-y-1">
              {SIDEBAR_ITEMS.map((item) => {
                const Icon = item.icon;
                return (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    onClick={() => setSidebarOpen(false)}
                    className={({ isActive }) =>
                      cn(
                        'flex items-center gap-3 rounded-xl px-3.5 py-2.5 text-sm font-medium',
                        isActive
                          ? 'bg-brand-50 text-brand-700'
                          : 'text-slate-600 hover:bg-slate-100',
                      )
                    }
                  >
                    <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{item.label}</span>
                  </NavLink>
                );
              })}
            </nav>
          </aside>
        </div>
      )}

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between border-b border-slate-200/80 bg-white/95 px-4 backdrop-blur-sm sm:px-6 lg:px-8">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setSidebarOpen(true)}
              aria-label="Open workspace navigation"
              className="rounded-lg p-2 text-slate-600 hover:bg-slate-100 lg:hidden"
            >
              <Menu className="h-5 w-5" />
            </button>

            <nav aria-label="Breadcrumb" className="flex items-center gap-2 text-sm">
              <Link to="/dashboard" className="text-slate-500 hover:text-slate-900">
                Workspace
              </Link>
              <span className="text-slate-300" aria-hidden="true">/</span>
              <span className="font-semibold text-slate-900">{sectionLabel}</span>
            </nav>
          </div>

          <DropdownMenu
            trigger={
              <span className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50">
                <User className="h-4 w-4 text-slate-500" aria-hidden="true" />
                <span className="hidden max-w-[140px] truncate sm:inline">
                  {user?.full_name || user?.email}
                </span>
                <ChevronDown className="h-4 w-4 text-slate-400" aria-hidden="true" />
              </span>
            }
            items={[
              {
                label: 'Profile & Settings',
                icon: <Settings className="h-4 w-4" aria-hidden="true" />,
                onClick: () => navigate('/settings'),
              },
              {
                label: 'Sign Out',
                icon: <LogOut className="h-4 w-4" aria-hidden="true" />,
                onClick: () => void handleLogout(),
                danger: true,
              },
            ]}
          />
        </header>

        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6 lg:px-8">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
