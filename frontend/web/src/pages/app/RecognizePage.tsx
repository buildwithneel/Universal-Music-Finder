import { useEffect, useRef, useState, type DragEvent } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  FileAudio,
  Link2,
  Loader2,
  RefreshCw,
  UploadCloud,
  X,
} from 'lucide-react';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/Card';
import { Input } from '@/components/ui/Input';
import { Tabs } from '@/components/ui/Tabs';
import { useToast } from '@/contexts/ToastContext';
import { useOnlineStatus } from '@/hooks/usePwa';
import { extractNormalizedError } from '@/lib/apiClient';
import { env } from '@/lib/env';
import { mediaService } from '@/services/mediaService';
import { jobsService, recognitionService } from '@/services/recognitionService';
import type { MediaResponse } from '@/types/api';
import { formatFileSize } from '@/utils/format';
import {
  SUPPORTED_ACCEPT_ATTR,
  SUPPORTED_MEDIA_EXTENSIONS,
  urlRecognitionSchema,
  validateMediaFile,
  type UrlRecognitionFormValues,
} from '@/utils/validation';

type PipelineMode = 'background' | 'direct';
type StageState = 'idle' | 'uploading' | 'queued' | 'processing' | 'recognizing' | 'completed' | 'failed' | 'cancelled';

export function RecognizePage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const initialMode = searchParams.get('mode') === 'url' ? 'url' : 'upload';
  const [activeTab, setActiveTab] = useState<'upload' | 'url'>(initialMode);
  const [pipelineMode, setPipelineMode] = useState<PipelineMode>('background');

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);

  const [stage, setStage] = useState<StageState>('idle');
  const [uploadPercent, setUploadPercent] = useState<number>(0);
  const [uploadedMedia, setUploadedMedia] = useState<MediaResponse | null>(null);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [errorCode, setErrorCode] = useState<string | null>(null);
  const [urlNotice, setUrlNotice] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const isOnline = useOnlineStatus();

  const {
    register: registerUrl,
    handleSubmit: handleUrlSubmit,
    formState: { errors: urlErrors },
  } = useForm<UrlRecognitionFormValues>({
    resolver: zodResolver(urlRecognitionSchema),
    defaultValues: { url: searchParams.get('url') || '' },
  });

  const jobPollQuery = useQuery({
    queryKey: ['jobs', 'detail', activeJobId],
    queryFn: () => jobsService.getById(activeJobId!),
    enabled: Boolean(activeJobId) && stage !== 'completed' && stage !== 'failed' && stage !== 'cancelled',
    refetchInterval: 1500,
  });

  useEffect(() => {
    const job = jobPollQuery.data;
    if (!job) return;

    if (job.status === 'queued') setStage('queued');
    if (job.status === 'processing') {
      setStage(job.current_step === 'recognizing_segments' ? 'recognizing' : 'processing');
    }
    if (job.status === 'cancelled') {
      setStage('cancelled');
      setErrorMessage('Background job was cancelled.');
    }
    if (job.status === 'failed') {
      setStage('failed');
      setErrorCode(job.error_code || 'JOB_FAILED');
      setErrorMessage(job.error_message || 'Background pipeline failed.');
    }
    if (job.status === 'completed' && job.recognition_id) {
      setStage('completed');
      void queryClient.invalidateQueries({ queryKey: ['history'] });
      void queryClient.invalidateQueries({ queryKey: ['jobs'] });
      showToast({ title: 'Recognition complete', variant: 'success' });
      navigate(`/recognitions/${job.recognition_id}`);
    }
  }, [jobPollQuery.data, navigate, queryClient, showToast]);

  function handleSelectFile(file: File | undefined) {
    setErrorMessage(null);
    setErrorCode(null);
    setStage('idle');
    setUploadedMedia(null);
    setActiveJobId(null);

    if (!file) {
      setSelectedFile(null);
      setFileError(null);
      return;
    }
    const validationErr = validateMediaFile(file);
    if (validationErr) {
      setSelectedFile(null);
      setFileError(validationErr);
      return;
    }
    setFileError(null);
    setSelectedFile(file);
  }

  function onDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer.files?.[0];
    handleSelectFile(file);
  }

  async function runRecognitionFlow(overrideMode?: PipelineMode) {
    if (!selectedFile) return;
    const modeToUse = overrideMode || pipelineMode;
    setErrorMessage(null);
    setErrorCode(null);
    setUploadPercent(0);
    setActiveJobId(null);

    try {
      let media = uploadedMedia;
      if (!media) {
        setStage('uploading');
        const controller = new AbortController();
        abortRef.current = controller;
        media = await mediaService.upload(selectedFile, {
          onUploadProgress: setUploadPercent,
          signal: controller.signal,
        });
        abortRef.current = null;
        setUploadedMedia(media);
        setUploadPercent(100);
      }

      if (modeToUse === 'background') {
        setStage('queued');
        const job = await jobsService.create(media.id, 'full_pipeline');
        setActiveJobId(job.id);
        void queryClient.invalidateQueries({ queryKey: ['jobs'] });
      } else {
        setStage('processing');
        await mediaService.process(media.id);
        setStage('recognizing');
        const recognition = await recognitionService.recognizeMedia(media.id);
        setStage('completed');
        void queryClient.invalidateQueries({ queryKey: ['history'] });
        showToast({ title: 'Recognition complete', variant: 'success' });
        navigate(`/recognitions/${recognition.id}`);
      }
    } catch (err) {
      abortRef.current = null;
      const apiErr = extractNormalizedError(err);
      if (apiErr.code === 'REQUEST_CANCELLED') {
        setStage('cancelled');
        setErrorMessage('Upload cancelled.');
        return;
      }
      setStage('failed');
      setErrorCode(apiErr.code);
      setErrorMessage(apiErr.message);
    }
  }

  async function handleCancelActive() {
    if (stage === 'uploading' && abortRef.current) {
      abortRef.current.abort();
      return;
    }
    if (activeJobId) {
      try {
        await jobsService.cancel(activeJobId);
        setStage('cancelled');
      } catch (err) {
        showToast({
          title: 'Cancel failed',
          description: extractNormalizedError(err).message,
          variant: 'error',
        });
      }
    }
  }

  function onUrlSubmit(values: UrlRecognitionFormValues) {
    setUrlNotice(
      `Validated URL "${values.url}". Server-side external URL download is not enabled on this backend deployment (and DRM/private social streams are never bypassed). Please upload the local media file instead.`,
    );
  }

  const activeJob = jobPollQuery.data;
  const isBusy =
    stage === 'uploading' ||
    stage === 'queued' ||
    stage === 'processing' ||
    stage === 'recognizing';

  return (
    <div className="space-y-6">
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Recognize Music</h1>
          <p className="mt-1 text-sm text-slate-500">
            Identify single or multiple songs with exact timeline boundaries across audio and video.
          </p>
        </div>

        <Tabs
          value={activeTab}
          onChange={(next) => {
            setActiveTab(next);
            setSearchParams({ mode: next });
          }}
          options={[
            { id: 'upload', label: 'File Upload', icon: <UploadCloud className="h-4 w-4" aria-hidden="true" /> },
            { id: 'url', label: 'Media URL', icon: <Link2 className="h-4 w-4" aria-hidden="true" /> },
          ]}
        />
      </div>

      {activeTab === 'upload' ? (
        <Card>
          <CardHeader>
            <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
              <div>
                <CardTitle>Upload Audio or Video File</CardTitle>
                <CardDescription>
                  Supported: {SUPPORTED_MEDIA_EXTENSIONS.join(', ')} (max {env.maxUploadSizeMb} MB)
                </CardDescription>
              </div>
              <div className="flex flex-col gap-1.5 sm:flex-row sm:items-center sm:gap-2 text-xs">
                <label htmlFor="pipeline-mode-select" className="font-medium text-slate-600">
                  Execution:
                </label>
                <select
                  id="pipeline-mode-select"
                  aria-label="Pipeline execution mode"
                  value={pipelineMode}
                  onChange={(e) => setPipelineMode(e.target.value as PipelineMode)}
                  disabled={isBusy}
                  className="min-h-[44px] sm:min-h-[34px] w-full sm:w-auto rounded-xl sm:rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-base sm:text-xs font-medium text-slate-800"
                >
                  <option value="background">Background Worker (Celery + Progress)</option>
                  <option value="direct">Direct Synchronous API</option>
                </select>
              </div>
            </div>
          </CardHeader>

          <CardContent className="space-y-5">
            {/* Drag & Drop Zone */}
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={onDrop}
              className={`flex flex-col items-center justify-center rounded-2xl border-2 border-dashed px-6 py-10 text-center transition-colors ${
                dragOver
                  ? 'border-brand-600 bg-brand-50/50'
                  : 'border-slate-300 bg-slate-50/50 hover:border-slate-400'
              }`}
            >
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-white text-brand-600 shadow-card">
                <UploadCloud className="h-6 w-6" aria-hidden="true" />
              </div>
              <p className="mt-3 text-sm font-semibold text-slate-900">
                Tap to choose an audio/video file, or drag &amp; drop here
              </p>
              <p className="mt-1 text-xs text-slate-500">
                Mobile recordings, voice memos, MP3, WAV, M4A, AAC, FLAC, OGG, MP4, MOV &amp; WebM
              </p>
              <input
                ref={fileInputRef}
                type="file"
                accept={SUPPORTED_ACCEPT_ATTR}
                aria-label="Choose audio or video file"
                className="sr-only"
                onChange={(e) => handleSelectFile(e.target.files?.[0])}
              />
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="mt-4"
                disabled={isBusy}
                onClick={() => fileInputRef.current?.click()}
              >
                Browse Files
              </Button>
            </div>

            {fileError && (
              <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
                {fileError}
              </div>
            )}

            {selectedFile && !fileError && (
              <div className="flex items-center justify-between gap-4 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3">
                <div className="flex min-w-0 items-center gap-3">
                  <FileAudio className="h-5 w-5 shrink-0 text-brand-600" aria-hidden="true" />
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-slate-900">{selectedFile.name}</p>
                    <p className="text-xs text-slate-500">{formatFileSize(selectedFile.size)}</p>
                  </div>
                </div>
                {!isBusy && (
                  <button
                    type="button"
                    aria-label="Clear selected file"
                    onClick={() => handleSelectFile(undefined)}
                    className="rounded-lg p-1 text-slate-400 hover:bg-slate-200 hover:text-slate-700"
                  >
                    <X className="h-4 w-4" aria-hidden="true" />
                  </button>
                )}
              </div>
            )}

            {/* Progress & Status Panel */}
            {stage !== 'idle' && (
              <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    {isBusy && <Loader2 className="h-4 w-4 animate-spin text-brand-600" aria-hidden="true" />}
                    {stage === 'completed' && <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden="true" />}
                    <span className="text-sm font-semibold text-slate-900 capitalize">
                      {stage === 'uploading'
                        ? `Uploading media (${uploadPercent}%)`
                        : stage === 'queued'
                          ? 'Queued for background processing'
                          : stage === 'processing'
                            ? activeJob?.current_step || 'Extracting & preprocessing audio'
                            : stage === 'recognizing'
                              ? 'Segmenting & recognizing music'
                              : stage === 'completed'
                                ? 'Recognition finished'
                                : stage === 'cancelled'
                                  ? 'Cancelled'
                                  : 'Processing error'}
                    </span>
                  </div>
                  <Badge variant={stage === 'failed' ? 'danger' : stage === 'completed' ? 'success' : 'brand'}>
                    {stage}
                  </Badge>
                </div>

                {/* Only render numeric progress bar when real percentage comes from upload event or Job API */}
                {(stage === 'uploading' || activeJob) && (
                  <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
                    <div
                      className="h-full bg-brand-600 transition-all"
                      style={{
                        width: `${stage === 'uploading' ? uploadPercent : activeJob?.progress ?? 0}%`,
                      }}
                    />
                  </div>
                )}

                {activeJob && (
                  <p className="text-xs text-slate-500">
                    Backend job step: <span className="font-mono">{activeJob.current_step || activeJob.status}</span>{' '}
                    ({activeJob.progress}%)
                  </p>
                )}

                {errorMessage && (
                  <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-700">
                    <p>{errorMessage}</p>
                    {errorCode === 'QUEUE_UNAVAILABLE' && (
                      <div className="mt-2">
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            setPipelineMode('direct');
                            void runRecognitionFlow('direct');
                          }}
                        >
                          Retry using Direct Synchronous Mode
                        </Button>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}

            {!isOnline && (
              <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
                Network offline: audio uploads and recognition require an active connection. Reconnect
                before starting upload.
              </div>
            )}

            <div className="flex flex-wrap items-center gap-3">
              <Button
                type="button"
                disabled={!selectedFile || isBusy || !isOnline}
                isLoading={isBusy}
                className="w-full sm:w-auto"
                onClick={() => void runRecognitionFlow()}
              >
                Start Recognition
              </Button>
              {isBusy && (
                <Button type="button" variant="outline" onClick={() => void handleCancelActive()}>
                  Cancel
                </Button>
              )}
              {stage === 'failed' && selectedFile && errorCode !== 'QUEUE_UNAVAILABLE' && (
                <Button type="button" variant="outline" onClick={() => void runRecognitionFlow()}>
                  <RefreshCw className="h-4 w-4" aria-hidden="true" />
                  Retry
                </Button>
              )}
            </div>
          </CardContent>
        </Card>
      ) : (
        <Card>
          <CardHeader>
            <CardTitle>Media URL Check & Source Limitations</CardTitle>
            <CardDescription>
              Validate public URLs before recognition and fall back smoothly to local file upload.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <form onSubmit={handleUrlSubmit(onUrlSubmit)} noValidate className="space-y-4">
              <Input
                label="Public Media URL"
                type="url"
                placeholder="https://example.com/clip.mp4"
                error={urlErrors.url?.message}
                {...registerUrl('url')}
              />
              <Button type="submit">Validate URL Support</Button>
            </form>

            {urlNotice && (
              <div role="status" className="flex items-start gap-3 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
                <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-amber-600" aria-hidden="true" />
                <div>
                  <p>{urlNotice}</p>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="mt-3"
                    onClick={() => {
                      setActiveTab('upload');
                      setSearchParams({ mode: 'upload' });
                    }}
                  >
                    Switch to File Upload
                  </Button>
                </div>
              </div>
            )}

            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs leading-relaxed text-slate-600">
              <strong>Note on External Links:</strong> Universal Music Finder never scrapes gated
              platforms or bypasses DRM/authentication. When a remote stream cannot be ingested on the
              server, download authorized audio/video locally and upload it directly.
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
