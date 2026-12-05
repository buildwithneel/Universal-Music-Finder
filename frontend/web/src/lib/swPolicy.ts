export interface RequestLike {
  method: string;
  mode?: string;
  headers?: { has: (name: string) => boolean };
}

/**
 * Pure cache-safety policy shared with the service worker:
 * Never cache API calls, non-GET uploads/mutations, Authorization-bearing
 * requests, or cross-origin resources in shared Cache Storage.
 */
export function shouldBypassSharedCache(
  url: URL,
  request: RequestLike,
  appOrigin: string,
): boolean {
  if (request.method.toUpperCase() !== 'GET') {
    return true;
  }
  if (request.headers?.has('authorization')) {
    return true;
  }
  if (url.origin !== appOrigin) {
    return true;
  }
  if (url.pathname.startsWith('/api/')) {
    return true;
  }
  return false;
}

export function isOfflineEligibleNavigation(
  url: URL,
  request: RequestLike,
  appOrigin: string,
): boolean {
  if (shouldBypassSharedCache(url, request, appOrigin)) {
    return false;
  }
  return request.mode === 'navigate';
}
