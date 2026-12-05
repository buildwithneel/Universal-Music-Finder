import { useState, type ReactNode } from 'react';
import { Link, NavLink, Outlet, useNavigate } from 'react-router-dom';
import { Download, Menu, X } from 'lucide-react';
import { PwaBanners } from '@/components/common/PwaBanners';
import { BrandLogo } from '@/components/common/StateViews';
import { Button } from '@/components/ui/Button';
import { useAuth } from '@/contexts/AuthContext';
import { usePwaInstall } from '@/hooks/usePwa';
import { cn } from '@/utils/format';

const PUBLIC_NAV = [
  { label: 'How It Works', to: '/#how-it-works' },
  { label: 'Features', to: '/#features' },
  { label: 'FAQ', to: '/faq' },
  { label: 'About', to: '/about' },
  { label: 'Contact', to: '/contact' },
];

export function PublicLayout({ children }: { children?: ReactNode }) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const { isAuthenticated } = useAuth();
  const { canInstall, promptInstall } = usePwaInstall();
  const navigate = useNavigate();

  return (
    <div className="flex min-h-screen flex-col bg-surface-page">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-xl focus:bg-brand-600 focus:px-4 focus:py-2.5 focus:text-sm focus:font-semibold focus:text-white focus:shadow-elevated"
      >
        Skip to main content
      </a>
      <header className="sticky top-0 z-30 border-b border-slate-200/80 bg-white/95 backdrop-blur-sm">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between px-4 sm:px-6 lg:px-8">
          <Link to="/" className="focus-visible:outline-2 focus-visible:outline-brand-600">
            <BrandLogo />
          </Link>

          <nav aria-label="Primary navigation" className="hidden items-center gap-6 md:flex">
            {PUBLIC_NAV.map((item) => (
              <Link
                key={item.to}
                to={item.to}
                className="text-sm font-medium text-slate-600 transition-colors hover:text-slate-900"
              >
                {item.label}
              </Link>
            ))}
          </nav>

          <div className="hidden items-center gap-3 md:flex">
            {canInstall && (
              <Button variant="outline" size="sm" onClick={() => void promptInstall()}>
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                Install App
              </Button>
            )}
            {isAuthenticated ? (
              <Button size="sm" onClick={() => navigate('/dashboard')}>
                Open Workspace
              </Button>
            ) : (
              <>
                <Button variant="ghost" size="sm" onClick={() => navigate('/login')}>
                  Sign In
                </Button>
                <Button size="sm" onClick={() => navigate('/register')}>
                  Get Started
                </Button>
              </>
            )}
          </div>

          <button
            type="button"
            onClick={() => setMobileOpen((prev) => !prev)}
            aria-label={mobileOpen ? 'Close navigation menu' : 'Open navigation menu'}
            aria-expanded={mobileOpen}
            className="flex min-h-[44px] min-w-[44px] items-center justify-center rounded-xl text-slate-600 hover:bg-slate-100 md:hidden"
          >
            {mobileOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
          </button>
        </div>

        {mobileOpen && (
          <div className="border-t border-slate-200 bg-white px-4 py-4 md:hidden">
            <nav aria-label="Mobile navigation" className="flex flex-col space-y-2">
              {PUBLIC_NAV.map((item) => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  onClick={() => setMobileOpen(false)}
                  className={({ isActive }) =>
                    cn(
                      'flex min-h-[44px] items-center rounded-lg px-3 py-2 text-sm font-medium',
                      isActive ? 'bg-brand-50 text-brand-700' : 'text-slate-700 hover:bg-slate-100',
                    )
                  }
                >
                  {item.label}
                </NavLink>
              ))}
              <div className="flex flex-col gap-2 border-t border-slate-100 pt-3">
                {canInstall && (
                  <Button
                    variant="outline"
                    className="w-full"
                    onClick={() => {
                      setMobileOpen(false);
                      void promptInstall();
                    }}
                  >
                    <Download className="h-4 w-4" aria-hidden="true" />
                    Install App
                  </Button>
                )}
                <div className="flex gap-2">
                  {isAuthenticated ? (
                    <Button className="w-full" onClick={() => { setMobileOpen(false); navigate('/dashboard'); }}>
                      Open Workspace
                    </Button>
                  ) : (
                    <>
                      <Button variant="outline" className="flex-1" onClick={() => { setMobileOpen(false); navigate('/login'); }}>
                        Sign In
                      </Button>
                      <Button className="flex-1" onClick={() => { setMobileOpen(false); navigate('/register'); }}>
                        Sign Up
                      </Button>
                    </>
                  )}
                </div>
              </div>
            </nav>
          </div>
        )}
      </header>

      <PwaBanners />
      <main id="main-content" className="flex-1">{children ?? <Outlet />}</main>

      <footer className="border-t border-slate-200 bg-white">
        <div className="mx-auto max-w-7xl px-4 py-10 sm:px-6 lg:px-8">
          <div className="grid gap-8 md:grid-cols-3">
            <div>
              <BrandLogo />
              <p className="mt-3 max-w-xs text-sm text-slate-500">
                Multi-segment audio and video song identification built on FastAPI, acoustic
                fingerprinting providers, and structured catalog metadata.
              </p>
            </div>
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-900">
                Platform
              </h3>
              <ul className="mt-3 space-y-2 text-sm text-slate-600">
                <li><Link to="/about" className="hover:text-slate-900">About</Link></li>
                <li><Link to="/faq" className="hover:text-slate-900">FAQ</Link></li>
                <li><Link to="/recognize" className="hover:text-slate-900">Recognize Media</Link></li>
                <li><Link to="/contact" className="hover:text-slate-900">Support & Contact</Link></li>
              </ul>
            </div>
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-900">
                Legal
              </h3>
              <ul className="mt-3 space-y-2 text-sm text-slate-600">
                <li><Link to="/privacy" className="hover:text-slate-900">Privacy Policy</Link></li>
                <li><Link to="/terms" className="hover:text-slate-900">Terms of Service</Link></li>
              </ul>
            </div>
          </div>
          <div className="mt-8 border-t border-slate-100 pt-6 text-xs text-slate-500">
            Universal Music Finder · Open-source project build.
          </div>
        </div>
      </footer>
    </div>
  );
}
