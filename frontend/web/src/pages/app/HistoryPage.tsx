import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, History, Search, Trash2 } from 'lucide-react';
import { SongArtwork } from '@/components/common/SongArtwork';
import { EmptyState, ErrorState } from '@/components/common/StateViews';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardContent } from '@/components/ui/Card';
import { Dialog } from '@/components/ui/Dialog';
import { CardListSkeleton } from '@/components/ui/Skeleton';
import { useToast } from '@/contexts/ToastContext';
import { extractNormalizedError } from '@/lib/apiClient';
import { historyService } from '@/services/catalogService';
import type { RecognitionStatus } from '@/types/api';
import { formatDateTime } from '@/utils/format';

const PAGE_SIZE = 10;

export function HistoryPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const [searchInput, setSearchInput] = useState('');
  const [appliedSearch, setAppliedSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<RecognitionStatus | ''>('');
  const [sortOrder, setSortOrder] = useState<'newest' | 'oldest'>('newest');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [offset, setOffset] = useState(0);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const historyQuery = useQuery({
    queryKey: ['history', 'list', { appliedSearch, statusFilter, sortOrder, dateFrom, dateTo, offset }],
    queryFn: () =>
      historyService.list({
        limit: PAGE_SIZE,
        offset,
        sort_order: sortOrder,
        status: statusFilter || undefined,
        search: appliedSearch || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
      }),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => historyService.delete(id),
    onSuccess: () => {
      setConfirmDeleteId(null);
      void queryClient.invalidateQueries({ queryKey: ['history'] });
      showToast({ title: 'History entry deleted', variant: 'info' });
    },
    onError: (err) => {
      showToast({
        title: 'Delete failed',
        description: extractNormalizedError(err).message,
        variant: 'error',
      });
    },
  });

  function applyFilters(e: React.FormEvent) {
    e.preventDefault();
    setOffset(0);
    setAppliedSearch(searchInput.trim());
  }

  function resetFilters() {
    setSearchInput('');
    setAppliedSearch('');
    setStatusFilter('');
    setSortOrder('newest');
    setDateFrom('');
    setDateTo('');
    setOffset(0);
  }

  const data = historyQuery.data;

  return (
    <div className="space-y-6">
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Recognition History</h1>
          <p className="mt-1 text-sm text-slate-500">
            Search past uploads, filter by recognition outcome or date, and inspect full song timelines.
          </p>
        </div>
        <Button onClick={() => navigate('/recognize')}>Recognize New Media</Button>
      </div>

      {/* Filters */}
      <Card>
        <CardContent className="p-4">
          <form onSubmit={applyFilters} className="grid gap-3 md:grid-cols-12">
            <div className="relative md:col-span-4">
              <Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-slate-400" aria-hidden="true" />
              <input
                type="search"
                aria-label="Search by song title or artist"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search title or artist…"
                className="min-h-[44px] w-full rounded-xl border border-slate-300 bg-white py-2 pl-9 pr-3 text-base sm:text-sm text-slate-900 placeholder:text-slate-400"
              />
            </div>

            <select
              aria-label="Filter by recognition status"
              value={statusFilter}
              onChange={(e) => {
                setOffset(0);
                setStatusFilter(e.target.value as RecognitionStatus | '');
              }}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 py-2 text-base sm:text-sm text-slate-800 md:col-span-2"
            >
              <option value="">All statuses</option>
              <option value="matched">Matched</option>
              <option value="no_match">No Match</option>
              <option value="failed">Failed</option>
              <option value="processing">Processing</option>
            </select>

            <select
              aria-label="Sort history"
              value={sortOrder}
              onChange={(e) => {
                setOffset(0);
                setSortOrder(e.target.value as 'newest' | 'oldest');
              }}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 py-2 text-base sm:text-sm text-slate-800 md:col-span-2"
            >
              <option value="newest">Newest first</option>
              <option value="oldest">Oldest first</option>
            </select>

            <input
              type="date"
              aria-label="From date"
              value={dateFrom}
              onChange={(e) => {
                setOffset(0);
                setDateFrom(e.target.value);
              }}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 py-2 text-base sm:text-sm text-slate-800 md:col-span-2"
            />
            <input
              type="date"
              aria-label="To date"
              value={dateTo}
              onChange={(e) => {
                setOffset(0);
                setDateTo(e.target.value);
              }}
              className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 py-2 text-base sm:text-sm text-slate-800 md:col-span-2"
            />

            <div className="flex gap-2 md:col-span-12">
              <Button type="submit" size="sm">Apply Filters</Button>
              <Button type="button" variant="ghost" size="sm" onClick={resetFilters}>
                Reset
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {historyQuery.isLoading ? (
        <CardListSkeleton count={4} />
      ) : historyQuery.isError ? (
        <ErrorState
          message={extractNormalizedError(historyQuery.error).message}
          onRetry={() => void historyQuery.refetch()}
        />
      ) : !data?.items.length ? (
        <EmptyState
          icon={<History className="h-6 w-6" />}
          title="No recognition records found"
          description={
            appliedSearch || statusFilter || dateFrom || dateTo
              ? 'No history entries match your current filters.'
              : 'Upload and process media files to start building recognition history.'
          }
          action={
            appliedSearch || statusFilter ? (
              <Button variant="outline" size="sm" onClick={resetFilters}>
                Clear Filters
              </Button>
            ) : (
              <Button size="sm" onClick={() => navigate('/recognize')}>
                Recognize Media
              </Button>
            )
          }
        />
      ) : (
        <>
          <div className="space-y-3">
            {data.items.map((item) => {
              const first = item.matches[0];
              return (
                <Card key={item.id}>
                  <CardContent className="flex flex-col justify-between gap-4 p-5 sm:flex-row sm:items-center">
                    <div className="flex min-w-0 items-center gap-3.5">
                      <SongArtwork
                        url={first?.song.artwork_url}
                        title={first?.song.title || item.original_filename || 'Media'}
                      />
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <h2 className="truncate text-sm font-bold text-slate-900">
                            {first
                              ? `${first.song.title} — ${first.song.artist}`
                              : item.original_filename || 'Media Upload'}
                          </h2>
                          <Badge
                            variant={
                              item.status === 'matched'
                                ? 'success'
                                : item.status === 'failed'
                                  ? 'danger'
                                  : 'warning'
                            }
                          >
                            {item.status}
                          </Badge>
                        </div>
                        <p className="mt-1 text-xs text-slate-500">
                          {item.original_filename || 'Upload'} · {item.matches.length} match
                          {item.matches.length === 1 ? '' : 'es'} ·{' '}
                          {formatDateTime(item.recognized_at || item.created_at)}
                        </p>
                      </div>
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => navigate(`/recognitions/${item.id}`)}
                      >
                        Details
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        aria-label={`Delete recognition ${item.id}`}
                        onClick={() => setConfirmDeleteId(item.id)}
                      >
                        <Trash2 className="h-4 w-4 text-red-600" aria-hidden="true" />
                      </Button>
                    </div>
                  </CardContent>
                </Card>
              );
            })}
          </div>

          <div className="flex flex-col items-center justify-between gap-3 pt-2 text-sm text-slate-600 sm:flex-row">
            <span>
              Page {data.page ?? 1} of {Math.max(1, data.total_pages ?? 1)} · {data.total} total record(s)
            </span>
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={offset === 0}
                onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
              >
                Previous
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={!data.has_more}
                onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
              >
                Next
              </Button>
            </div>
          </div>
        </>
      )}

      <Dialog
        open={Boolean(confirmDeleteId)}
        onClose={() => setConfirmDeleteId(null)}
        title="Delete recognition record?"
        description="This permanently removes the recognition timeline entry from your history."
      >
        <div className="flex justify-end gap-2">
          <Button variant="outline" size="sm" onClick={() => setConfirmDeleteId(null)}>
            Cancel
          </Button>
          <Button
            variant="danger"
            size="sm"
            isLoading={deleteMutation.isPending}
            onClick={() => confirmDeleteId && deleteMutation.mutate(confirmDeleteId)}
          >
            Delete
          </Button>
        </div>
      </Dialog>
    </div>
  );
}
