import { RefreshCw, WifiOff, X } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { useOnlineStatus, usePwaUpdates } from '@/hooks/usePwa';

export function PwaBanners() {
  const isOnline = useOnlineStatus();
  const { needRefresh, applyUpdate, dismissUpdate } = usePwaUpdates();

  return (
    <>
      {!isOnline && (
        <div
          role="status"
          aria-live="polite"
          className="border-b border-amber-200 bg-amber-50 px-4 py-2.5 text-xs font-medium text-amber-900 sm:px-6"
        >
          <div className="mx-auto flex max-w-7xl items-center gap-2">
            <WifiOff className="h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
            <span>
              You are offline. Static app screens remain available, but uploads, sign-in, and song
              recognition require an internet connection.
            </span>
          </div>
        </div>
      )}

      {needRefresh && (
        <div
          role="region"
          aria-label="Application update notification"
          className="fixed bottom-20 left-4 right-4 z-50 mx-auto max-w-md rounded-2xl border border-brand-200 bg-white p-4 shadow-elevated lg:bottom-4 lg:left-auto"
        >
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="text-sm font-semibold text-slate-900">App update ready</p>
              <p className="mt-0.5 text-xs text-slate-600">
                Refresh when convenient without interrupting active uploads. Your session stays intact.
              </p>
            </div>
            <button
              type="button"
              onClick={dismissUpdate}
              aria-label="Dismiss update notification"
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
          <div className="mt-3 flex justify-end gap-2">
            <Button size="sm" variant="ghost" onClick={dismissUpdate}>
              Later
            </Button>
            <Button size="sm" onClick={() => void applyUpdate()}>
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              Reload App
            </Button>
          </div>
        </div>
      )}
    </>
  );
}
