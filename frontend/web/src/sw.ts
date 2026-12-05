import { clientsClaim } from 'workbox-core';
import {
  cleanupOutdatedCaches,
  matchPrecache,
  precacheAndRoute,
  type PrecacheEntry,
} from 'workbox-precaching';
import { registerRoute, setDefaultHandler } from 'workbox-routing';
import { NetworkOnly } from 'workbox-strategies';
import { isOfflineEligibleNavigation } from '@/lib/swPolicy';

interface SwGlobalScopeMinimal {
  __WB_MANIFEST: Array<PrecacheEntry | string>;
  location: Location;
  skipWaiting: () => Promise<void>;
  addEventListener: (
    type: 'message',
    listener: (event: { data?: { type?: string } }) => void,
  ) => void;
}

declare const self: SwGlobalScopeMinimal;

// Static assets only (JS/CSS/icons/offline.html) — never private API payloads or uploads.
precacheAndRoute(self.__WB_MANIFEST);
cleanupOutdatedCaches();

// Safe session behavior: claim clients once activated, but ONLY skipWaiting when explicitly requested.
clientsClaim();

self.addEventListener('message', (event) => {
  if (event.data?.type === 'SKIP_WAITING') {
    void self.skipWaiting();
  }
});

// Explicit network-only default handler prevents accidental runtime caching of API, auth, or media requests.
setDefaultHandler(new NetworkOnly());

// Top-level navigations hit the network cleanly when online and serve /offline.html when offline.
registerRoute(
  ({ url, request }) => isOfflineEligibleNavigation(url, request, self.location.origin),
  async ({ request }) => {
    try {
      return await fetch(request);
    } catch {
      const fallback = await matchPrecache('/offline.html');
      if (fallback) {
        return fallback;
      }
      return new Response('Offline — please reconnect to use Universal Music Finder.', {
        status: 503,
        headers: { 'Content-Type': 'text/plain; charset=utf-8' },
      });
    }
  },
);
