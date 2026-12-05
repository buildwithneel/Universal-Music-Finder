import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from 'react-router-dom';
import {
  Activity,
  ArrowRight,
  AudioWaveform,
  Heart,
  History,
  Upload,
  XCircle,
} from 'lucide-react';
import { SongArtwork } from '@/components/common/SongArtwork';
import { EmptyState, ErrorState } from '@/components/common/StateViews';
import { Badge, type BadgeVariant } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/Card';
import { CardListSkeleton } from '@/components/ui/Skeleton';
import { useAuth } from '@/contexts/AuthContext';
import { useToast } from '@/contexts/ToastContext';
import { extractNormalizedError } from '@/lib/apiClient';
import { favoritesService, historyService } from '@/services/catalogService';
import { jobsService } from '@/services/recognitionService';
import { formatDateTime } from '@/utils/format';

function statusBadgeVariant(status: string): BadgeVariant {
  if (status === 'matched' || status === 'completed') return 'success';
  if (status === 'processing' || status === 'queued') return 'brand';
  if (status === 'no_match' || status === 'cancelled') return 'warning';
  if (status === 'failed') return 'danger';
  return 'neutral';
}

export function DashboardPage() {
  const { user } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const historyQuery = useQuery({
    queryKey: ['history', 'dashboard'],
    queryFn: () => historyService.list({ limit: 5, offset: 0, sort_order: 'newest' }),
  });

  const favoritesQuery = useQuery({
    queryKey: ['favorites', 'dashboard'],
    queryFn: () => favoritesService.list({ limit: 4, offset: 0, sort_order: 'newest' }),
  });

  const jobsQuery = useQuery({
    queryKey: ['jobs', 'dashboard'],
    queryFn: () => jobsService.list({ limit: 5, offset: 0 }),
    refetchInterval: (query) => {
      const hasActive = query.state.data?.items.some(
        (j) => j.status === 'queued' || j.status === 'processing',
      );
      return hasActive ? 2500 : false;
    },
  });

  const cancelJobMutation = useMutation({
    mutationFn: (jobId: string) => jobsService.cancel(jobId),
    onSuccess: () => {
      showToast({ title: 'Job cancelled', variant: 'info' });
      void queryClient.invalidateQueries({ queryKey: ['jobs'] });
    },
    onError: (err) => {
      showToast({ title: 'Unable to cancel job', description: extractNormalizedError(err).message, variant: 'error' });
    },
  });

  return (
    <div className="space-y-6">
      {/* Welcome Header */}
      <div className="flex flex-col justify-between gap-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-card sm:flex-row sm:items-center">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">
            Welcome back{user?.full_name ? `, ${user.full_name}` : ''}
          </h1>
          <p className="mt-1 text-sm text-slate-500">
            Upload audio or video recordings to identify tracks, review timelines, and organize favorites.
          </p>
        </div>
        <div className="flex flex-wrap gap-3">
          <Button onClick={() => navigate('/recognize')}>
            <Upload className="h-4 w-4" aria-hidden="true" />
            Recognize Media
          </Button>
          <Button variant="outline" onClick={() => navigate('/history')}>
            <History className="h-4 w-4" aria-hidden="true" />
            History
          </Button>
        </div>
      </div>

      {/* Real Backend Summary Counters */}
      <div className="grid gap-4 sm:grid-cols-3">
        <Card>
          <CardContent className="flex items-center justify-between p-5">
            <div>
              <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                Total Recognitions
              </p>
              <p className="mt-1 text-2xl font-bold text-slate-900">
                {historyQuery.isLoading ? '—' : historyQuery.data?.total ?? 0}
              </p>
            </div>
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-brand-50 text-brand-600">
              <AudioWaveform className="h-5 w-5" aria-hidden="true" />
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="flex items-center justify-between p-5">
            <div>
              <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                Saved Favorites
              </p>
              <p className="mt-1 text-2xl font-bold text-slate-900">
                {favoritesQuery.isLoading ? '—' : favoritesQuery.data?.total ?? 0}
              </p>
            </div>
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-signal-50 text-signal-600">
              <Heart className="h-5 w-5" aria-hidden="true" />
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="flex items-center justify-between p-5">
            <div>
              <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                Background Jobs
              </p>
              <p className="mt-1 text-2xl font-bold text-slate-900">
                {jobsQuery.isLoading ? '—' : jobsQuery.data?.total ?? 0}
              </p>
            </div>
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-slate-100 text-slate-700">
              <Activity className="h-5 w-5" aria-hidden="true" />
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Main Grid */}
      <div className="grid gap-6 lg:grid-cols-12">
        {/* Recent Recognition Activity */}
        <Card className="lg:col-span-7">
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle>Recent Recognition Activity</CardTitle>
              <CardDescription>Latest analyzed uploads and matched tracks</CardDescription>
            </div>
            <Link to="/history" className="text-xs font-semibold text-brand-600 hover:text-brand-700">
              View all →
            </Link>
          </CardHeader>
          <CardContent>
            {historyQuery.isLoading ? (
              <CardListSkeleton count={3} />
            ) : historyQuery.isError ? (
              <ErrorState
                message={extractNormalizedError(historyQuery.error).message}
                onRetry={() => void historyQuery.refetch()}
              />
            ) : !historyQuery.data?.items.length ? (
              <EmptyState
                icon={<AudioWaveform className="h-5 w-5" />}
                title="No recognitions yet"
                description="Upload an audio or video file to identify songs with timeline timestamps."
                action={
                  <Button size="sm" onClick={() => navigate('/recognize')}>
                    Start First Recognition
                  </Button>
                }
              />
            ) : (
              <div className="divide-y divide-slate-100">
                {historyQuery.data.items.map((rec) => {
                  const firstMatch = rec.matches[0];
                  return (
                    <div
                      key={rec.id}
                      className="flex items-center justify-between gap-4 py-3.5 first:pt-0 last:pb-0"
                    >
                      <div className="flex min-w-0 items-center gap-3">
                        <SongArtwork
                          url={firstMatch?.song.artwork_url}
                          title={firstMatch?.song.title || rec.original_filename || 'Media'}
                          size="sm"
                        />
                        <div className="min-w-0">
                          <p className="truncate text-sm font-semibold text-slate-900">
                            {firstMatch
                              ? `${firstMatch.song.title} — ${firstMatch.song.artist}`
                              : rec.original_filename || 'Uploaded Media'}
                          </p>
                          <p className="text-xs text-slate-500">
                            {rec.matches.length > 1
                              ? `${rec.matches.length} song occurrences · `
                              : ''}
                            {formatDateTime(rec.recognized_at || rec.created_at)}
                          </p>
                        </div>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        <Badge variant={statusBadgeVariant(rec.status)}>{rec.status}</Badge>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => navigate(`/recognitions/${rec.id}`)}
                          aria-label={`View recognition ${rec.id}`}
                        >
                          <ArrowRight className="h-4 w-4" aria-hidden="true" />
                        </Button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </CardContent>
        </Card>

        {/* Favorites + Job Progress Column */}
        <div className="space-y-6 lg:col-span-5">
          {/* Background Jobs */}
          <Card>
            <CardHeader>
              <CardTitle>Background Processing Jobs</CardTitle>
              <CardDescription>Live pipeline status and progress</CardDescription>
            </CardHeader>
            <CardContent>
              {jobsQuery.isLoading ? (
                <CardListSkeleton count={2} />
              ) : jobsQuery.isError ? (
                <ErrorState
                  message={extractNormalizedError(jobsQuery.error).message}
                  onRetry={() => void jobsQuery.refetch()}
                />
              ) : !jobsQuery.data?.items.length ? (
                <p className="text-sm text-slate-500">No background jobs recorded yet.</p>
              ) : (
                <div className="space-y-3">
                  {jobsQuery.data.items.map((job) => {
                    const active = job.status === 'queued' || job.status === 'processing';
                    return (
                      <div key={job.id} className="rounded-xl border border-slate-200 p-3">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-semibold text-slate-800">{job.job_type}</span>
                          <Badge variant={statusBadgeVariant(job.status)}>{job.status}</Badge>
                        </div>
                        <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                          <div
                            className="h-full bg-brand-600 transition-all"
                            style={{ width: `${job.progress}%` }}
                          />
                        </div>
                        <div className="mt-1.5 flex items-center justify-between text-xs text-slate-500">
                          <span>
                            {job.current_step || job.status} ({job.progress}%)
                          </span>
                          <div className="flex items-center gap-2">
                            {job.recognition_id && (
                              <Link
                                to={`/recognitions/${job.recognition_id}`}
                                className="font-medium text-brand-600 hover:underline"
                              >
                                View result
                              </Link>
                            )}
                            {active && (
                              <button
                                type="button"
                                onClick={() => cancelJobMutation.mutate(job.id)}
                                className="inline-flex items-center gap-1 text-red-600 hover:underline"
                              >
                                <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                                Cancel
                              </button>
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </CardContent>
          </Card>

          {/* Recent Favorites */}
          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <div>
                <CardTitle>Favorite Songs</CardTitle>
                <CardDescription>Quick access to saved tracks</CardDescription>
              </div>
              <Link to="/favorites" className="text-xs font-semibold text-brand-600 hover:text-brand-700">
                Manage →
              </Link>
            </CardHeader>
            <CardContent>
              {favoritesQuery.isLoading ? (
                <CardListSkeleton count={2} />
              ) : favoritesQuery.isError ? (
                <ErrorState
                  message={extractNormalizedError(favoritesQuery.error).message}
                  onRetry={() => void favoritesQuery.refetch()}
                />
              ) : !favoritesQuery.data?.items.length ? (
                <p className="text-sm text-slate-500">
                  No favorites saved yet. Bookmark tracks from any recognition result.
                </p>
              ) : (
                <div className="space-y-3">
                  {favoritesQuery.data.items.map((fav) => {
                    const title = fav.song?.title || fav.song_snapshot?.title || 'Unavailable Song';
                    const artist = fav.song?.artist || fav.song_snapshot?.artist || 'Unknown Artist';
                    return (
                      <div key={fav.id} className="flex items-center justify-between gap-3">
                        <div className="flex min-w-0 items-center gap-2.5">
                          <SongArtwork url={fav.song?.artwork_url} title={title} size="sm" />
                          <div className="min-w-0">
                            <p className="truncate text-sm font-medium text-slate-900">{title}</p>
                            <p className="truncate text-xs text-slate-500">{artist}</p>
                          </div>
                        </div>
                        {fav.recognition_id && (
                          <Link
                            to={`/recognitions/${fav.recognition_id}`}
                            className="shrink-0 text-xs font-medium text-brand-600 hover:underline"
                          >
                            Source
                          </Link>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
