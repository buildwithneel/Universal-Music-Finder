import { fireEvent, screen } from '@testing-library/react';
import { Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AppShell } from '@/components/layout/AppShell';
import { PublicLayout } from '@/components/layout/PublicLayout';
import { isOfflineEligibleNavigation, shouldBypassSharedCache } from '@/lib/swPolicy';
import { RecognizePage } from '@/pages/app/RecognizePage';
import { SettingsPage } from '@/pages/app/SettingsPage';
import { healthService } from '@/services/catalogService';
import { renderWithProviders } from '@/test/testUtils';

const mockUseAuth = vi.fn();

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => mockUseAuth(),
}));

describe('Service Worker cache safety policy', () => {
  const origin = 'https://app.example.com';

  it('bypasses cache for all API endpoints, mutations, auth headers, and external origins', () => {
    expect(
      shouldBypassSharedCache(new URL('https://app.example.com/api/v1/auth/me'), { method: 'GET' }, origin),
    ).toBe(true);
    expect(
      shouldBypassSharedCache(new URL('https://app.example.com/api/v1/media/upload'), { method: 'POST' }, origin),
    ).toBe(true);
    expect(
      shouldBypassSharedCache(
        new URL('https://app.example.com/history'),
        { method: 'GET', headers: { has: (h) => h.toLowerCase() === 'authorization' } },
        origin,
      ),
    ).toBe(true);
    expect(
      shouldBypassSharedCache(new URL('https://api.render.example.com/api/v1/recognitions/1'), { method: 'GET' }, origin),
    ).toBe(true);
  });

  it('permits offline fallback only for clean same-origin GET navigations', () => {
    expect(
      isOfflineEligibleNavigation(
        new URL('https://app.example.com/recognize'),
        { method: 'GET', mode: 'navigate' },
        origin,
      ),
    ).toBe(true);
    expect(
      isOfflineEligibleNavigation(
        new URL('https://app.example.com/api/v1/health'),
        { method: 'GET', mode: 'navigate' },
        origin,
      ),
    ).toBe(false);
    expect(
      isOfflineEligibleNavigation(
        new URL('https://app.example.com/assets/app.js'),
        { method: 'GET', mode: 'cors' },
        origin,
      ),
    ).toBe(false);
  });
});

describe('Mobile responsiveness, accessibility, and offline UX', () => {
  afterEach(() => {
    Object.defineProperty(window.navigator, 'onLine', {
      configurable: true,
      value: true,
    });
  });

  it('renders skip-to-content link, offline banner, and mobile bottom navigation in AppShell', () => {
    Object.defineProperty(window.navigator, 'onLine', {
      configurable: true,
      value: false,
    });

    mockUseAuth.mockReturnValue({
      user: {
        id: 'u1',
        email: 'mobile-user@example.com',
        full_name: 'Mobile User',
        is_active: true,
        created_at: '2026-01-01T00:00:00Z',
      },
      isAuthenticated: true,
      isInitializing: false,
      login: vi.fn(),
      register: vi.fn(),
      logout: vi.fn(),
      refreshUser: vi.fn(),
    });

    renderWithProviders(
      <Routes>
        <Route element={<AppShell />}>
          <Route path="/recognize" element={<RecognizePage />} />
        </Route>
      </Routes>,
      { initialEntries: ['/recognize'] },
    );

    expect(screen.getByRole('link', { name: /skip to main content/i })).toHaveAttribute('href', '#main-content');
    expect(screen.getByRole('navigation', { name: /bottom workspace navigation/i })).toBeInTheDocument();
    expect(screen.getByText(/you are offline/i)).toBeInTheDocument();
    expect(screen.getByText(/network offline: audio uploads and recognition require/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /start recognition/i })).toBeDisabled();

    // Recover online dynamically
    Object.defineProperty(window.navigator, 'onLine', {
      configurable: true,
      value: true,
    });
    fireEvent(window, new Event('online'));
    expect(screen.queryByText(/you are offline/i)).not.toBeInTheDocument();
  });

  it('renders skip link in PublicLayout and PWA status card in SettingsPage', async () => {
    vi.spyOn(healthService, 'readiness').mockResolvedValue({
      status: 'ready',
      app_name: 'Universal Music Finder',
      version: '0.1.0',
      environment: 'test',
      timestamp: '2026-01-01T00:00:00Z',
      dependencies: { database: 'up', redis: 'up' },
      capabilities: {},
      disabled_notes: [],
    });

    mockUseAuth.mockReturnValue({
      user: {
        id: 'u1',
        email: 'pwa@example.com',
        full_name: 'PWA Tester',
        is_active: true,
        created_at: '2026-01-01T00:00:00Z',
      },
      isAuthenticated: true,
      isInitializing: false,
      login: vi.fn(),
      register: vi.fn(),
      logout: vi.fn(),
      refreshUser: vi.fn(),
    });

    renderWithProviders(
      <Routes>
        <Route element={<PublicLayout />}>
          <Route path="/settings" element={<SettingsPage />} />
        </Route>
      </Routes>,
      { initialEntries: ['/settings'] },
    );

    expect(screen.getByRole('link', { name: /skip to main content/i })).toBeInTheDocument();
    expect(screen.getByText(/progressive web app \(pwa\)/i)).toBeInTheDocument();
    expect(screen.getByText(/mode: browser tab/i)).toBeInTheDocument();
  });
});
