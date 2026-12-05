import { apiClient } from '@/lib/apiClient';
import type { AuthResponse, TokenResponse, UserResponse } from '@/types/api';

export const authService = {
  async register(payload: { full_name: string; email: string; password: string }): Promise<AuthResponse> {
    const { data } = await apiClient.post<AuthResponse>('/auth/register', payload);
    return data;
  },

  async login(payload: { email: string; password: string }): Promise<AuthResponse> {
    const { data } = await apiClient.post<AuthResponse>('/auth/login', payload);
    return data;
  },

  async refresh(refreshToken: string): Promise<TokenResponse> {
    const { data } = await apiClient.post<TokenResponse>('/auth/refresh', {
      refresh_token: refreshToken,
    });
    return data;
  },

  async logout(refreshToken: string): Promise<{ message: string }> {
    const { data } = await apiClient.post<{ message: string }>('/auth/logout', {
      refresh_token: refreshToken,
    });
    return data;
  },

  async getMe(): Promise<UserResponse> {
    const { data } = await apiClient.get<UserResponse>('/auth/me');
    return data;
  },
};
