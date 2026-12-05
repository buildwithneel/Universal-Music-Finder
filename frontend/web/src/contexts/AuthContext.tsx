import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { onSessionExpired, refreshAccessTokenSingleFlight } from '@/lib/apiClient';
import {
  clearSessionTokens,
  getRefreshToken,
  setSessionTokens,
} from '@/lib/tokenStorage';
import { authService } from '@/services/authService';
import type { UserResponse } from '@/types/api';

interface AuthContextValue {
  user: UserResponse | null;
  isAuthenticated: boolean;
  isInitializing: boolean;
  login: (payload: {
    email: string;
    password: string;
    rememberSession?: boolean;
  }) => Promise<UserResponse>;
  register: (payload: {
    full_name: string;
    email: string;
    password: string;
    rememberSession?: boolean;
  }) => Promise<UserResponse>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<UserResponse | null>(null);
  const [isInitializing, setIsInitializing] = useState<boolean>(true);

  useEffect(() => {
    let active = true;

    async function bootstrapSession() {
      const storedRefresh = getRefreshToken();
      if (!storedRefresh) {
        if (active) setIsInitializing(false);
        return;
      }

      const freshToken = await refreshAccessTokenSingleFlight();
      if (!freshToken) {
        if (active) {
          setUser(null);
          setIsInitializing(false);
        }
        return;
      }

      try {
        const profile = await authService.getMe();
        if (active) setUser(profile);
      } catch {
        clearSessionTokens();
        if (active) setUser(null);
      } finally {
        if (active) setIsInitializing(false);
      }
    }

    void bootstrapSession();

    const unsubscribe = onSessionExpired(() => {
      setUser(null);
      queryClient.clear();
    });

    return () => {
      active = false;
      unsubscribe();
    };
  }, [queryClient]);

  const login = useCallback(
    async (payload: { email: string; password: string; rememberSession?: boolean }) => {
      const auth = await authService.login({
        email: payload.email,
        password: payload.password,
      });
      setSessionTokens(
        auth.tokens.access_token,
        auth.tokens.refresh_token,
        Boolean(payload.rememberSession),
      );
      queryClient.clear();
      setUser(auth.user);
      return auth.user;
    },
    [queryClient],
  );

  const register = useCallback(
    async (payload: {
      full_name: string;
      email: string;
      password: string;
      rememberSession?: boolean;
    }) => {
      const auth = await authService.register({
        full_name: payload.full_name,
        email: payload.email,
        password: payload.password,
      });
      setSessionTokens(
        auth.tokens.access_token,
        auth.tokens.refresh_token,
        Boolean(payload.rememberSession),
      );
      queryClient.clear();
      setUser(auth.user);
      return auth.user;
    },
    [queryClient],
  );

  const logout = useCallback(async () => {
    const refresh = getRefreshToken();
    try {
      if (refresh) {
        await authService.logout(refresh);
      }
    } catch {
      // Session cleanup proceeds locally even if backend session was already revoked
    } finally {
      clearSessionTokens();
      setUser(null);
      queryClient.clear();
    }
  }, [queryClient]);

  const refreshUser = useCallback(async () => {
    const profile = await authService.getMe();
    setUser(profile);
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      isAuthenticated: Boolean(user),
      isInitializing,
      login,
      register,
      logout,
      refreshUser,
    }),
    [user, isInitializing, login, register, logout, refreshUser],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return ctx;
}
