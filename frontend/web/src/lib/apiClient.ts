import axios, { AxiosError, type AxiosInstance, type InternalAxiosRequestConfig } from 'axios';
import { env } from '@/lib/env';
import {
  clearSessionTokens,
  getAccessToken,
  getRefreshToken,
  setSessionTokens,
} from '@/lib/tokenStorage';
import { NormalizedApiError, type ApiErrorBody, type TokenResponse } from '@/types/api';

interface RetriableConfig extends InternalAxiosRequestConfig {
  _retry?: boolean;
}

type SessionExpiredListener = () => void;
const sessionExpiredListeners = new Set<SessionExpiredListener>();

export function onSessionExpired(listener: SessionExpiredListener): () => void {
  sessionExpiredListeners.add(listener);
  return () => {
    sessionExpiredListeners.delete(listener);
  };
}

function notifySessionExpired(): void {
  clearSessionTokens();
  sessionExpiredListeners.forEach((fn) => fn());
}

export function extractNormalizedError(error: unknown): NormalizedApiError {
  if (error instanceof NormalizedApiError) {
    return error;
  }

  if (axios.isAxiosError(error)) {
    const axiosErr = error as AxiosError<{ error?: ApiErrorBody; detail?: unknown }>;
    if (!axiosErr.response) {
      if (axiosErr.code === 'ECONNABORTED') {
        return new NormalizedApiError({
          message: 'Request timed out while waiting for the server. Please retry.',
          status: 504,
          code: 'REQUEST_TIMEOUT',
        });
      }
      if (axios.isCancel(error)) {
        return new NormalizedApiError({
          message: 'Request was cancelled.',
          status: 0,
          code: 'REQUEST_CANCELLED',
        });
      }
      return new NormalizedApiError({
        message: 'Network error: unable to reach the API server.',
        status: 0,
        code: 'NETWORK_ERROR',
      });
    }

    const { status, data, headers } = axiosErr.response;
    const retryHeader = headers?.['retry-after'];
    const retryAfterParsed = retryHeader ? Number.parseInt(String(retryHeader), 10) : undefined;
    const apiBody = data?.error;

    if (apiBody) {
      const fieldErrors: Record<string, string> = {};
      if (Array.isArray(apiBody.details)) {
        for (const item of apiBody.details) {
          if (item.field && item.message) {
            const cleanField = item.field.replace(/^body\./, '');
            fieldErrors[cleanField] = item.message;
          }
        }
      }
      return new NormalizedApiError({
        message: apiBody.message || 'Request failed.',
        status,
        code: apiBody.code || `HTTP_${status}`,
        retryAfterSeconds: Number.isFinite(retryAfterParsed) ? retryAfterParsed : undefined,
        fieldErrors: Object.keys(fieldErrors).length > 0 ? fieldErrors : undefined,
        details: apiBody.details,
      });
    }

    const fallbackMessages: Record<number, string> = {
      401: 'Authentication required or session expired. Please sign in again.',
      403: 'You do not have permission to access this resource.',
      404: 'Requested resource was not found.',
      409: 'This action conflicts with existing data.',
      413: 'Uploaded file exceeds the maximum allowed size.',
      422: 'Submitted inputs could not be validated.',
      429: 'Too many requests. Please wait before retrying.',
      500: 'An unexpected server error occurred.',
      503: 'Required backend service is temporarily unavailable.',
    };

    return new NormalizedApiError({
      message: fallbackMessages[status] || `Request failed with status ${status}.`,
      status,
      code: `HTTP_${status}`,
      retryAfterSeconds: Number.isFinite(retryAfterParsed) ? retryAfterParsed : undefined,
    });
  }

  if (error instanceof Error) {
    return new NormalizedApiError({
      message: error.message,
      status: 0,
      code: 'CLIENT_ERROR',
    });
  }

  return new NormalizedApiError({
    message: 'An unexpected error occurred.',
    status: 0,
    code: 'UNKNOWN_ERROR',
  });
}

let activeRefreshPromise: Promise<string | null> | null = null;

export async function refreshAccessTokenSingleFlight(): Promise<string | null> {
  if (activeRefreshPromise) {
    return activeRefreshPromise;
  }

  const refreshToken = getRefreshToken();
  if (!refreshToken) {
    return null;
  }

  activeRefreshPromise = (async () => {
    try {
      const resp = await axios.post<TokenResponse>(
        `${env.apiBaseUrl}/auth/refresh`,
        { refresh_token: refreshToken },
        { timeout: 10000 },
      );
      setSessionTokens(resp.data.access_token, resp.data.refresh_token);
      return resp.data.access_token;
    } catch {
      notifySessionExpired();
      return null;
    } finally {
      activeRefreshPromise = null;
    }
  })();

  return activeRefreshPromise;
}

export function createApiClient(): AxiosInstance {
  const client = axios.create({
    baseURL: env.apiBaseUrl,
    timeout: 30000,
    headers: {
      Accept: 'application/json',
    },
  });

  client.interceptors.request.use((config) => {
    const token = getAccessToken();
    if (token && config.headers) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  });

  client.interceptors.response.use(
    (response) => response,
    async (error: AxiosError) => {
      const originalConfig = error.config as RetriableConfig | undefined;
      const status = error.response?.status;
      const url = originalConfig?.url || '';

      const isAuthMutation =
        url.includes('/auth/login') ||
        url.includes('/auth/register') ||
        url.includes('/auth/refresh');

      if (status === 401 && originalConfig && !originalConfig._retry && !isAuthMutation) {
        originalConfig._retry = true;
        const freshAccess = await refreshAccessTokenSingleFlight();
        if (freshAccess && originalConfig.headers) {
          originalConfig.headers.Authorization = `Bearer ${freshAccess}`;
          return client(originalConfig);
        }
      }

      return Promise.reject(extractNormalizedError(error));
    },
  );

  return client;
}

export const apiClient = createApiClient();
