import axios, { type AxiosAdapter } from 'axios';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  createApiClient,
  onSessionExpired,
  refreshAccessTokenSingleFlight,
} from '@/lib/apiClient';
import {
  clearSessionTokens,
  getAccessToken,
  getRefreshToken,
  setSessionTokens,
} from '@/lib/tokenStorage';

describe('tokenStorage & apiClient refresh flow', () => {
  beforeEach(() => {
    clearSessionTokens();
  });

  it('stores session tokens and clears them completely on logout/expire', () => {
    setSessionTokens('access-1', 'refresh-1', false);
    expect(getAccessToken()).toBe('access-1');
    expect(getRefreshToken()).toBe('refresh-1');

    clearSessionTokens();
    expect(getAccessToken()).toBeNull();
    expect(getRefreshToken()).toBeNull();
  });

  it('deduplicates concurrent refresh attempts (single-flight)', async () => {
    setSessionTokens('expired-access', 'valid-refresh', true);

    const postSpy = vi.spyOn(axios, 'post').mockResolvedValueOnce({
      data: {
        access_token: 'fresh-access',
        refresh_token: 'fresh-refresh',
        token_type: 'bearer',
        expires_in: 1800,
      },
    });

    const [first, second] = await Promise.all([
      refreshAccessTokenSingleFlight(),
      refreshAccessTokenSingleFlight(),
    ]);

    expect(postSpy).toHaveBeenCalledTimes(1);
    expect(first).toBe('fresh-access');
    expect(second).toBe('fresh-access');
    expect(getAccessToken()).toBe('fresh-access');
    expect(getRefreshToken()).toBe('fresh-refresh');
  });

  it('notifies listeners and clears tokens when refresh endpoint rejects', async () => {
    setSessionTokens('expired-access', 'revoked-refresh', false);
    const expiredListener = vi.fn();
    const unsub = onSessionExpired(expiredListener);

    vi.spyOn(axios, 'post').mockRejectedValueOnce(new Error('401 Refresh Revoked'));

    const token = await refreshAccessTokenSingleFlight();
    expect(token).toBeNull();
    expect(expiredListener).toHaveBeenCalledTimes(1);
    expect(getAccessToken()).toBeNull();
    expect(getRefreshToken()).toBeNull();

    unsub();
  });

  it('retries a 401 protected request once after refreshing token', async () => {
    setSessionTokens('old-access', 'valid-refresh', false);
    vi.spyOn(axios, 'post').mockResolvedValueOnce({
      data: {
        access_token: 'new-access',
        refresh_token: 'new-refresh',
        token_type: 'bearer',
        expires_in: 1800,
      },
    });

    let callCount = 0;
    const adapter: AxiosAdapter = async (config) => {
      callCount += 1;
      if (callCount === 1) {
        return Promise.reject({
          isAxiosError: true,
          config,
          response: {
            status: 401,
            statusText: 'Unauthorized',
            headers: {},
            data: { error: { code: 'UNAUTHORIZED', message: 'Expired token' } },
          },
        });
      }
      return {
        status: 200,
        statusText: 'OK',
        headers: {},
        config,
        data: { ok: true, authHeader: config.headers?.Authorization },
      };
    };

    const client = createApiClient();
    client.defaults.adapter = adapter;

    const resp = await client.get('/auth/me');
    expect(callCount).toBe(2);
    expect(resp.data.ok).toBe(true);
    expect(resp.data.authHeader).toBe('Bearer new-access');
  });
});
