import { apiClient } from '@/lib/apiClient';
import type {
  FavoriteListResponse,
  FavoriteResponse,
  HealthResponse,
  ReadinessResponse,
  RecognitionListResponse,
  RecognitionResponse,
  RecognitionStatus,
  SongResponse,
} from '@/types/api';

export interface HistoryQueryParams {
  limit?: number;
  offset?: number;
  sort_order?: 'newest' | 'oldest';
  status?: RecognitionStatus;
  search?: string;
  date_from?: string;
  date_to?: string;
}

export const historyService = {
  async list(params?: HistoryQueryParams): Promise<RecognitionListResponse> {
    const cleaned = Object.fromEntries(
      Object.entries(params || {}).filter(([, v]) => v !== undefined && v !== ''),
    );
    const { data } = await apiClient.get<RecognitionListResponse>('/history', { params: cleaned });
    return data;
  },

  async getById(recognitionId: string): Promise<RecognitionResponse> {
    const { data } = await apiClient.get<RecognitionResponse>(`/history/${recognitionId}`);
    return data;
  },

  async delete(recognitionId: string): Promise<{ id: string; message: string }> {
    const { data } = await apiClient.delete<{ id: string; message: string }>(
      `/history/${recognitionId}`,
    );
    return data;
  },
};

export const favoritesService = {
  async list(params?: {
    limit?: number;
    offset?: number;
    sort_order?: 'newest' | 'oldest';
  }): Promise<FavoriteListResponse> {
    const { data } = await apiClient.get<FavoriteListResponse>('/favorites', { params });
    return data;
  },

  async add(payload: { song_id: string; recognition_id?: string | null; notes?: string }): Promise<FavoriteResponse> {
    const { data } = await apiClient.post<FavoriteResponse>('/favorites', payload);
    return data;
  },

  async remove(favoriteId: string): Promise<{ id: string; message: string }> {
    const { data } = await apiClient.delete<{ id: string; message: string }>(
      `/favorites/${favoriteId}`,
    );
    return data;
  },
};

export const songsService = {
  async getById(songId: string): Promise<SongResponse> {
    const { data } = await apiClient.get<SongResponse>(`/songs/${songId}`);
    return data;
  },

  async enrich(songId: string, forceRefresh = false): Promise<SongResponse> {
    const { data } = await apiClient.post<SongResponse>(`/songs/${songId}/enrich`, null, {
      params: { force_refresh: forceRefresh },
    });
    return data;
  },
};

export const healthService = {
  async liveness(): Promise<HealthResponse> {
    const { data } = await apiClient.get<HealthResponse>('/health');
    return data;
  },

  async readiness(): Promise<ReadinessResponse> {
    const { data } = await apiClient.get<ReadinessResponse>('/health/ready');
    return data;
  },
};
