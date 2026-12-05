/**
 * Session token manager tailored to the FastAPI backend's JWT JSON transport.
 *
 * Trade-offs:
 * - Access tokens are short-lived (15 min default) and held strictly in memory.
 * - Because the FastAPI backend returns refresh tokens in JSON rather than HttpOnly
 *   cookies, the refresh token is stored either in sessionStorage (default, cleared on
 *   tab close) or localStorage (when user opts into "Keep me signed in").
 * - Raw tokens are never written to console or telemetry logs.
 */

const REFRESH_TOKEN_KEY = 'umf_refresh_token';
const PERSIST_PREF_KEY = 'umf_persist_session';

let inMemoryAccessToken: string | null = null;
let inMemoryRefreshToken: string | null = null;

export function getAccessToken(): string | null {
  return inMemoryAccessToken;
}

export function getPersistPreference(): boolean {
  try {
    return window.localStorage.getItem(PERSIST_PREF_KEY) === 'true';
  } catch {
    return false;
  }
}

export function getRefreshToken(): string | null {
  if (inMemoryRefreshToken) {
    return inMemoryRefreshToken;
  }
  try {
    const fromSession = window.sessionStorage.getItem(REFRESH_TOKEN_KEY);
    if (fromSession) {
      inMemoryRefreshToken = fromSession;
      return fromSession;
    }
    const fromLocal = window.localStorage.getItem(REFRESH_TOKEN_KEY);
    if (fromLocal) {
      inMemoryRefreshToken = fromLocal;
      return fromLocal;
    }
  } catch {
    return null;
  }
  return null;
}

export function setSessionTokens(
  accessToken: string,
  refreshToken: string,
  persistAcrossTabs?: boolean,
): void {
  inMemoryAccessToken = accessToken;
  inMemoryRefreshToken = refreshToken;

  const shouldPersist =
    persistAcrossTabs !== undefined ? persistAcrossTabs : getPersistPreference();

  try {
    window.localStorage.setItem(PERSIST_PREF_KEY, shouldPersist ? 'true' : 'false');
    if (shouldPersist) {
      window.localStorage.setItem(REFRESH_TOKEN_KEY, refreshToken);
      window.sessionStorage.removeItem(REFRESH_TOKEN_KEY);
    } else {
      window.sessionStorage.setItem(REFRESH_TOKEN_KEY, refreshToken);
      window.localStorage.removeItem(REFRESH_TOKEN_KEY);
    }
  } catch {
    // Graceful degradation under storage restrictions
  }
}

export function clearSessionTokens(): void {
  inMemoryAccessToken = null;
  inMemoryRefreshToken = null;
  try {
    window.sessionStorage.removeItem(REFRESH_TOKEN_KEY);
    window.localStorage.removeItem(REFRESH_TOKEN_KEY);
  } catch {
    // Ignore storage cleanup errors
  }
}
