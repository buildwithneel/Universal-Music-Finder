import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { ExternalLink, Heart, Search, Trash2 } from 'lucide-react';
import { SongArtwork } from '@/components/common/SongArtwork';
import { EmptyState, ErrorState } from '@/components/common/StateViews';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardContent } from '@/components/ui/Card';
import { CardListSkeleton } from '@/components/ui/Skeleton';
import { useToast } from '@/contexts/ToastContext';
import { extractNormalizedError } from '@/lib/apiClient';
import { favoritesService } from '@/services/catalogService';
import { formatDateTime } from '@/utils/format';

const PAGE_SIZE = 12;

export function FavoritesPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const [offset, setOffset] = useState(0);
  const [sortOrder, setSortOrder] = useState<'newest' | 'oldest'>('newest');
  const [filterText, setFilterText] = useState('');
  const [removingId, setRemovingId] = useState<string | null>(null);

  const favQuery = useQuery({
    queryKey: ['favorites', 'list', { offset, sortOrder }],
    queryFn: () => favoritesService.list({ limit: PAGE_SIZE, offset, sort_order: sortOrder }),
  });

  const removeMutation = useMutation({
    mutationFn: (favId: string) => favoritesService.remove(favId),
    onMutate: (favId) => setRemovingId(favId),
    onSettled: () => setRemovingId(null),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['favorites'] });
      showToast({ title: 'Removed from favorites', variant: 'info' });
    },
    onError: (err) => {
      showToast({
        title: 'Unable to remove favorite',
        description: extractNormalizedError(err).message,
        variant: 'error',
      });
    },
  });

  const filteredItems = useMemo(() => {
    const items = favQuery.data?.items || [];
    const q = filterText.trim().toLowerCase();
    if (!q) return items;
    return items.filter((fav) => {
      const title = (fav.song?.title || fav.song_snapshot?.title || '').toLowerCase();
      const artist = (fav.song?.artist || fav.song_snapshot?.artist || '').toLowerCase();
      return title.includes(q) || artist.includes(q);
    });
  }, [favQuery.data, filterText]);

  const data = favQuery.data;

  return (
    <div className="space-y-6">
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Favorite Songs</h1>
          <p className="mt-1 text-sm text-slate-500">
            Bookmarked tracks synchronized with your backend account.
          </p>
        </div>
        <Button onClick={() => navigate('/recognize')}>Recognize More Music</Button>
      </div>

      <Card>
        <CardContent className="flex flex-col gap-3 p-4 sm:flex-row">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-slate-400" aria-hidden="true" />
            <input
              type="search"
              aria-label="Filter loaded favorites"
              value={filterText}
              onChange={(e) => setFilterText(e.target.value)}
              placeholder="Filter current page by title or artist…"
              className="min-h-[44px] w-full rounded-xl border border-slate-300 bg-white py-2 pl-9 pr-3 text-base sm:text-sm text-slate-900 placeholder:text-slate-400"
            />
          </div>
          <select
            aria-label="Sort favorites"
            value={sortOrder}
            onChange={(e) => {
              setOffset(0);
              setSortOrder(e.target.value as 'newest' | 'oldest');
            }}
            className="min-h-[44px] rounded-xl border border-slate-300 bg-white px-3 py-2 text-base sm:text-sm text-slate-800"
          >
            <option value="newest">Newest saved first</option>
            <option value="oldest">Oldest saved first</option>
          </select>
        </CardContent>
      </Card>

      {favQuery.isLoading ? (
        <CardListSkeleton count={3} />
      ) : favQuery.isError ? (
        <ErrorState
          message={extractNormalizedError(favQuery.error).message}
          onRetry={() => void favQuery.refetch()}
        />
      ) : !filteredItems.length ? (
        <EmptyState
          icon={<Heart className="h-6 w-6" />}
          title="No favorite songs yet"
          description="Save tracks directly from any recognition results timeline to revisit them quickly."
          action={
            <Button size="sm" onClick={() => navigate('/history')}>
              Browse History
            </Button>
          }
        />
      ) : (
        <>
          <div className="grid gap-4 sm:grid-cols-2">
            {filteredItems.map((fav) => {
              const title = fav.song?.title || fav.song_snapshot?.title || 'Unavailable Song';
              const artist = fav.song?.artist || fav.song_snapshot?.artist || 'Unknown Artist';
              const album = fav.song?.album || fav.song_snapshot?.album;

              return (
                <Card key={fav.id}>
                  <CardContent className="flex h-full flex-col justify-between gap-4 p-5">
                    <div className="flex gap-3.5">
                      <SongArtwork url={fav.song?.artwork_url} title={title} size="md" />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <h2 className="truncate text-base font-bold text-slate-900">{title}</h2>
                          {!fav.song_available && <Badge variant="warning">Catalog Unavailable</Badge>}
                        </div>
                        <p className="truncate text-sm text-slate-700">{artist}</p>
                        {album && <p className="truncate text-xs text-slate-500">{album}</p>}
                        <p className="mt-1 text-xs text-slate-400">
                          Saved {formatDateTime(fav.created_at)}
                        </p>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3">
                      <div className="flex flex-wrap gap-2">
                        {fav.song?.spotify_url && (
                          <a
                            href={fav.song.spotify_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 text-xs font-medium text-brand-600 hover:underline"
                          >
                            Spotify <ExternalLink className="h-3 w-3" aria-hidden="true" />
                          </a>
                        )}
                        {fav.recognition_id && (
                          <button
                            type="button"
                            onClick={() => navigate(`/recognitions/${fav.recognition_id}`)}
                            className="text-xs font-medium text-slate-600 hover:text-slate-900 hover:underline"
                          >
                            View Recognition
                          </button>
                        )}
                      </div>

                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={removingId === fav.id}
                        isLoading={removingId === fav.id}
                        aria-label={`Remove ${title} from favorites`}
                        onClick={() => removeMutation.mutate(fav.id)}
                      >
                        <Trash2 className="h-4 w-4 text-red-600" aria-hidden="true" />
                        Remove
                      </Button>
                    </div>
                  </CardContent>
                </Card>
              );
            })}
          </div>

          {data && (
            <div className="flex items-center justify-between pt-2 text-sm text-slate-600">
              <span>
                Page {data.page ?? 1} of {Math.max(1, data.total_pages ?? 1)} · {data.total} favorite(s)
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
          )}
        </>
      )}
    </div>
  );
}
