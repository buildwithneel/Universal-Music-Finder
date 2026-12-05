import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useParams } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowLeft,
  Clock,
  Copy,
  Disc3,
  ExternalLink,
  Heart,
  Share2,
  Sparkles,
} from 'lucide-react';
import { SongArtwork } from '@/components/common/SongArtwork';
import { EmptyState, ErrorState } from '@/components/common/StateViews';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/Card';
import { CardListSkeleton } from '@/components/ui/Skeleton';
import { Tooltip } from '@/components/ui/Tooltip';
import { useToast } from '@/contexts/ToastContext';
import { extractNormalizedError } from '@/lib/apiClient';
import { favoritesService, historyService, songsService } from '@/services/catalogService';
import { recognitionService } from '@/services/recognitionService';
import type { AudioAnalysisResponse, RecognitionMatchResponse } from '@/types/api';
import { formatDateTime, formatDurationMs, formatTimeRange } from '@/utils/format';

export function RecognitionResultPage() {
  const { recognitionId } = useParams<{ recognitionId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const [enrichingSongId, setEnrichingSongId] = useState<string | null>(null);
  const [analysisResult, setAnalysisResult] = useState<AudioAnalysisResponse | null>(null);

  const recQuery = useQuery({
    queryKey: ['recognitions', 'detail', recognitionId],
    queryFn: () => historyService.getById(recognitionId!),
    enabled: Boolean(recognitionId),
  });

  const favoritesQuery = useQuery({
    queryKey: ['favorites', 'lookup'],
    queryFn: () => favoritesService.list({ limit: 100, offset: 0 }),
  });

  const favoriteBySongId = useMemo(() => {
    const map = new Map<string, string>();
    for (const fav of favoritesQuery.data?.items || []) {
      if (fav.song_id) map.set(fav.song_id, fav.id);
    }
    return map;
  }, [favoritesQuery.data]);

  const toggleFavoriteMutation = useMutation({
    mutationFn: async (match: RecognitionMatchResponse) => {
      const existingFavId = favoriteBySongId.get(match.song.id);
      if (existingFavId) {
        await favoritesService.remove(existingFavId);
        return { action: 'removed' as const };
      }
      await favoritesService.add({
        song_id: match.song.id,
        recognition_id: recognitionId,
      });
      return { action: 'added' as const };
    },
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['favorites'] });
      showToast({
        title: res.action === 'added' ? 'Added to favorites' : 'Removed from favorites',
        variant: 'success',
      });
    },
    onError: (err) => {
      showToast({
        title: 'Favorites update failed',
        description: extractNormalizedError(err).message,
        variant: 'error',
      });
    },
  });

  const analyzeMediaMutation = useMutation({
    mutationFn: (mediaId: string) =>
      recognitionService.analyzeMedia(mediaId, { extract_embeddings: false }),
    onSuccess: (res) => {
      setAnalysisResult(res);
      showToast({ title: 'Audio segment breakdown complete', variant: 'success' });
    },
    onError: (err) => {
      showToast({
        title: 'Segment analysis failed',
        description: extractNormalizedError(err).message,
        variant: 'error',
      });
    },
  });

  async function handleCopyMatch(match: RecognitionMatchResponse) {
    const windowStr = formatTimeRange(match.start_time, match.end_time);
    const lines = [
      `${match.song.title} — ${match.song.artist}`,
      match.song.album ? `Album: ${match.song.album}` : null,
      `Timestamp: ${windowStr}`,
      match.song.isrc ? `ISRC: ${match.song.isrc}` : null,
      match.song.spotify_url ? `Spotify: ${match.song.spotify_url}` : null,
      match.song.apple_music_url ? `Apple Music: ${match.song.apple_music_url}` : null,
      match.song.youtube_url ? `YouTube: ${match.song.youtube_url}` : null,
    ].filter(Boolean);
    try {
      await navigator.clipboard.writeText(lines.join('\n'));
      showToast({ title: 'Song details copied to clipboard', variant: 'success' });
    } catch {
      showToast({ title: 'Clipboard unavailable in this browser', variant: 'warning' });
    }
  }

  async function handleShareResult() {
    const shareUrl = window.location.href;
    if (navigator.share) {
      try {
        await navigator.share({
          title: 'Universal Music Finder Recognition',
          url: shareUrl,
        });
        return;
      } catch {
        // Fallback smoothly to clipboard
      }
    }
    try {
      await navigator.clipboard.writeText(shareUrl);
      showToast({ title: 'Result link copied to clipboard', variant: 'success' });
    } catch {
      showToast({ title: 'Unable to copy link', variant: 'warning' });
    }
  }

  async function handleEnrichSong(songId: string) {
    setEnrichingSongId(songId);
    try {
      await songsService.enrich(songId, true);
      await queryClient.invalidateQueries({ queryKey: ['recognitions', 'detail', recognitionId] });
      showToast({ title: 'Song metadata refreshed', variant: 'success' });
    } catch (err) {
      showToast({
        title: 'Metadata enrichment failed',
        description: extractNormalizedError(err).message,
        variant: 'error',
      });
    } finally {
      setEnrichingSongId(null);
    }
  }

  if (recQuery.isLoading) {
    return <CardListSkeleton count={3} />;
  }

  if (recQuery.isError) {
    return (
      <ErrorState
        message={extractNormalizedError(recQuery.error).message}
        onRetry={() => void recQuery.refetch()}
        action={
          <Button variant="outline" size="sm" onClick={() => navigate('/history')}>
            Back to History
          </Button>
        }
      />
    );
  }

  const rec = recQuery.data;
  if (!rec) return null;

  const sortedMatches = [...rec.matches].sort((a, b) => a.start_time - b.start_time);
  const partialFailure =
    rec.failed_segments !== null && rec.failed_segments > 0 && sortedMatches.length > 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div className="flex items-center gap-3">
          <Button variant="outline" size="sm" onClick={() => navigate('/history')}>
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            History
          </Button>
          <div className="min-w-0">
            <h1 className="break-words text-xl font-bold tracking-tight text-slate-900 sm:text-2xl">
              {rec.original_filename || 'Recognition Result'}
            </h1>
            <p className="text-xs text-slate-500">
              {formatDateTime(rec.recognized_at || rec.created_at)}
              {rec.duration ? ` · ${Math.round(rec.duration)}s duration` : ''}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {rec.media_file_id && (
            <Button
              variant="outline"
              size="sm"
              isLoading={analyzeMediaMutation.isPending}
              onClick={() => analyzeMediaMutation.mutate(rec.media_file_id!)}
            >
              <Sparkles className="h-4 w-4" aria-hidden="true" />
              Analyze Segments
            </Button>
          )}
          <Button variant="outline" size="sm" onClick={() => void handleShareResult()}>
            <Share2 className="h-4 w-4" aria-hidden="true" />
            Share Result
          </Button>
        </div>
      </div>

      {/* Recognition Metadata Strip */}
      <Card>
        <CardContent className="flex flex-wrap items-center gap-4 p-4 text-xs text-slate-600">
          <div className="flex items-center gap-1.5">
            <span className="font-semibold text-slate-800">Status:</span>
            <Badge
              variant={
                rec.status === 'matched'
                  ? 'success'
                  : rec.status === 'failed'
                    ? 'danger'
                    : 'warning'
              }
            >
              {rec.status}
            </Badge>
          </div>
          {rec.provider && (
            <div>
              <span className="font-semibold text-slate-800">Provider(s):</span> {rec.provider}
            </div>
          )}
          {rec.total_segments !== null && (
            <div>
              <span className="font-semibold text-slate-800">Segments:</span>{' '}
              {rec.processed_segments ?? 0}/{rec.total_segments} recognized
              {rec.skipped_segments ? ` · ${rec.skipped_segments} filtered (speech/silence)` : ''}
            </div>
          )}
        </CardContent>
      </Card>

      {partialFailure && (
        <div
          role="status"
          className="flex items-start gap-3 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900"
        >
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-amber-600" aria-hidden="true" />
          <p>
            Partial result: {rec.failed_segments} segment(s) encountered provider issues while{' '}
            {sortedMatches.length} song occurrence(s) were matched successfully.
          </p>
        </div>
      )}

      {rec.status === 'failed' ? (
        <ErrorState
          title="Recognition failed"
          message={rec.error_message || 'Music recognition could not complete for this file.'}
          action={
            <Button size="sm" onClick={() => navigate('/recognize')}>
              Upload Another File
            </Button>
          }
        />
      ) : sortedMatches.length === 0 ? (
        <EmptyState
          icon={<Disc3 className="h-6 w-6" />}
          title="No matching songs identified"
          description="Providers did not match any tracks in the analyzed segments. Try uploading a clearer audio section."
          action={
            <Button size="sm" onClick={() => navigate('/recognize')}>
              Try Another Recording
            </Button>
          }
        />
      ) : (
        <div className="space-y-4">
          <h2 className="text-base font-semibold text-slate-900">
            Detected Songs Timeline ({sortedMatches.length} occurrence{sortedMatches.length === 1 ? '' : 's'})
          </h2>

          {sortedMatches.map((match) => {
            const isFavorited = favoriteBySongId.has(match.song.id);
            const hasSegmentApprox =
              match.segment_start_time !== null && match.segment_end_time !== null;
            const durText = formatDurationMs(match.song.duration_ms);

            return (
              <Card key={match.id} className="overflow-hidden">
                <CardContent className="p-5 sm:p-6">
                  <div className="flex flex-col justify-between gap-4 sm:flex-row">
                    <div className="flex min-w-0 gap-4">
                      <SongArtwork url={match.song.artwork_url} title={match.song.title} size="lg" />
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="text-lg font-bold text-slate-900">{match.song.title}</h3>
                          <Badge variant="brand">{match.provider}</Badge>
                          {match.confidence !== null && (
                            <Badge variant="signal">Score {Math.round(match.confidence)}%</Badge>
                          )}
                        </div>
                        <p className="text-sm font-medium text-slate-700">{match.song.artist}</p>
                        <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-500">
                          {match.song.album && <span>Album: {match.song.album}</span>}
                          {match.song.release_date && <span>Released: {match.song.release_date}</span>}
                          {durText && <span>Track length: {durText}</span>}
                          {match.song.isrc && (
                            <span className="font-mono">ISRC: {match.song.isrc}</span>
                          )}
                        </div>
                      </div>
                    </div>

                    <div className="flex shrink-0 flex-col items-start gap-2 sm:items-end">
                      <div className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 font-mono text-xs font-semibold text-white">
                        <Clock className="h-3.5 w-3.5 text-signal-500" aria-hidden="true" />
                        <span>{formatTimeRange(match.start_time, match.end_time)}</span>
                      </div>

                      {hasSegmentApprox && (
                        <Tooltip content="Analyzed audio segment window used when provider did not report exact track end offsets">
                          <span className="font-mono text-[11px] text-slate-500">
                            Analyzed segment: {formatTimeRange(match.segment_start_time!, match.segment_end_time)}
                          </span>
                        </Tooltip>
                      )}
                    </div>
                  </div>

                  {/* External Links & Actions */}
                  <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
                    <div className="flex flex-wrap gap-2">
                      {match.song.spotify_url && (
                        <a
                          href={match.song.spotify_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                        >
                          Spotify <ExternalLink className="h-3 w-3" aria-hidden="true" />
                        </a>
                      )}
                      {match.song.apple_music_url && (
                        <a
                          href={match.song.apple_music_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                        >
                          Apple Music <ExternalLink className="h-3 w-3" aria-hidden="true" />
                        </a>
                      )}
                      {match.song.youtube_url && (
                        <a
                          href={match.song.youtube_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                        >
                          YouTube <ExternalLink className="h-3 w-3" aria-hidden="true" />
                        </a>
                      )}
                      {match.song.song_link && (
                        <a
                          href={match.song.song_link}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                        >
                          Song Link <ExternalLink className="h-3 w-3" aria-hidden="true" />
                        </a>
                      )}
                    </div>

                    <div className="flex flex-wrap gap-2">
                      <Button
                        size="sm"
                        variant={isFavorited ? 'primary' : 'outline'}
                        disabled={toggleFavoriteMutation.isPending}
                        onClick={() => toggleFavoriteMutation.mutate(match)}
                      >
                        <Heart
                          className={`h-3.5 w-3.5 ${isFavorited ? 'fill-current' : ''}`}
                          aria-hidden="true"
                        />
                        {isFavorited ? 'Favorited' : 'Favorite'}
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        isLoading={enrichingSongId === match.song.id}
                        onClick={() => void handleEnrichSong(match.song.id)}
                      >
                        <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                        Enrich Metadata
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => void handleCopyMatch(match)}
                      >
                        <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                        Copy
                      </Button>
                    </div>
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      {analysisResult && (
        <Card>
          <CardHeader>
            <CardTitle>AI/ML Segment Analysis</CardTitle>
            <CardDescription>
              Classifier: {analysisResult.classifier_model_name} · Total segments:{' '}
              {analysisResult.total_segments} (Music {analysisResult.music_segments}, Mixed{' '}
              {analysisResult.mixed_segments}, Speech {analysisResult.speech_segments}, Silence{' '}
              {analysisResult.silence_segments})
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {analysisResult.segments.map((seg) => (
                <div
                  key={seg.id}
                  className="flex items-center justify-between rounded-xl border border-slate-200 px-3 py-2 text-xs"
                >
                  <span className="font-mono text-slate-700">
                    {formatTimeRange(seg.start_time, seg.end_time)}
                  </span>
                  <Badge variant={seg.label === 'music' || seg.label === 'mixed' ? 'signal' : 'neutral'}>
                    {seg.label}
                  </Badge>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
