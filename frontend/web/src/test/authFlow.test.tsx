import { describe, expect, it, vi } from 'vitest';
import { Route, Routes } from 'react-router-dom';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ProtectedRoute } from '@/components/layout/ProtectedRoute';
import { LoginPage, RegisterPage } from '@/pages/auth/AuthPages';
import { renderWithProviders } from '@/test/testUtils';

const mockUseAuth = vi.fn();

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => mockUseAuth(),
}));

describe('Auth pages and ProtectedRoute', () => {
  it('validates login fields, toggles password visibility, and calls login on valid submit', async () => {
    const loginFn = vi.fn().mockResolvedValue({
      id: 'u1',
      email: 'neel@example.com',
      full_name: 'Neel',
      is_active: true,
      created_at: '2026-01-01T00:00:00Z',
    });

    mockUseAuth.mockReturnValue({
      user: null,
      isAuthenticated: false,
      isInitializing: false,
      login: loginFn,
      register: vi.fn(),
      logout: vi.fn(),
      refreshUser: vi.fn(),
    });

    const user = userEvent.setup();
    renderWithProviders(
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/dashboard" element={<div>Dashboard Workspace</div>} />
      </Routes>,
      { initialEntries: ['/login'] },
    );

    await user.click(screen.getByRole('button', { name: /sign in/i }));
    expect(await screen.findByText(/enter a valid email address/i)).toBeInTheDocument();
    expect(screen.getByText(/password is required/i)).toBeInTheDocument();

    const pwdInput = screen.getByLabelText(/^password$/i) as HTMLInputElement;
    expect(pwdInput.type).toBe('password');
    await user.click(screen.getByRole('button', { name: /show password/i }));
    expect(pwdInput.type).toBe('text');

    await user.type(screen.getByLabelText(/email address/i), 'neel@example.com');
    await user.type(pwdInput, 'Password123');
    await user.click(screen.getByRole('button', { name: /sign in/i }));

    await waitFor(() => {
      expect(loginFn).toHaveBeenCalledWith({
        email: 'neel@example.com',
        password: 'Password123',
        rememberSession: false,
      });
    });
    expect(await screen.findByText('Dashboard Workspace')).toBeInTheDocument();
  });

  it('prevents registration submit when passwords do not match', async () => {
    const registerFn = vi.fn();
    mockUseAuth.mockReturnValue({
      user: null,
      isAuthenticated: false,
      isInitializing: false,
      login: vi.fn(),
      register: registerFn,
      logout: vi.fn(),
      refreshUser: vi.fn(),
    });

    const user = userEvent.setup();
    renderWithProviders(
      <Routes>
        <Route path="/register" element={<RegisterPage />} />
      </Routes>,
      { initialEntries: ['/register'] },
    );

    await user.type(screen.getByLabelText(/full name/i), 'Neel');
    await user.type(screen.getByLabelText(/email address/i), 'neel@example.com');
    await user.type(screen.getByLabelText(/^password$/i), 'Password123');
    await user.type(screen.getByLabelText(/confirm password/i), 'Different123');
    await user.click(screen.getByRole('button', { name: /create account/i }));

    expect(await screen.findByText(/passwords do not match/i)).toBeInTheDocument();
    expect(registerFn).not.toHaveBeenCalled();
  });

  it('redirects unauthenticated users from protected routes to /login', async () => {
    mockUseAuth.mockReturnValue({
      user: null,
      isAuthenticated: false,
      isInitializing: false,
      login: vi.fn(),
      register: vi.fn(),
      logout: vi.fn(),
      refreshUser: vi.fn(),
    });

    renderWithProviders(
      <Routes>
        <Route element={<ProtectedRoute />}>
          <Route path="/dashboard" element={<div>Secret Workspace</div>} />
        </Route>
        <Route path="/login" element={<div>Login Gate</div>} />
      </Routes>,
      { initialEntries: ['/dashboard'] },
    );

    expect(await screen.findByText('Login Gate')).toBeInTheDocument();
    expect(screen.queryByText('Secret Workspace')).not.toBeInTheDocument();
  });
});
