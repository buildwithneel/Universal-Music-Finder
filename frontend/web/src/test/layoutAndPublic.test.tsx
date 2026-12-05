import { describe, expect, it, vi } from 'vitest';
import { Route, Routes } from 'react-router-dom';
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { PublicLayout } from '@/components/layout/PublicLayout';
import { AppShell } from '@/components/layout/AppShell';
import { LandingPage } from '@/pages/public/LandingPage';
import { renderWithProviders } from '@/test/testUtils';

const mockUseAuth = vi.fn();

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => mockUseAuth(),
}));

describe('PublicLayout, LandingPage, and AppShell responsiveness', () => {
  it('renders public landing page hero and opens mobile navigation menu', async () => {
    mockUseAuth.mockReturnValue({
      user: null,
      isAuthenticated: false,
      isInitializing: false,
      login: vi.fn(),
      register: vi.fn(),
      logout: vi.fn(),
      refreshUser: vi.fn(),
    });

    const user = userEvent.setup();
    renderWithProviders(
      <Routes>
        <Route element={<PublicLayout />}>
          <Route path="/" element={<LandingPage />} />
        </Route>
      </Routes>,
      { initialEntries: ['/'] },
    );

    expect(
      screen.getByRole('heading', { name: /identify every song hidden inside your audio and video files/i }),
    ).toBeInTheDocument();

    const menuButton = screen.getByRole('button', { name: /open navigation menu/i });
    await user.click(menuButton);
    expect(screen.getByRole('navigation', { name: /mobile navigation/i })).toBeInTheDocument();
  });

  it('renders AppShell sidebar navigation and authenticated user email', async () => {
    mockUseAuth.mockReturnValue({
      user: {
        id: 'u1',
        email: 'neel@example.com',
        full_name: 'Neel Patel',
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

    const user = userEvent.setup();
    renderWithProviders(
      <Routes>
        <Route element={<AppShell />}>
          <Route path="/dashboard" element={<div>Overview Content</div>} />
        </Route>
      </Routes>,
      { initialEntries: ['/dashboard'] },
    );

    expect(screen.getByText('Overview Content')).toBeInTheDocument();
    expect(screen.getByText('neel@example.com')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /open workspace navigation/i }));
    expect(screen.getByRole('navigation', { name: /mobile workspace navigation/i })).toBeInTheDocument();
  });
});
