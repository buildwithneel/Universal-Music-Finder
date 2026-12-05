import { apiClient } from '@/lib/apiClient';
import type {
  AudioAnalysisResponse,
  JobListResponse,
  JobResponse,
  JobStatus,
  JobType,
  RecognitionResponse,
} from '@/types/api';

export const jobsService = {
  async create(mediaId: string, jobType: JobType): Promise<JobResponse> {
    const { data } = await apiClient.post<JobResponse>('/jobs', {
      media_id: mediaId,
      job_type: jobType,
    });
    return data;
  },

  async getById(jobId: string): Promise<JobResponse> {
    const { data } = await apiClient.get<JobResponse>(`/jobs/${jobId}`);
    return data;
  },

  async list(params?: {
    limit?: number;
    offset?: number;
    status?: JobStatus;
    job_type?: JobType;
  }): Promise<JobListResponse> {
    const { data } = await apiClient.get<JobListResponse>('/jobs', { params });
    return data;
  },

  async cancel(jobId: string): Promise<JobResponse> {
    const { data } = await apiClient.post<JobResponse>(`/jobs/${jobId}/cancel`);
    return data;
  },
};

export const recognitionService = {
  async recognizeMedia(mediaId: string): Promise<RecognitionResponse> {
    const { data } = await apiClient.post<RecognitionResponse>(`/recognitions/${mediaId}`);
    return data;
  },

  async getById(recognitionId: string): Promise<RecognitionResponse> {
    const { data } = await apiClient.get<RecognitionResponse>(`/recognitions/${recognitionId}`);
    return data;
  },

  async analyzeMedia(
    mediaId: string,
    payload?: { extract_embeddings?: boolean; segment_window_seconds?: number; segment_overlap_seconds?: number },
  ): Promise<AudioAnalysisResponse> {
    const { data } = await apiClient.post<AudioAnalysisResponse>(
      `/audio-analysis/${mediaId}`,
      payload || { extract_embeddings: true },
    );
    return data;
  },

  async getAnalysis(analysisId: string): Promise<AudioAnalysisResponse> {
    const { data } = await apiClient.get<AudioAnalysisResponse>(`/audio-analysis/${analysisId}`);
    return data;
  },
};
