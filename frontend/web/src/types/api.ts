/** Standardized backend JSON error payload returned by AppException handlers. */
export interface ApiErrorDetail {
  field?: string;
  message?: string;
  type?: string;
  retry_after_seconds?: number;
  existing_job_id?: string;
}

export interface ApiErrorBody {
  code: string;
  message: string;
  path?: string;
  details?: ApiErrorDetail[] | Record<string, unknown>;
}

export interface ApiErrorEnvelope {
  success: false;
  error: ApiErrorBody;
}

export class NormalizedApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly retryAfterSeconds?: number;
  readonly fieldErrors?: Record<string, string>;
  readonly details?: ApiErrorBody['details'];

  constructor(params: {
    message: string;
    status: number;
    code: string;
    retryAfterSeconds?: number;
    fieldErrors?: Record<string, string>;
    details?: ApiErrorBody['details'];
  }) {
    super(params.message);
    this.name = 'NormalizedApiError';
    this.status = params.status;
    this.code = params.code;
    this.retryAfterSeconds = params.retryAfterSeconds;
    this.fieldErrors = params.fieldErrors;
    this.details = params.details;
  }
}

/** Auth & User schemas */
export interface UserResponse {
  id: string;
  email: string;
  full_name: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface TokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
}

export interface AuthResponse {
  user: UserResponse;
  tokens: TokenResponse;
}

/** Health & Readiness */
export interface HealthResponse {
  status: string;
  app_name: string;
  version: string;
  environment: string;
  timestamp: string;
}

export interface ReadinessResponse extends HealthResponse {
  dependencies: Record<string, string>;
  capabilities: Record<string, Record<string, unknown>>;
  disabled_notes: string[];
}

/** Media schemas */
export type MediaType = 'audio' | 'video';

export interface MediaResponse {
  id: string;
  original_filename: string;
  media_type: MediaType;
  mime_type: string;
  file_size: number;
  file_extension: string;
  sha256_checksum: string | null;
  upload_status: string;
  duration_seconds: number | null;
  sample_rate: number | null;
  channels: number | null;
  audio_codec: string | null;
  processed_file_size: number | null;
  processing_error_code: string | null;
  processed_at: string | null;
  preprocessed_file_size: number | null;
  trim_offset_seconds: number | null;
  preprocessing_metadata: Record<string, unknown> | null;
  created_at: string;
}

export interface MediaProcessResponse {
  id: string;
  original_filename: string;
  media_type: MediaType;
  upload_status: string;
  duration_seconds: number;
  sample_rate: number;
  channels: number;
  audio_codec: string;
  processed_file_size: number;
  processed_at: string;
  reencoded: boolean;
}

/** Song & Metadata Enrichment schemas */
export interface SongResponse {
  id: string;
  title: string;
  artist: string;
  artists?: string[] | null;
  album: string | null;
  release_date: string | null;
  duration_ms?: number | null;
  label: string | null;
  isrc: string | null;
  artwork_url: string | null;
  spotify_url: string | null;
  youtube_url: string | null;
  apple_music_url: string | null;
  song_link: string | null;
  metadata_source?: string | null;
  metadata_enriched_at?: string | null;
  original_provider_metadata?: Record<string, unknown> | null;
  enrichment_metadata?: Record<string, unknown> | null;
  created_at: string;
}

/** Recognition & History schemas */
export interface RecognitionMatchResponse {
  id: string;
  start_time: number;
  end_time: number | null;
  segment_start_time: number | null;
  segment_end_time: number | null;
  provider: string;
  provider_track_id: string | null;
  timecode: string | null;
  confidence: number | null;
  external_metadata: Record<string, unknown> | null;
  song: SongResponse;
  created_at: string;
}

export type RecognitionStatus = 'pending' | 'processing' | 'matched' | 'no_match' | 'failed';

export interface RecognitionResponse {
  id: string;
  media_file_id: string | null;
  input_type: string;
  original_filename: string | null;
  status: RecognitionStatus | string;
  provider: string | null;
  duration: number | null;
  total_segments: number | null;
  processed_segments: number | null;
  failed_segments: number | null;
  skipped_segments: number | null;
  analysis_metadata: Record<string, unknown> | null;
  error_code: string | null;
  error_message: string | null;
  recognized_at: string | null;
  created_at: string;
  updated_at: string;
  matches: RecognitionMatchResponse[];
}

export interface RecognitionListResponse {
  items: RecognitionResponse[];
  total: number;
  limit: number;
  offset: number;
  page?: number;
  total_pages?: number;
  has_more?: boolean;
}

/** Jobs schemas */
export type JobType = 'media_processing' | 'recognition' | 'full_pipeline' | 'audio_analysis';
export type JobStatus = 'queued' | 'processing' | 'completed' | 'failed' | 'cancelled';

export interface JobResponse {
  id: string;
  media_file_id: string | null;
  recognition_id: string | null;
  job_type: JobType | string;
  task_id: string | null;
  status: JobStatus | string;
  progress: number;
  attempts: number;
  current_step: string | null;
  error_code: string | null;
  error_message: string | null;
  result_summary: Record<string, unknown> | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface JobListResponse {
  items: JobResponse[];
  total: number;
  limit: number;
  offset: number;
}

/** Favorites schemas */
export interface FavoriteResponse {
  id: string;
  song_id: string | null;
  recognition_id: string | null;
  notes: string | null;
  song_available: boolean;
  song: SongResponse | null;
  song_snapshot: {
    title?: string;
    artist?: string;
    album?: string | null;
    release_date?: string | null;
    isrc?: string | null;
  } | null;
  created_at: string;
}

export interface FavoriteListResponse {
  items: FavoriteResponse[];
  total: number;
  limit: number;
  offset: number;
  page: number;
  total_pages: number;
  has_more: boolean;
}

/** Audio Analysis & Embeddings schemas */
export interface AudioEmbeddingMetadataResponse {
  id: string;
  segment_index: number;
  start_time: number;
  end_time: number;
  model_name: string;
  model_version: string;
  dimension: number;
  normalized: boolean;
  created_at: string;
}

export interface AudioSegmentAnalysisResponse {
  id: string;
  segment_index: number;
  start_time: number;
  end_time: number;
  duration_seconds: number;
  label: 'music' | 'speech' | 'mixed' | 'silence' | string;
  confidence: number | null;
  music_score: number | null;
  speech_score: number | null;
  rms_dbfs: number | null;
  recognition_recommended: boolean;
  embedding: AudioEmbeddingMetadataResponse | null;
}

export interface AudioAnalysisResponse {
  id: string;
  media_file_id: string;
  job_id: string | null;
  status: string;
  classifier_model_name: string | null;
  classifier_model_version: string | null;
  embedding_model_name: string | null;
  embedding_model_version: string | null;
  embedding_dimension: number | null;
  device_used: string | null;
  confidence_supported: boolean;
  duration_seconds: number | null;
  total_segments: number;
  music_segments: number;
  speech_segments: number;
  mixed_segments: number;
  silence_segments: number;
  recognition_recommended_segments: number;
  summary: Record<string, unknown> | null;
  error_code: string | null;
  error_message: string | null;
  analyzed_at: string | null;
  created_at: string;
  updated_at: string;
  segments: AudioSegmentAnalysisResponse[];
}
